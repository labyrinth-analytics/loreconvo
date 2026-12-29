"""Portable export/import and observability payload methods for SessionDatabase (SH-108517).

Moved verbatim out of database.py. PortabilityMixin is mixed into
SessionDatabase; names defined in database.py's module scope are resolved
at call time through _db() so tests that monkeypatch database_module
attributes keep working.
"""
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

from .models import Session

logger = logging.getLogger(__name__.rsplit('.', 1)[0] + '.database')


def _db():
    from . import database
    return database


class PortabilityMixin:
    def get_sessions_for_export(
        self,
        project: Optional[str] = None,
        tags: Optional[List[str]] = None,
        days_back: Optional[int] = None,
        limit: int = 1000,
    ) -> List[Session]:
        """Return sessions with full detail (including skills) for export."""
        query = "SELECT * FROM sessions WHERE 1=1"
        params: list = []

        if days_back is not None:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=days_back)).isoformat().replace('+00:00', 'Z')
            query += " AND start_date >= ?"
            params.append(cutoff)

        if project:
            query += " AND project = ?"
            params.append(_db().project_key(project))

        query += " ORDER BY start_date DESC LIMIT ?"
        params.append(limit)

        rows = self.conn.execute(query, params).fetchall()
        sessions = [self._row_to_session(r) for r in rows]

        if tags:
            sessions = [s for s in sessions if any(t in s.tags for t in tags)]

        for session in sessions:
            skill_rows = self.conn.execute(
                "SELECT skill_name FROM session_skills WHERE session_id = ? "
                "ORDER BY position, skill_name",
                (session.id,)
            ).fetchall()
            session.skills_used = [r["skill_name"] for r in skill_rows]

        return sessions

    def import_session(
        self,
        session: Session,
        replace: bool = False,
        fields_present: Optional[set[str]] = None,
    ) -> str:
        """Import one session. Returns 'imported', 'replaced', or 'skipped'."""
        # Redact secret-shaped text before hashing or inserting [r4/sec-H6].
        session.title, _ = _db().redact_secrets(session.title)
        session.summary, _ = _db().redact_secrets(session.summary)
        if session.reasoning_notes:
            session.reasoning_notes, _ = _db().redact_secrets(session.reasoning_notes)
        session.decisions = [_db().redact_secrets(d)[0] for d in session.decisions]
        session.artifacts = [_db().redact_secrets(a)[0] for a in session.artifacts]
        session.open_questions = [_db().redact_secrets(q)[0] for q in session.open_questions]

        existing = self.conn.execute(
            "SELECT * FROM sessions WHERE id = ?", (session.id,)
        ).fetchone()

        if existing and not replace:
            return "skipped"

        if not existing:
            if not self.config.is_pro:
                current_count = self.session_count()
                if current_count >= self.config.max_free_sessions:
                    raise _db().SessionLimitReachedError(
                        f"Free tier limit reached: {current_count} of "
                        f"{self.config.max_free_sessions} sessions stored. "
                        f"Upgrade at {_db().LORECONVO_UPGRADE_URL} to unlock unlimited "
                        "sessions, then set your LORECONVO_PRO license key."
                    )

        content_hash = (
            session.content_hash
            or self.compute_content_hash(session.title, session.summary, session.created_at)
        )
        session.project = _db().project_key(session.project) or None
        origin_machine = session.origin_machine or self._get_origin_machine()
        present = fields_present
        if present is None:
            present = {
                "source", "shared_by", "origin_machine", "content_hash",
                "external_tool_session", "reasoning_notes", "previous_summary",
                "expires_at", "staleness_hint", "keep_forever",
            }
        expires_at = None if session.keep_forever else session.expires_at
        self.conn.execute(
            """INSERT INTO sessions
               (id, title, surface, project, start_date, end_date, summary,
                decisions, artifacts, open_questions, tags, created_at, source,
                shared_by, origin_machine, content_hash, external_tool_session,
                reasoning_notes, previous_summary, expires_at, staleness_hint,
                keep_forever)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
               title = excluded.title,
               surface = excluded.surface,
               project = excluded.project,
               start_date = excluded.start_date,
               end_date = excluded.end_date,
               summary = excluded.summary,
               decisions = excluded.decisions,
               artifacts = excluded.artifacts,
               open_questions = excluded.open_questions,
               tags = excluded.tags,
               source = CASE WHEN ? THEN excluded.source ELSE sessions.source END,
               shared_by = CASE WHEN ? THEN excluded.shared_by ELSE sessions.shared_by END,
               origin_machine = CASE WHEN ? THEN excluded.origin_machine ELSE sessions.origin_machine END,
               content_hash = CASE WHEN ? THEN excluded.content_hash ELSE sessions.content_hash END,
               external_tool_session = CASE WHEN ? THEN excluded.external_tool_session ELSE sessions.external_tool_session END,
               reasoning_notes = CASE WHEN ? THEN excluded.reasoning_notes ELSE sessions.reasoning_notes END,
               previous_summary = CASE
                   WHEN sessions.summary IS NOT excluded.summary THEN sessions.summary
                   WHEN ? THEN excluded.previous_summary
                   ELSE sessions.previous_summary
               END,
               expires_at = CASE
                   WHEN (CASE WHEN ? THEN excluded.keep_forever ELSE sessions.keep_forever END) = 1 THEN NULL
                   WHEN ? THEN excluded.expires_at
                   ELSE sessions.expires_at
               END,
               staleness_hint = CASE WHEN ? THEN excluded.staleness_hint ELSE sessions.staleness_hint END,
               keep_forever = CASE WHEN ? THEN excluded.keep_forever ELSE sessions.keep_forever END""",
            (
                session.id, session.title, session.surface, session.project,
                session.start_date, session.end_date, session.summary,
                json.dumps(session.decisions), json.dumps(session.artifacts),
                json.dumps(session.open_questions), json.dumps(session.tags),
                session.created_at, session.source,
                session.shared_by, origin_machine, content_hash,
                1 if session.external_tool_session else 0,
                session.reasoning_notes, session.previous_summary,
                expires_at, session.staleness_hint,
                1 if session.keep_forever else 0,
                "source" in present,
                "shared_by" in present,
                "origin_machine" in present,
                "content_hash" in present,
                "external_tool_session" in present,
                "reasoning_notes" in present,
                "previous_summary" in present,
                "keep_forever" in present,
                "expires_at" in present,
                "staleness_hint" in present,
                "keep_forever" in present,
            )
        )
        if existing:
            invalidating_change = (
                existing["summary"] != session.summary
                or existing["project"] != session.project
                or existing["surface"] != session.surface
                or (
                    "source" in present
                    and existing["source"] != session.source
                )
                or (
                    "external_tool_session" in present
                    and bool(existing["external_tool_session"])
                    != session.external_tool_session
                )
                or "expires_at" in present
            )
            if invalidating_change:
                self._invalidate_memory_digests_for_session_scope(
                    existing["project"], existing["surface"]
                )
                self._invalidate_memory_digests_for_session_scope(
                    session.project, session.surface
                )
        if existing:
            self.conn.execute(
                "DELETE FROM session_skills WHERE session_id = ?", (session.id,)
            )
        if session.skills_used:
            for position, skill_name in enumerate(session.skills_used):
                self.conn.execute(
                    """INSERT OR REPLACE INTO session_skills
                       (session_id, skill_name, invocation_count, position)
                       VALUES (?, ?, 1, ?)""",
                    (session.id, skill_name, position)
                )
        self.conn.commit()
        return "replaced" if existing else "imported"

    # -- Portable export / import payloads (shared core, SH-101928) --

    @staticmethod
    def _session_export_dict(session: Session) -> dict:
        """Serialize one session for a portable export (format 1.1).

        Moved out of server.py so the fallback script and loreconvo-cli are
        second callers of the same serialization -- never a second
        implementation. Field set mirrors the MCP export_sessions tool
        exactly.
        """
        return {
            "export_version": "1.1",
            "id": session.id,
            "title": session.title,
            "surface": session.surface,
            "project": session.project,
            "start_date": session.start_date,
            "end_date": session.end_date,
            "summary": session.summary,
            "decisions": session.decisions,
            "artifacts": session.artifacts,
            "open_questions": session.open_questions,
            "tags": session.tags,
            "skills_used": session.skills_used,
            "created_at": session.created_at,
            "source": session.source,
            "shared_by": session.shared_by,
            "origin_machine": session.origin_machine,
            "content_hash": session.content_hash,
            "external_tool_session": session.external_tool_session,
            "reasoning_notes": session.reasoning_notes,
            "previous_summary": session.previous_summary,
            "expires_at": session.expires_at,
            "staleness_hint": session.staleness_hint,
            "keep_forever": session.keep_forever,
        }

    def export_payload(
        self,
        project: Optional[str] = None,
        tags: Optional[List[str]] = None,
        days_back: Optional[int] = None,
        limit: int = 1000,
        fmt: str = "json",
    ) -> dict:
        """Build the portable export payload for the export_sessions tool.

        Shared core version of server.py's export_sessions serialization.
        Returns {"format": str, "data": str, "session_count": int}; callers
        with an output path write the file themselves. Format must be 'json'
        (loreconvo_export envelope) or 'jsonl' (one session per line).
        """
        sessions = self.get_sessions_for_export(
            project=project, tags=tags, days_back=days_back, limit=limit
        )
        session_dicts = [self._session_export_dict(s) for s in sessions]
        if fmt == "jsonl":
            data_str = "\n".join(json.dumps(d) for d in session_dicts)
        else:
            export_obj = {
                "loreconvo_export": {
                    "version": "1.1",
                    "session_count": len(session_dicts),
                    "filters": {
                        "project": project,
                        "tags": tags,
                        "days_back": days_back,
                    },
                    "sessions": session_dicts,
                }
            }
            data_str = json.dumps(export_obj, indent=2)
        return {
            "format": fmt,
            "session_count": len(sessions),
            "data": data_str,
        }

    def import_export_file(
        self,
        file_path: str,
        on_conflict: str = "skip",
        dry_run: bool = False,
    ) -> dict:
        """Import sessions from an export file (JSON or JSONL).

        Shared core version of server.py's import_sessions: parsing,
        validation, field caps, and the import loop. server.py delegates to
        this so the fallback script and CLI are second callers, not second
        implementations.
        """
        if on_conflict not in ("skip", "replace"):
            return {"error": "on_conflict must be 'skip' or 'replace'"}

        path = Path(file_path)
        if not path.exists():
            return {"error": f"File not found: {file_path}"}

        if path.stat().st_size > _db()._MAX_IMPORT_BYTES:
            return {"error": "Import file too large. Max: 50 MB."}

        raw = path.read_text(encoding="utf-8").strip()

        raw_sessions: list = []
        try:
            wrapper = json.loads(raw)
            if "loreconvo_export" in wrapper:
                raw_sessions = wrapper["loreconvo_export"]["sessions"]
            elif isinstance(wrapper, dict) and ("id" in wrapper or "title" in wrapper):
                raw_sessions = [wrapper]
            else:
                return {"error": "Invalid export file: missing 'loreconvo_export' key"}
        except json.JSONDecodeError:
            for line_num, line in enumerate(raw.splitlines(), 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    raw_sessions.append(json.loads(line))
                except json.JSONDecodeError as exc:
                    return {"error": f"Invalid JSON on line {line_num}: {exc}"}

        if len(raw_sessions) > _db()._MAX_SESSIONS_PER_FILE:
            return {"error": "Import file contains too many sessions. Max: 10,000."}

        imported = 0
        replaced = 0
        skipped = 0
        limit_hit = False

        for raw_s in raw_sessions:
            for bool_field in ("external_tool_session", "keep_forever"):
                if bool_field in raw_s and not isinstance(raw_s[bool_field], bool):
                    return {"error": f"{bool_field} must be a boolean"}
            expires_at = raw_s.get("expires_at")
            if expires_at is not None:
                if not isinstance(expires_at, str):
                    return {"error": "expires_at must be an ISO 8601 timestamp or null"}
                try:
                    expires_at = _db().normalize_expiry_timestamp(expires_at)
                except ValueError as exc:
                    return {"error": str(exc)}
            if (
                "source" in raw_s
                and raw_s["source"] is not None
                and not isinstance(raw_s["source"], str)
            ):
                return {"error": "source must be a string or null"}
            title = str(raw_s.get("title", "") or "")[:_db()._IMPORT_FIELD_CAPS["title"]]
            summary = str(raw_s.get("summary", "") or "")[:_db()._IMPORT_FIELD_CAPS["summary"]]
            decisions = [str(d)[:_db()._IMPORT_FIELD_CAPS["list_item"]] for d in (raw_s.get("decisions") or [])]
            open_questions = [str(q)[:_db()._IMPORT_FIELD_CAPS["list_item"]] for q in (raw_s.get("open_questions") or [])]
            tags = [str(t)[:_db()._IMPORT_FIELD_CAPS["list_item"]] for t in (raw_s.get("tags") or [])]
            artifacts = [Path(str(a)).name for a in (raw_s.get("artifacts") or [])]
            skills_used = [str(s)[:_db()._IMPORT_FIELD_CAPS["list_item"]] for s in (raw_s.get("skills_used") or [])]
            session = Session(
                id=raw_s.get("id", ""),
                title=title,
                surface=raw_s.get("surface", ""),
                project=str(raw_s.get("project") or "") or None,
                start_date=raw_s.get("start_date", ""),
                end_date=raw_s.get("end_date"),
                summary=summary,
                decisions=decisions,
                artifacts=artifacts,
                open_questions=open_questions,
                tags=tags,
                skills_used=skills_used,
                created_at=raw_s.get("created_at", ""),
                source=raw_s.get("source", "session"),
                shared_by=raw_s.get("shared_by"),
                origin_machine=raw_s.get("origin_machine"),
                content_hash=raw_s.get("content_hash"),
                external_tool_session=raw_s.get("external_tool_session", False),
                reasoning_notes=raw_s.get("reasoning_notes"),
                previous_summary=raw_s.get("previous_summary"),
                keep_forever=raw_s.get("keep_forever", False),
                expires_at=expires_at,
                staleness_hint=raw_s.get("staleness_hint"),
            )
            if session.keep_forever:
                session.expires_at = None
            if not session.id:
                skipped += 1
                continue

            if dry_run:
                if self.session_exists(session.id):
                    if on_conflict == "replace":
                        replaced += 1
                    else:
                        skipped += 1
                else:
                    imported += 1
                continue

            try:
                result = self.import_session(
                    session,
                    replace=(on_conflict == "replace"),
                    fields_present=set(raw_s),
                )
            except _db().SessionLimitReachedError:
                limit_hit = True
                break

            if result == "imported":
                imported += 1
            elif result == "replaced":
                replaced += 1
            else:
                skipped += 1

        summary = {
            "status": "dry_run" if dry_run else "done",
            "total_in_file": len(raw_sessions),
            "imported": imported,
            "replaced": replaced,
            "skipped": skipped,
        }
        if dry_run:
            summary["note"] = (
                f"Dry run preview: {imported} would-import, {replaced} would-replace, "
                f"{skipped} would-skip. No changes made."
            )
        if limit_hit:
            summary["warning"] = (
                "Free tier limit reached. Some sessions were not imported. "
                "Upgrade to Pro for unlimited sessions."
            )
            summary["upgrade_url"] = _db().LORECONVO_UPGRADE_URL
        return summary

    def anthropic_export_payload(
        self,
        project: Optional[str] = None,
        session_ids: Optional[List[str]] = None,
        days_back: Optional[int] = None,
    ) -> dict:
        """Build the anthropic-memory-v1 export payload for export_for_anthropic.

        Shared core version of server.py's export_for_anthropic
        serialization (excluding the output_path handling, which stays with
        the callers). Returns {"error": str} on the free tier; otherwise
        {"data": str, "entry_count": int}.
        """
        if not self.config.is_pro:
            return {
                "error": (
                    "Export to Anthropic format requires LoreConvo Pro. "
                    f"Get a license by upgrading at {_db().LORECONVO_UPGRADE_URL}."
                )
            }

        sessions = self.get_sessions_for_shared_export(
            project=project,
            session_id_filter=session_ids,
            export_all=(session_ids is None and project is None),
        )

        if days_back is not None:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=days_back)).isoformat().replace('+00:00', 'Z')
            sessions = [s for s in sessions if s.start_date >= cutoff]

        entries = []
        for s in sessions:
            entries.append({
                "type": "memory",
                "id": s.id,
                "path": "/sessions/{}.md".format(s.id),
                "content": s.summary or "",
                "created_at": s.created_at,
                "tags": s.tags or [],
                "metadata": {
                    "title": s.title,
                    "surface": s.surface,
                    "project": s.project,
                },
            })

        export_obj = {
            "format": "anthropic-memory-v1",
            "source": "loreconvo",
            "exported_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "schema_note": (
                "Verified against Anthropic Managed Agents memory public beta "
                "(agent-memory-2026-07-22). Each entry has 'path' and 'content' "
                "matching the POST /v1/memory_stores/{id}/memories create params. "
                "Tags and metadata are supplementary (not API fields); embed in "
                "content if needed. 'id' is the source session UUID; the API "
                "assigns its own mem_... ID on create."
            ),
            "entry_count": len(entries),
            "entries": entries,
        }
        return {
            "entry_count": len(entries),
            "data": json.dumps(export_obj, indent=2),
        }

    # -- Observability shared core (SH-101927) --

    def usage_stats_with_hook_status(self) -> dict:
        """Return the get_stats payload: usage stats plus hook-failure status.

        Shared core version of server.py's get_stats assembly. The
        hook_saves_failing flag is the one piece the MCP tool derived from a
        sidecar file -- folded in here so fallback and CLI report the same
        value from the same data_dir.
        """
        result = self.get_usage_stats()
        data_dir = Path(self.config.db_path).parent
        breadcrumb_path = data_dir / "hook_failure.json"
        result["hook_saves_failing"] = breadcrumb_path.exists()
        return result

    def get_dream_log_entries(
        self,
        project: Optional[str] = None,
        surface: Optional[str] = None,
        limit: int = 10,
    ) -> tuple:
        """Return consolidation log entries with the digest status the MCP
        get_dream_log tool attaches (digest_status)."""
        project = _db().project_key(project)
        lore_dir = Path(self.config.db_path).parent
        log_path = str(lore_dir / "consolidation.log")
        entries = self.get_consolidation_log_entries(
            project=project,
            surface=surface,
            limit=limit,
            log_path=log_path,
        )
        digest = None
        if project is not None:
            raw = self.get_memory_digest(project, surface)
            if raw is None and surface is None:
                # An omitted surface filters the log across all surfaces. If
                # there is no project-wide digest, show the latest eligible
                # surface digest rather than implying consolidation never ran.
                rows = self.conn.execute(
                    "SELECT surface FROM memory_digests WHERE project=? "
                    "ORDER BY updated_at DESC, id DESC", (project,)
                ).fetchall()
                for row in rows:
                    raw = self.get_memory_digest(project, row["surface"])
                    if raw is not None:
                        break
            if raw:
                inject_env = os.environ.get("LORECONVO_DREAM_INJECT", "true").lower()
                inject_active = inject_env != "false" and not bool(raw.get("disabled", 0))
                digest = {
                    "updated_at": raw.get("updated_at", ""),
                    "mode": raw.get("mode", "heuristic"),
                    "source_count": raw.get("source_count", 0),
                    "disabled": bool(raw.get("disabled", 0)),
                    "api_key_found": bool(raw.get("api_key_found", 1)),
                    "injection_active": inject_active,
                    "injection_reason": (
                        "active" if inject_active
                        else ("LORECONVO_DREAM_INJECT=false" if inject_env == "false"
                              else "digest.disabled=1 -- manually suppressed")
                    ),
                }
        return entries, digest

    def build_graph_map_payload(
        self,
        session_id: Optional[str] = None,
        project: Optional[str] = None,
        depth: int = 1,
        max_nodes: int = 60,
    ) -> dict:
        """Traverse the graph neighborhood and assemble the graph_session_map
        response payload via core.graph.build_session_map_payload.

        Shared core version of the MCP tool body (SH-101927). The traversal
        itself lives in get_graph_neighborhood(); core.graph stays the single
        import site per the KG tool proposal's import-site constraint (the
        database module imports it here; server.py imports the module for
        its own module-level reference, which it already does).
        """
        if bool(session_id) == bool(project):
            return {"error": {
                "code": "SEED_XOR", "field": None,
                "message": "Exactly one of session_id or project is required.",
            }}
        try:
            depth = int(depth)
        except (TypeError, ValueError):
            return {"error": {
                "code": "INVALID_PARAM", "field": "depth",
                "message": "depth must be an integer.",
            }}
        try:
            max_nodes = int(max_nodes)
        except (TypeError, ValueError):
            return {"error": {
                "code": "INVALID_PARAM", "field": "max_nodes",
                "message": "max_nodes must be an integer.",
            }}

        neighborhood = self.get_graph_neighborhood(
            seed_session_id=session_id,
            seed_project=project,
            depth=depth,
            max_nodes=max_nodes,
        )
        if "error" in neighborhood:
            return {"error": {
                "code": "GRAPH_DB_UNAVAILABLE", "field": None,
                "message": neighborhood["message"],
            }}

        from .graph import build_session_map_payload

        return build_session_map_payload(
            neighborhood,
            seed_kind="session" if session_id else "project",
            seed_value=str(session_id or project or ""),
        )
