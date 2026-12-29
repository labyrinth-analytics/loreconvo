"""Structured memory items and correcting-dream proposals for SessionDatabase (SH-108517).

Moved verbatim out of database.py. MemoryItemsMixin is mixed into
SessionDatabase; names defined in database.py's module scope are resolved
at call time through _db() so tests that monkeypatch database_module
attributes keep working.
"""
import json
import logging
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

logger = logging.getLogger(__name__.rsplit('.', 1)[0] + '.database')


def _db():
    from . import database
    return database


class MemoryItemsMixin:
    # -- Memory items: structured decisions/questions/artifacts (SH-12768) --

    def save_memory_item(
        self, item_type: str, title: str, body: Optional[str] = None,
        session_id: Optional[str] = None, project: str = "unspecified",
        tags: Optional[list] = None, metadata: Optional[dict] = None,
        external_id: Optional[str] = None, artifact_type: Optional[str] = None,
        valid_from: Optional[str] = None, valid_until: Optional[str] = None,
        supersedes: Optional[str] = None,
    ) -> dict:
        """Save a decision, open_question, or artifact as a memory_items row.

        Idempotent when external_id is given: a second save with the same
        (project, external_id) returns the existing row (created=False)
        instead of raising on the UNIQUE constraint. [r4 interfaces]

        id is always server-generated (uuid4) -- callers cannot supply one,
        preventing collision/replay/confusion. [r4 "ID generation (mandatory)"]
        """
        if item_type not in _db()._MEMORY_ITEM_TYPES:
            return {
                "ok": False, "code": "invalid_item_type",
                "message": "item_type must be one of {}.".format(_db()._MEMORY_ITEM_TYPES),
            }
        if not self._memory_items_available:
            return {
                "ok": False, "code": "memory_items_unavailable",
                "message": "Structured memory items require SQLite >= 3.38.0 "
                           "(json1); unavailable on this installation.",
            }
        project = _db().normalize_project_name(project) or project
        if not title or not title.strip():
            return {"ok": False, "code": "invalid_title", "message": "title is required and must be non-empty."}

        # Mutable default argument fix: None in, fresh list/dict per call. [r4 mandatory]
        tags = list(tags) if tags else []
        metadata = dict(metadata) if metadata else {}

        err = _db()._validate_memory_session_id(self.conn, session_id)
        if err is not None:
            return err

        try:
            valid_from, valid_until = _db().memory_validity.validate_validity_window(
                valid_from, valid_until)
        except ValueError as exc:
            return {"ok": False, "code": "invalid_validity", "message": str(exc)}

        # Redact secret-shaped text before truncation [r4/sec-H6, r4/ops-L1].
        # tags and metadata KEYS are untouched (short controlled vocabulary /
        # field names, not values) [r4/dm-H1].
        title, _ = _db().redact_secrets(title)
        if body is not None:
            body, _ = _db().redact_secrets(body)
        if artifact_type is not None:
            artifact_type, _ = _db().redact_secrets(artifact_type)
        metadata, _ = _db().redact_value(metadata)

        title, title_truncated = _db()._truncate_text(title)
        stored_body = artifact_type if item_type == "artifact" else body
        stored_body, body_truncated = _db()._truncate_text(stored_body)
        tags_json, tags_truncated = _db()._truncate_json_list(tags)
        metadata_json, metadata_truncated = _db()._truncate_json_dict(metadata)
        truncated = title_truncated or body_truncated or tags_truncated or metadata_truncated

        item_id = str(uuid.uuid4())
        status = _db()._MEMORY_ITEM_INITIAL_STATUS[item_type]
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        with self._write_context() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """INSERT OR IGNORE INTO memory_items
                       (id, item_type, session_id, project, tags, metadata, title,
                        body, status, external_id, created_at, updated_at,
                        valid_from, valid_until)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (item_id, item_type, session_id, project, tags_json, metadata_json,
                     title, stored_body, status, external_id, now, now,
                     valid_from, valid_until)
                )
                changes = conn.execute("SELECT changes()").fetchone()[0]
                if changes == 0 and external_id is not None:
                    existing = conn.execute(
                        "SELECT id, status FROM memory_items WHERE project=? AND external_id=?",
                        (project, external_id)
                    ).fetchone()
                    conn.execute("COMMIT")
                    if existing is None:
                        return {
                            "ok": False, "code": "insert_failed",
                            "message": "Could not save memory item.",
                        }
                    return {
                        "ok": True, "id": existing["id"], "status": existing["status"],
                        "created": False,
                    }
                if supersedes is not None:
                    err = _db().memory_validity.validate_supersede(conn, supersedes, item_id)
                    if err is None:
                        old = conn.execute(
                            "SELECT item_type, status FROM memory_items WHERE id = ?",
                            (supersedes,)).fetchone()
                        if old["item_type"] != "decision" or old["status"] != "active":
                            err = {"ok": False, "code": "invalid_supersede",
                                   "message": "supersedes must name an active decision."}
                    if err is not None:
                        conn.execute("ROLLBACK")
                        return err
                    _db()._close_memory_item_row(
                        conn, supersedes, "retired", now, None, session_id)
                    conn.execute("UPDATE memory_items SET superseded_by=? WHERE id=?",
                                 (item_id, supersedes))
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

        return {"ok": True, "id": item_id, "status": status, "created": True, "truncated": truncated}

    def query_memory_items(
        self, item_type: Optional[str] = None, project: Optional[str] = None,
        status: Optional[str] = None, artifact_type: Optional[str] = None,
        days: Optional[int] = None, limit: int = 50,
        older_than_days: Optional[int] = None,
        superseded: Optional[bool] = None, chain_for: Optional[str] = None,
    ) -> dict:
        """Query memory_items by type, project, status, artifact_type, and recency.

        Date comparison uses lexicographic ISO 8601 UTC string comparison
        (correct for fixed-width zero-padded timestamps); a defensive LIKE
        filter excludes malformed created_at rows from the days window.
        older_than_days (SH-106986) keeps only items created at least N days
        ago -- the "stale open questions" view.
        """
        if not self._memory_items_available:
            return {
                "ok": False, "code": "memory_items_unavailable",
                "message": "Structured memory items require SQLite >= 3.38.0 "
                           "(json1); unavailable on this installation.",
            }
        if item_type is not None and item_type not in _db()._MEMORY_ITEM_TYPES:
            return {
                "ok": False, "code": "invalid_item_type",
                "message": "item_type must be one of {}.".format(_db()._MEMORY_ITEM_TYPES),
            }

        if chain_for is not None:
            return self._memory_item_chain(chain_for)

        limit = max(1, min(int(limit), 200))
        clauses = []
        params = []
        if superseded is not None:
            sup = "(status = 'retired' AND superseded_by IS NOT NULL)"
            clauses.append(sup if superseded else "NOT " + sup)
        if item_type is not None:
            clauses.append("item_type = ?")
            params.append(item_type)
        if project is not None:
            clauses.append("project = ?")
            params.append(_db().project_key(project))
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        if artifact_type is not None:
            clauses.append("item_type = 'artifact' AND body = ?")
            params.append(artifact_type)
        if days is not None:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=int(days))).strftime("%Y-%m-%dT%H:%M:%SZ")
            clauses.append("created_at >= ?")
            params.append(cutoff)
            clauses.append("created_at LIKE '____-__-__T__:__:__Z'")
        if older_than_days is not None:
            stale_cutoff = (datetime.now(timezone.utc) - timedelta(days=int(older_than_days))).strftime("%Y-%m-%dT%H:%M:%SZ")
            clauses.append("created_at <= ?")
            params.append(stale_cutoff)
            clauses.append("created_at LIKE '____-__-__T__:__:__Z'")

        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = self.conn.execute(
            "SELECT * FROM memory_items {} ORDER BY created_at DESC LIMIT ?".format(where),
            (*params, limit)
        ).fetchall()

        items = [self._memory_item_dict(r) for r in rows]
        return {"ok": True, "items": items, "count": len(items)}

    @staticmethod
    def _memory_item_dict(r) -> dict:
        item = dict(r)
        item["tags"] = json.loads(item["tags"]) if item.get("tags") else []
        item["metadata"] = json.loads(item["metadata"]) if item.get("metadata") else {}
        return item

    def _memory_item_chain(self, item_id: str) -> dict:
        """Supersede chain through item_id, oldest to newest (SH-108211)."""
        cap = _db().memory_validity.SUPERSEDE_CHAIN_DEPTH_CAP
        conn = self.conn
        if conn.execute("SELECT 1 FROM memory_items WHERE id = ?", (item_id,)).fetchone() is None:
            return {"ok": True, "items": [], "count": 0, "chain": True}
        seen = {item_id}
        older = []
        cursor = item_id
        for _ in range(cap):  # rows pointing back at cursor
            prev = conn.execute(
                "SELECT id FROM memory_items WHERE superseded_by = ? ORDER BY created_at, id LIMIT 1",
                (cursor,)).fetchone()
            if prev is None or prev["id"] in seen:
                break
            seen.add(prev["id"])
            older.append(prev["id"])
            cursor = prev["id"]
        newer = []
        cursor = item_id
        for _ in range(cap):  # follow superseded_by forward
            nxt = conn.execute(
                "SELECT m2.id FROM memory_items m JOIN memory_items m2 ON m2.id = m.superseded_by "
                "WHERE m.id = ?", (cursor,)).fetchone()
            if nxt is None or nxt["id"] in seen:
                break
            seen.add(nxt["id"])
            newer.append(nxt["id"])
            cursor = nxt["id"]
        ids = list(reversed(older)) + [item_id] + newer
        items = []
        for i in ids:
            r = conn.execute("SELECT * FROM memory_items WHERE id = ?", (i,)).fetchone()
            items.append(self._memory_item_dict(r))
        return {"ok": True, "items": items, "count": len(items), "chain": True}

    def transition_memory_item(
        self, item_id: str, transition: str, reason: Optional[str] = None,
        closing_session_id: Optional[str] = None,
        superseded_by: Optional[str] = None,
    ) -> dict:
        """Move a memory item through its lifecycle.

        superseded_by (SH-108208): with transition='retire' on a decision,
        retire AND link to the replacing item in this one transaction; refused
        with code='invalid_supersede' if the target is missing, in another
        project, the item itself, or would close a cycle.

        Validates the (item_type, transition) pair server-side before any
        write -- invalid transitions return code='invalid_transition' rather
        than a stringly-typed silent failure. [r4 interfaces HIGH #3]
        Already-closed items return code='already_closed' so callers can
        retry idempotently. [r4 "transition_memory_item"]
        """
        if not self._memory_items_available:
            return {
                "ok": False, "code": "memory_items_unavailable",
                "message": "Structured memory items require SQLite >= 3.38.0 "
                           "(json1); unavailable on this installation.",
            }
        err = _db()._validate_memory_session_id(self.conn, closing_session_id)
        if err is not None:
            return err

        new_status = None
        with self._write_context() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT * FROM memory_items WHERE id = ?", (item_id,)
                ).fetchone()
                if row is None:
                    conn.execute("ROLLBACK")
                    return {"ok": False, "code": "not_found", "message": "No memory item with the given id."}

                item_type, current_status = row["item_type"], row["status"]
                if transition == "reinstate":
                    if item_type != "decision" or current_status != "retired":
                        conn.execute("ROLLBACK")
                        return {
                            "ok": False, "code": "invalid_transition",
                            "message": "Only a retired decision can be reinstated.",
                        }
                    conflict = _db().memory_validity.newer_epoch_conflict(conn, row)
                    if conflict is not None:
                        conn.execute("ROLLBACK")
                        return conflict
                    meta = json.loads(row["metadata"]) if row["metadata"] else {}
                    if closing_session_id:
                        meta["reinstated_by_session_id"] = closing_session_id
                    meta_json, _ = _db()._truncate_json_dict(meta)
                    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    conn.execute(
                        """UPDATE memory_items SET status='active', superseded_by=NULL,
                           closed_at=NULL, closed_reason=NULL, closed_by_session_id=NULL,
                           metadata=?, updated_at=? WHERE id=?""",
                        (meta_json, now, item_id))
                    conn.execute("COMMIT")
                    return {"ok": True, "id": item_id, "status": "active"}
                if current_status in _db()._MEMORY_ITEM_TERMINAL_STATUSES.get(item_type, set()):
                    conn.execute("ROLLBACK")
                    return {
                        "ok": False, "code": "already_closed",
                        "message": "This item is already in a terminal state.",
                    }

                new_status = _db()._MEMORY_ITEM_TRANSITIONS.get((item_type, transition))
                if new_status is None:
                    conn.execute("ROLLBACK")
                    return {
                        "ok": False, "code": "invalid_transition",
                        "message": "The requested transition is not valid for this item's type.",
                    }

                if superseded_by is not None:
                    err = None
                    if (item_type, transition) != ('decision', 'retire'):
                        err = {"ok": False, "code": "invalid_supersede",
                               "message": "superseded_by applies only to retiring a decision."}
                    else:
                        err = _db().memory_validity.validate_supersede(conn, item_id, superseded_by)
                    if err is not None:
                        conn.execute("ROLLBACK")
                        return err

                redacted_reason = None
                if reason:
                    redacted_reason, _ = _db().redact_secrets(reason)

                now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                _db()._close_memory_item_row(
                    conn, item_id, new_status, now, redacted_reason, closing_session_id)
                if superseded_by is not None:
                    conn.execute("UPDATE memory_items SET superseded_by=? WHERE id=?",
                                 (superseded_by, item_id))
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

        return {"ok": True, "id": item_id, "status": new_status}

    # -- Correcting-dream proposals (SH-108295) ---------------------------------

    def dream_candidates(self, project: str, limit: int):
        """(rows, skipped_no_session): open decision/open_question items with an
        origin session and no pending proposal, oldest first."""
        rows = self.conn.execute(
            """SELECT id, item_type, session_id, project, title, body, created_at
               FROM memory_items
               WHERE project=? AND item_type IN ('decision','open_question')
                 AND status IN ('active','open') AND session_id IS NOT NULL
                 AND id NOT IN (SELECT item_id FROM dream_proposals WHERE status='pending')
               ORDER BY created_at ASC, id ASC LIMIT ?""", (project, limit)).fetchall()
        skipped = self.conn.execute(
            """SELECT COUNT(*) FROM memory_items
               WHERE project=? AND item_type IN ('decision','open_question')
                 AND status IN ('active','open') AND session_id IS NULL""",
            (project,)).fetchone()[0]
        return [dict(r) for r in rows], skipped

    def dream_evidence_sessions(self, project: str, after: str,
                                exclude_session_id: Optional[str], limit: int):
        """Newest-first sessions of the project created after `after`."""
        return self.conn.execute(
            """SELECT id, summary, decisions, open_questions FROM sessions
               WHERE project=? AND created_at > ? AND id != ?
               ORDER BY created_at DESC, id DESC LIMIT ?""",
            (project, after, exclude_session_id or "", limit)).fetchall()

    def insert_dream_proposal(self, item_id, evidence_session_id, action,
                              evidence_field, evidence_quote, reason, run_id) -> dict:
        """Insert one pending proposal. Codes: invalid_action, project_mismatch,
        item_not_found, duplicate (pending row exists), error (any other
        constraint failure -- never swallowed)."""
        if not self._memory_items_available:
            return {"ok": False, "code": "memory_items_unavailable"}
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._write_context() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                item = conn.execute(
                    "SELECT item_type, project FROM memory_items WHERE id=?",
                    (item_id,)).fetchone()
                if item is None:
                    conn.execute("ROLLBACK")
                    return {"ok": False, "code": "item_not_found"}
                if (item["item_type"], action) not in _db()._MEMORY_ITEM_TRANSITIONS:
                    conn.execute("ROLLBACK")
                    return {"ok": False, "code": "invalid_action"}
                sess = conn.execute(
                    "SELECT project FROM sessions WHERE id=?",
                    (evidence_session_id,)).fetchone()
                if sess is None or sess["project"] != item["project"]:
                    conn.execute("ROLLBACK")
                    return {"ok": False, "code": "project_mismatch"}
                pid = str(uuid.uuid4())
                conn.execute(
                    """INSERT INTO dream_proposals(id, item_id, project, action,
                       evidence_session_id, evidence_field, evidence_quote, reason,
                       status, run_id, created_at) VALUES (?,?,?,?,?,?,?,?,'pending',?,?)""",
                    (pid, item_id, item["project"], action, evidence_session_id,
                     evidence_field, evidence_quote, reason, run_id, now))
                conn.execute("COMMIT")
            except sqlite3.IntegrityError as exc:
                conn.execute("ROLLBACK")
                if "dream_proposals.item_id" in str(exc):
                    return {"ok": False, "code": "duplicate"}
                return {"ok": False, "code": "error"}
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return {"ok": True, "id": pid}

    def list_dream_proposals(self, project: str, limit: int):
        """Pending proposals newest first, each with a derived `stale` flag."""
        rows = self.conn.execute(
            """SELECT p.*, m.title AS item_title,
                 CASE WHEN m.id IS NULL OR m.status NOT IN ('active','open')
                           OR s.id IS NULL THEN 1 ELSE 0 END AS stale
               FROM dream_proposals p
               LEFT JOIN memory_items m ON m.id = p.item_id AND m.project = p.project
               LEFT JOIN sessions s ON s.id = p.evidence_session_id
               WHERE p.project=? AND p.status='pending'
               ORDER BY p.created_at DESC, p.id DESC LIMIT ?""",
            (project, limit)).fetchall()
        return [dict(r) for r in rows]

    def dismiss_dream_proposal(self, proposal_id: str, project: str) -> dict:
        if not self._memory_items_available:
            return {"ok": False, "code": "memory_items_unavailable"}
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._write_context() as conn:
            try:
                conn.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                if _db().correcting_dream.is_busy_error(exc):
                    return {"ok": False, "code": "busy", "message": "Database busy; retry."}
                raise
            try:
                row = conn.execute(
                    "SELECT status FROM dream_proposals WHERE id=? AND project=?",
                    (proposal_id, project)).fetchone()
                if row is None:
                    conn.execute("ROLLBACK")
                    return {"ok": False, "code": "not_found", "message": "No such proposal."}
                if row["status"] != "pending":
                    conn.execute("ROLLBACK")
                    return {"ok": False, "code": "already_resolved",
                            "message": "Proposal already resolved."}
                conn.execute(
                    "UPDATE dream_proposals SET status='dismissed', resolved_at=? WHERE id=?",
                    (now, proposal_id))
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return {"ok": True, "id": proposal_id, "status": "dismissed"}

    def apply_dream_proposal(self, proposal_id: str, project: str) -> dict:
        """Validate, transition the item and mark the proposal applied in ONE
        BEGIN IMMEDIATE transaction (no check-then-act gap). Evidence is
        re-verified against the stored session text at apply time."""
        if not self._memory_items_available:
            return {"ok": False, "code": "memory_items_unavailable"}
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._write_context() as conn:
            try:
                conn.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                if _db().correcting_dream.is_busy_error(exc):
                    return {"ok": False, "code": "busy", "message": "Database busy; retry."}
                raise
            try:
                prop = conn.execute(
                    "SELECT * FROM dream_proposals WHERE id=? AND project=?",
                    (proposal_id, project)).fetchone()
                if prop is None:
                    conn.execute("ROLLBACK")
                    return {"ok": False, "code": "not_found", "message": "No such proposal."}
                if prop["status"] != "pending":
                    conn.execute("ROLLBACK")
                    return {"ok": False, "code": "already_resolved",
                            "message": "Proposal already resolved."}
                item = conn.execute(
                    "SELECT item_type, status, project FROM memory_items WHERE id=?",
                    (prop["item_id"],)).fetchone()
                if item is None or item["project"] != project:
                    conn.execute("ROLLBACK")
                    return {"ok": False, "code": "not_found",
                            "message": "The proposal's item no longer exists."}
                if item["status"] in _db()._MEMORY_ITEM_TERMINAL_STATUSES.get(item["item_type"], set()):
                    conn.execute("ROLLBACK")
                    return {"ok": False, "code": "already_closed",
                            "message": "The item is already in a terminal state."}
                new_status = _db()._MEMORY_ITEM_TRANSITIONS.get((item["item_type"], prop["action"]))
                sess = conn.execute(
                    "SELECT id, summary, decisions, open_questions FROM sessions WHERE id=?",
                    (prop["evidence_session_id"],)).fetchone()
                if new_status is None or sess is None or not _db().correcting_dream.quote_in_field(
                        prop["evidence_quote"],
                        _db().correcting_dream.evidence_field_text(sess, prop["evidence_field"])):
                    conn.execute("ROLLBACK")
                    return {"ok": False, "code": "evidence_changed",
                            "message": "The evidence no longer supports this proposal."}
                redacted_reason, _ = _db().redact_secrets(prop["reason"])
                _db()._close_memory_item_row(conn, prop["item_id"], new_status, now,
                                             redacted_reason, prop["evidence_session_id"])
                conn.execute(
                    "UPDATE dream_proposals SET status='applied', resolved_at=? WHERE id=?",
                    (now, proposal_id))
                conn.execute("COMMIT")
            except sqlite3.OperationalError as exc:
                conn.execute("ROLLBACK")
                if _db().correcting_dream.is_busy_error(exc):
                    return {"ok": False, "code": "busy", "message": "Database busy; retry."}
                raise
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return {"ok": True, "id": proposal_id, "item_id": prop["item_id"],
                "status": "applied", "item_status": new_status}

    def update_memory_item(
        self, item_id: str, title: Optional[str] = None, body: Optional[str] = None,
        tags: Optional[list] = None, metadata: Optional[dict] = None,
        new_project: Optional[str] = None, allow_project_change: bool = False,
        valid_from: Optional[str] = None, valid_until: Optional[str] = None,
    ) -> dict:
        """Correct a memory item's fields, or move it between projects.

        Moving projects requires allow_project_change=True as an explicit
        guard against accidental cross-project moves. The external_id
        conflict check and the UPDATE are in one transaction. [r4 interfaces
        "Cross-project move atomicity"] The conflict error omits identifiers
        (project name, external_id, conflicting item id) so callers must
        issue a targeted query to resolve rather than leaking them into MCP
        error text. [r4 interfaces HIGH #6]
        """
        if not self._memory_items_available:
            return {
                "ok": False, "code": "memory_items_unavailable",
                "message": "Structured memory items require SQLite >= 3.38.0 "
                           "(json1); unavailable on this installation.",
            }

        new_project = _db().normalize_project_name(new_project)
        truncated = False
        with self._write_context() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT * FROM memory_items WHERE id = ?", (item_id,)).fetchone()
                if row is None:
                    conn.execute("ROLLBACK")
                    return {"ok": False, "code": "not_found", "message": "No memory item with the given id."}

                if new_project and allow_project_change and row["external_id"] is not None:
                    conflict = conn.execute(
                        "SELECT 1 FROM memory_items WHERE project=? AND external_id=? AND id!=?",
                        (new_project, row["external_id"], item_id)
                    ).fetchone()
                    if conflict is not None:
                        conn.execute("ROLLBACK")
                        return {
                            "ok": False,
                            "code": "external_id_conflict",
                            "message": "The requested external_id is already used by another item "
                                       "in the destination project. Query destination project items to resolve.",
                        }

                set_clauses = []
                params = []
                if title is not None:
                    if not title.strip():
                        conn.execute("ROLLBACK")
                        return {"ok": False, "code": "invalid_title", "message": "title must be non-empty."}
                    # Redact before storing [r4/sec-H6].
                    title, _ = _db().redact_secrets(title)
                    set_clauses.append("title = ?")
                    params.append(title)
                if body is not None:
                    body, _ = _db().redact_secrets(body)  # redact before cap [r4/ops-L1]
                    new_body, body_truncated = _db()._truncate_text(body)
                    truncated = truncated or body_truncated
                    set_clauses.append("body = ?")
                    params.append(new_body)
                if tags is not None:
                    tags_json, tags_truncated = _db()._truncate_json_list(list(tags))
                    truncated = truncated or tags_truncated
                    set_clauses.append("tags = ?")
                    params.append(tags_json)
                if metadata is not None:
                    metadata_redacted, _ = _db().redact_value(dict(metadata))  # [r4/dm-H1]
                    metadata_json, metadata_truncated = _db()._truncate_json_dict(metadata_redacted)
                    truncated = truncated or metadata_truncated
                    set_clauses.append("metadata = ?")
                    params.append(metadata_json)
                if new_project and allow_project_change:
                    set_clauses.append("project = ?")
                    params.append(new_project)
                if valid_from is not None or valid_until is not None:
                    new_from = row["valid_from"] if valid_from is None else valid_from
                    new_until = row["valid_until"] if valid_until is None else valid_until
                    try:
                        new_from, new_until = _db().memory_validity.validate_validity_window(
                            new_from, new_until)
                    except ValueError as exc:
                        conn.execute("ROLLBACK")
                        return {"ok": False, "code": "invalid_validity", "message": str(exc)}
                    conflict = _db().memory_validity.newer_epoch_conflict(conn, row)
                    if conflict is not None:
                        conn.execute("ROLLBACK")
                        return conflict
                    if valid_from is not None:
                        set_clauses.append("valid_from = ?")
                        params.append(new_from)
                    if valid_until is not None:
                        set_clauses.append("valid_until = ?")
                        params.append(new_until)

                if not set_clauses:
                    if new_project and not allow_project_change:
                        conn.execute("ROLLBACK")
                        return {"ok": True, "message": "Project change blocked by missing --allow-project-change flag (no-op)."}
                    conn.execute("ROLLBACK")
                    return {"ok": False, "code": "no_fields_to_update", "message": "No updatable fields were provided."}

                now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                set_clauses.append("updated_at = ?")
                params.append(now)
                params.append(item_id)

                conn.execute(
                    "UPDATE memory_items SET {} WHERE id = ?".format(", ".join(set_clauses)),
                    params
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

        return {"ok": True, "id": item_id, "truncated": truncated}
