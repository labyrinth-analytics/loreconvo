"""Semantic (LanceDB) index and related-session methods for SessionDatabase (SH-108517).

Moved verbatim out of database.py. SemanticMixin is mixed into
SessionDatabase; names defined in database.py's module scope are resolved
at call time through _db() so tests that monkeypatch database_module
attributes keep working.
"""
import logging
import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import List, Optional

from .models import SearchResult, Session

logger = logging.getLogger(__name__.rsplit('.', 1)[0] + '.database')


def _db():
    from . import database
    return database


class SemanticMixin:
    # -- Phase 2a: Embedding auto-link (Pro tier) --

    def _auto_link_embeddings(self, session: "Session", cap: int = 10) -> None:
        """Create bidirectional embedding-based links for a just-saved session.

        Same-project scoping enforced. Bidirectional pairs are skipped if EITHER
        direction already has any link type. Circuit breaker suppresses repeated
        Lance failures without failing the save. Pro tier only.
        """
        from . import embedding_circuit as _circ
        if not self.config.is_pro:
            return
        if os.environ.get("LORECONVO_EMBEDDING_LINKS", "1") == "0":
            return
        project = session.project or ""
        if not _circ.check_circuit(project):
            return
        try:
            lance = self._get_lance_index()
            table = lance._open_table()
            query_text = f"{session.title} {session.summary or ''}"
            q_vec = lance._embed_one(query_text)
            raw = table.search(
                q_vec,
                vector_column_name="vector",
                query_type="vector",
            ).limit(25).to_list()

            # Filter: distance <= 0.707 (cosine >= 0.75), same project, not self
            candidates = [
                r["session_id"] for r in raw
                if r.get("_distance", 999) <= 0.707
                and r.get("session_id") != session.id
                and r.get("project") == project
            ]

            inserted = 0
            for other_id in candidates:
                if inserted >= cap:
                    break
                existing = self.conn.execute(
                    "SELECT 1 FROM session_links WHERE "
                    "(from_session_id=? AND to_session_id=?) OR "
                    "(from_session_id=? AND to_session_id=?)",
                    (session.id, other_id, other_id, session.id)
                ).fetchone()
                if existing:
                    continue
                self.conn.execute(
                    "INSERT OR IGNORE INTO session_links "
                    "(from_session_id, to_session_id, link_type) "
                    "VALUES (?, ?, 'auto:embedding')",
                    (session.id, other_id)
                )
                self.conn.execute(
                    "INSERT OR IGNORE INTO session_links "
                    "(from_session_id, to_session_id, link_type) "
                    "VALUES (?, ?, 'auto:embedding')",
                    (other_id, session.id)
                )
                inserted += 1
            self.conn.commit()
            _circ.record_success(project)
        except Exception as exc:
            _circ.record_failure(project)
            import logging as _log
            _log.getLogger(__name__).error(
                "auto_link_embeddings failed for session %s: %s", session.id, exc
            )

    # -- LanceDB hybrid search (Pro tier) --

    def _get_lance_index(self):
        """Return the LanceIndex instance, creating it lazily on first call."""
        if _db()._is_in_memory_db(self.config.db_path):
            raise ValueError("Semantic index requires a persistent SQLite store")
        if self._lance_index is None:
            from .hybrid_search import LanceIndex
            lance_dir = Path(self.config.db_path).parent / 'sessions.lance'
            self._lance_index = LanceIndex(lance_dir)
        return self._lance_index

    @contextmanager
    def _lance_publication_context(self, candidate_ids=None):
        """Serialize final derived mutations with all primary SQLite writers."""
        from .hybrid_search import _INDEX_SOURCE_FIELDS, _index_source_snapshot
        conn = _db()._open_conn(self.config.db_path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            current = None
            if candidate_ids is not None:
                current = {}
                ids = list(dict.fromkeys(candidate_ids))
                batch_size = min(900, conn.getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER))
                columns = ", ".join(_INDEX_SOURCE_FIELDS)
                for start in range(0, len(ids), batch_size):
                    batch = ids[start:start + batch_size]
                    placeholders = ",".join("?" for _ in batch)
                    rows = conn.execute(
                        f"SELECT {columns} FROM sessions WHERE id IN ({placeholders})",
                        batch,
                    ).fetchall()
                    current.update({r["id"]: _index_source_snapshot(dict(r)) for r in rows})
            yield current
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _maybe_upgrade_lance_compaction(self) -> None:
        """One-time compaction for Lance stores that pre-date SH-106077 compaction.

        Stores created before compact_if_needed() existed may already carry
        years of uncompacted fragments; waiting for the normal 100-write
        threshold to accumulate again would leave them bloated indefinitely.
        Runs at most once per store (marker file in the db dir, alongside
        sessions.lance itself) and never raises -- same never-block
        contract as compact_if_needed and _lance_write_safe.
        """
        if not self.config.is_pro:
            return
        if _db()._is_in_memory_db(self.config.db_path):
            # No store directory: Path(':memory:').parent is the CWD, so the
            # marker (and any sessions.lance found there) would belong to
            # whatever directory the process happens to run in.
            return
        lance_dir = Path(self.config.db_path).parent / 'sessions.lance'
        marker = lance_dir.parent / '.lance_upgraded'
        if marker.exists() or not lance_dir.exists():
            return
        try:
            with self._lance_publication_context():
                if marker.exists() or not lance_dir.exists():
                    return
                from .hybrid_search import LanceIndex
                index = LanceIndex(lance_dir)
                if index.compact_if_needed(threshold=0):
                    marker.touch()
                self._lance_index = index
        except Exception as exc:
            logger.warning("Lance upgrade compaction failed: %s", exc)

    def _lance_write_safe(self, session: Session) -> None:
        """Write session to Lance index if Pro tier. Errors are logged, never raised.

        Skipped while a background rebuild is in progress -- the rebuild
        will include this session when it completes.
        """
        if not self.config.is_pro or _db()._is_in_memory_db(self.config.db_path):
            return
        with self._rebuild_lock:
            if self._rebuild_state.get('in_progress'):
                return
        try:
            self._get_lance_index().index_session(
                session_id=session.id,
                title=session.title,
                summary=session.summary,
                project=session.project,
                surface=session.surface,
                start_date=session.start_date,
                tags=session.tags,
                external_tool=session.external_tool_session,
                source=session.source,
                _publication_context=self._lance_publication_context,
            )
        except Exception as exc:
            import logging as _log
            _log.getLogger(__name__).error("Lance write failed for %s: %s", session.id, exc)

    def _fetch_sessions_for_semantic(
        self,
        session_ids: List[str],
        persona: Optional[str],
        tags: Optional[List[str]],
        skills: Optional[List[str]],
        limit: int,
        include_external: bool,
        include_expired: bool = False,
        after: Optional[str] = None,
        before: Optional[str] = None,
        project: Optional[str] = None,
    ) -> List[SearchResult]:
        """Fetch sessions by ID (Lance results) and apply post-filters.

        Preserves the relevance order returned by LanceIndex.search().
        """
        placeholders = ",".join("?" * len(session_ids))
        sql = f"SELECT * FROM sessions WHERE id IN ({placeholders})"
        params = list(session_ids)
        sql += _db().session_visibility_clause(
            include_external=include_external, include_expired=include_expired
        )
        if after is not None:
            sql += " AND start_date >= ?"
            params.append(after)
        if before is not None:
            sql += " AND start_date < ?"
            params.append(before)
        if project:
            sql += " AND project = ?"
            params.append(_db().normalize_project_name(project))
        rows = self.conn.execute(sql, params).fetchall()

        # Preserve relevance order from session_ids
        id_to_row = {row['id']: row for row in rows}
        results = []
        for rank, sid in enumerate(session_ids):
            row = id_to_row.get(sid)
            if row is None:
                continue
            session = self._row_to_session(row)
            results.append(SearchResult(session=session, match_score=1.0 / (rank + 1)))

        if persona:
            persona_ids = {r[0] for r in self.conn.execute(
                "SELECT session_id FROM persona_sessions WHERE persona_name LIKE ?",
                (persona + "%",)
            ).fetchall()}
            results = [r for r in results if r.session.id in persona_ids]

        if skills:
            skill_placeholders = ",".join("?" * len(skills))
            skill_ids = {r[0] for r in self.conn.execute(
                f"SELECT session_id FROM session_skills WHERE skill_name IN ({skill_placeholders})",
                skills
            ).fetchall()}
            results = [r for r in results if r.session.id in skill_ids]

        if tags:
            results = [r for r in results if any(t in r.session.tags for t in tags)]

        return results[:limit]

    def rebuild_lance_index(self, background: bool = True) -> dict:
        """Rebuild the Lance index from all SQLite sessions. Pro tier only.

        By default starts the rebuild in a background thread and returns
        immediately with a status handle.  Call ``rebuild_index_status()``
        to poll progress.

        When *background* is False (used by the background thread itself,
        or for synchronous rebuilds in tests), runs the rebuild inline and
        returns the full result dict.

        Returns:
          background=True (default):
            {'status': 'started', 'message': '...'}
            or {'status': 'busy', 'message': '...', 'progress_pct': N}
          background=False:
            The full result dict from LanceIndex.rebuild().
        """
        if _db()._is_in_memory_db(self.config.db_path):
            return {"error": "rebuild-index requires a persistent SQLite store"}
        if not self.config.is_pro:
            return {"error": "rebuild-index requires LoreConvo Pro"}

        # Reject if already running
        with self._rebuild_lock:
            if self._rebuild_state.get('in_progress'):
                progress_pct = self._rebuild_state.get('progress_pct', 0)
                return {
                    'status': 'busy',
                    'message': (
                        'A rebuild is already in progress. '
                        'Call rebuild_index_status() for progress.'
                    ),
                    'progress_pct': progress_pct,
                }
            self._rebuild_state = {
                'in_progress': True,
                'phase': 'fetching',
                'progress': 0,
                'total': 0,
                'progress_pct': 0,
                'started_at': __import__('time').time(),
                'done': False,
                'error': None,
                'result': None,
                'exclusions': None,
            }

        rows = self.conn.execute(
            "SELECT id, title, summary, project, surface, start_date, tags, "
            "external_tool_session, source FROM sessions "
            "WHERE id IS NOT NULL AND title IS NOT NULL"
        ).fetchall()
        sessions_list = [dict(r) for r in rows]

        if background:
            def _run():
                import traceback
                state = self._rebuild_state
                state['total'] = len(sessions_list)
                state['phase'] = 'starting'
                try:
                    from .hybrid_search import LanceIndex
                    lance_dir = Path(self.config.db_path).parent / 'sessions.lance'
                    index = LanceIndex(lance_dir)

                    # Pass state dict so rebuild() can update progress
                    result = index.rebuild(
                        sessions_list, state=state,
                        _publication_context=self._lance_publication_context,
                    )

                    # Replace cached instance with the freshly built one
                    self._lance_index = index

                    with self._rebuild_lock:
                        state['result'] = result
                        state['done'] = True
                        state['in_progress'] = False
                        state['phase'] = 'done'
                        state['progress_pct'] = 100
                except Exception as exc:
                    with self._rebuild_lock:
                        state['error'] = str(exc)
                        state['traceback'] = traceback.format_exc()
                        state['done'] = True
                        state['in_progress'] = False
                        state['phase'] = 'error'
                        import logging as _log
                        _log.getLogger(__name__).error(
                            "Background rebuild failed: %s", exc
                        )

            self._rebuild_thread = threading.Thread(
                target=_run, daemon=True, name='loreconvo-rebuild'
            )
            self._rebuild_thread.start()
            return {
                'status': 'started',
                'message': (
                    'Rebuild started in background. '
                    'Call rebuild_index_status() for progress. '
                    'The server remains responsive.'
                ),
            }

        # Synchronous path (for tests and direct CLI use)
        from .hybrid_search import LanceIndex
        lance_dir = Path(self.config.db_path).parent / 'sessions.lance'
        index = LanceIndex(lance_dir)
        try:
            result = index.rebuild(
                sessions_list, state=self._rebuild_state,
                _publication_context=self._lance_publication_context,
            )
        except Exception as exc:
            with self._rebuild_lock:
                self._rebuild_state.update(
                    in_progress=False, done=True, phase='error', error=str(exc)
                )
            raise
        self._lance_index = index
        with self._rebuild_lock:
            self._rebuild_state['in_progress'] = False
            self._rebuild_state['done'] = True
            self._rebuild_state['result'] = result
        return result

    def rebuild_index_status(self) -> dict:
        """Return the current status of a background rebuild, or idle state."""
        with self._rebuild_lock:
            state = dict(self._rebuild_state)
        if not state:
            return {
                'status': 'idle',
                'message': 'No rebuild has been started.',
            }
        if state.get('done'):
            if state.get('error'):
                return {
                    'status': 'error',
                    'message': f'Rebuild failed: {state.get("error")}',
                    'phase': state.get('phase'),
                    'result': state.get('result'),
                }
            result = state.get('result', {})
            return {
                'status': 'complete',
                'message': 'Rebuild finished successfully.',
                'indexed': result.get('indexed'),
                'total_in_db': result.get('total_in_db'),
                'exclusions': result.get('exclusions'),
                'elapsed_s': result.get('elapsed_s'),
            }
        return {
            'status': 'running',
            'phase': state.get('phase', 'unknown'),
            'progress': state.get('progress', 0),
            'total': state.get('total', 0),
            'progress_pct': state.get('progress_pct', 0),
            'elapsed_s': __import__('time').time() - state.get('started_at', 0),
        }

    def get_related_sessions(
        self,
        session_id: str,
        limit: int = 10,
        min_shared_terms: int = 3,
    ) -> dict:
        """Return sessions related to session_id by co-occurrence and embedding links.

        Returns a version:2 envelope:
            {"version": 2, "sessions": [...]}

        Each session dict includes "link_type": "auto:cooccurrence" or "auto:embedding".
        Co-occurrence entries have shared_term_count >= 1. Embedding entries use
        shared_term_count=0 as a sentinel (semantically related, no term overlap).
        Co-occurrence wins when the same session appears in both result sets.
        Embedding links are excluded for free-tier callers.
        Total results never exceed `limit` (Max 50).
        """
        # Co-occurrence results (same-project scoping enforced, SH-104211)
        cooc_rows = self.conn.execute(
            """SELECT sc2.session_id,
                      COUNT(*) as shared_count,
                      s.title,
                      s.project,
                      s.start_date,
                      s.summary
               FROM session_cooccurrences sc1
               JOIN session_cooccurrences sc2 ON sc1.term = sc2.term
               JOIN sessions s1 ON sc1.session_id = s1.id
               JOIN sessions s ON sc2.session_id = s.id
               WHERE sc1.session_id = ?
                 AND sc2.session_id != ?
                 AND s.project IS s1.project
                 AND (s.source IS NULL OR s.source NOT IN ('periodic', 'file_memory'))
               GROUP BY sc2.session_id
               HAVING COUNT(*) >= ?
               ORDER BY shared_count DESC
               LIMIT ?""",
            (session_id, session_id, min_shared_terms, limit)
        ).fetchall()

        seen: dict = {}
        for row in cooc_rows:
            seen[row[0]] = {
                "session_id": row[0],
                "shared_term_count": row[1],
                "link_type": "auto:cooccurrence",
                "title": row[2],
                "project": row[3],
                "start_date": row[4],
                "summary_preview": (row[5] or "")[:200],
            }

        # Embedding results from session_links (Pro only)
        # Limit to remaining capacity: do not exceed total `limit`
        if self.config.is_pro:
            remaining_capacity = max(0, limit - len(seen))
            emb_rows = self.conn.execute(
                """SELECT sl.to_session_id, s.title, s.project, s.start_date, s.summary
                   FROM session_links sl
                   JOIN sessions s ON sl.to_session_id = s.id
                   WHERE sl.from_session_id = ?
                     AND sl.link_type = 'auto:embedding'
                     AND (s.source IS NULL OR s.source NOT IN ('periodic', 'file_memory'))
                   LIMIT ?""",
                (session_id, remaining_capacity)
            ).fetchall()
            for row in emb_rows:
                sid = row[0]
                if sid not in seen:
                    seen[sid] = {
                        "session_id": sid,
                        "shared_term_count": 0,
                        "link_type": "auto:embedding",
                        "title": row[1],
                        "project": row[2],
                        "start_date": row[3],
                        "summary_preview": (row[4] or "")[:200],
                    }

        sessions = sorted(
            seen.values(),
            key=lambda r: r["shared_term_count"],
            reverse=True,
        )
        return {"version": 2, "sessions": sessions}

    def related_sessions_payload(
        self,
        session_id: str,
        limit: int = 10,
        min_shared_terms: int = 3,
    ) -> dict:
        """Assemble the get_related_sessions MCP response envelope (SH-101929).

        Shared core version of the server.py tool body: the Pro gate, the
        limit clamp, and the v2 envelope live in ONE place; the fallback
        script and loreconvo-cli are second callers.
        """
        status = _db().get_license_status()
        if not status["is_pro"]:
            return {
                "error": (
                    "get_related_sessions requires LoreConvo Pro. "
                    f"Upgrade at {_db().LORECONVO_UPGRADE_URL}, then set your "
                    "LORECONVO_PRO license key."
                )
            }
        limit = max(1, min(limit, 50))
        result = self.get_related_sessions(session_id, limit, min_shared_terms)
        sessions = result.get("sessions", [])
        return {
            "version": result.get("version", 2),
            "session_id": session_id,
            "related_count": len(sessions),
            "related": sessions,
        }
