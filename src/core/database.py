"""SQLite database operations with FTS5 search."""

import calendar
import glob
import hashlib
import json
import logging
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, List, Optional

from .config import Config, save_verbatim_capture
from .db_graph import GraphMixin
from .db_memory_items import MemoryItemsMixin
from .db_portability import PortabilityMixin
from .db_semantic import SemanticMixin
from .hybrid_search import SEARCH_HALF_LIFE_DAYS, AUTOLOAD_HALF_LIFE_DAYS, _rrf_merge
from .license import LORECONVO_UPGRADE_URL
from .models import (
    PersonaTag, Project, SearchResult, Session, SessionLink, SkillUsage
)
from . import trust_framing
from . import memory_validity
from . import correcting_dream
from . import verbatim as _verbatim
from .storage_core import (
    ALLOWED_SURFACES,
    SCHEMA_REVISION,
    SCHEMA_SQL,
    DREAMING_SCHEMA_SQL,
    FTS_SQL,
    FTS_TRIGGERS,
    ANTI_PATTERN_SCHEMA_SQL,
    VERBATIM_SCHEMA_SQL,
    ensure_verbatim_schema,
    readonly_uri,
    _is_in_memory_db,
    _open_conn,
    _truncate_if_needed,
    _MAX_DIRECT_SUMMARY_LENGTH,
    _MAX_DIRECT_LIST_ITEM_LENGTH,
    ensure_schema,
    upsert_session,
    redact_text,
    remediate_permissions,
    expand_compound_token,
    sanitize_fts_query,
    has_precise_lookup_token,
    normalize_project_name,
    project_key,
    PROJECT_ALIASES,
    session_visibility_clause,
    OPEN_QUESTION_EXTERNAL_ID_PREFIX,
    OPEN_QUESTION_ITEM_TYPE,
    QUESTION_STATUS_APPLIED,
    QUESTION_STATUS_UNAVAILABLE,
    StatusLookupError,
    filter_open_questions,
    normalize_question,
    question_external_id,
    question_keys_for,
    question_project,
    question_statuses,
)

from .secret_redaction import redact_secrets, redact_value

from .loredocs_bridge import (
    CROSS_LINK_CAP,
    CROSS_LINK_EMBEDDING_DIM,
    CROSS_LINK_EMBEDDING_MODEL,
    CROSS_LINK_DEBOUNCE_SECS,
    CROSS_LINK_L2_THRESHOLD,
    LIFETIME_AUTO_LINK_CAP,
    LoreDocsAccessError,
    LoreDocsSchemaError,
    count_doc_auto_links,
    discover_loredocs_db,
    doc_auto_links_lowest_first,
    get_cross_product_links,
    get_lancedb_path,
    write_cross_product_link,
)
from .loredocs_bridge import _connect_readwrite, _verify_schema

logger = logging.getLogger(__name__)


def _normalize_tags(tags: Optional[List[str]]) -> List[str]:
    """Split comma-joined tags, strip, and de-duplicate (one definition; the
    MCP server and the fallback script both reach it via SessionDatabase)."""
    if not tags:
        return []
    result: List[str] = []
    seen: set = set()
    for tag in tags:
        if isinstance(tag, str) and ',' in tag:
            parts = [t.strip() for t in tag.split(',') if t.strip()]
            for part in parts:
                if part not in seen:
                    result.append(part)
                    seen.add(part)
        else:
            tag_str = str(tag).strip() if tag else ''
            if tag_str and tag_str not in seen:
                result.append(tag_str)
                seen.add(tag_str)
    return result


def normalize_expiry_timestamp(value: str) -> str:
    """Normalize an absolute ISO 8601 timestamp to UTC with a Z suffix."""
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("expires_at must include a timezone offset")
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

# DDL constants for keep_forever schema components.
# Used for both creation (slow path) and body validation (fast path).
_CREATE_TRIGGER_SQL = (
    "CREATE TRIGGER prevent_delete_pinned_sessions "
    "BEFORE DELETE ON sessions "
    "WHEN old.keep_forever = 1 "
    "BEGIN "
    "SELECT RAISE(ABORT, "
    "'LORECONVO_PINNED_SESSION: Cannot delete a pinned session. "
    "Unpin with set_keep_forever(id, False) before deleting.'); "
    "END"
)
_CREATE_SESSIONS_PRUNABLE_VIEW_SQL = (
    "CREATE VIEW sessions_prunable AS "
    "SELECT * FROM sessions WHERE keep_forever = 0"
)
_CREATE_SESSIONS_PRUNABLE_DELETE_SQL = (
    "CREATE TRIGGER sessions_prunable_delete "
    "INSTEAD OF DELETE ON sessions_prunable "
    "BEGIN "
    "DELETE FROM sessions WHERE id = OLD.id AND keep_forever = 0; "
    "END"
)


def _create_keep_forever_index(conn: sqlite3.Connection) -> None:
    """Create partial index on keep_forever if SQLite >= 3.9.0, full index otherwise."""
    version = tuple(
        int(x) for x in
        conn.execute("SELECT sqlite_version()").fetchone()[0].split(".")
    )
    if version >= (3, 9, 0):
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sessions_keep_forever "
            "ON sessions(keep_forever) WHERE keep_forever = 1"
        )
    else:
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sessions_keep_forever "
            "ON sessions(keep_forever)"
        )


def _pinning_enabled(db) -> bool:
    """Return False if session pinning is disabled via env var or config file.

    Tier 1: LORECONVO_DISABLE_PINNING env var (any non-empty value disables).
    Tier 2: ~/.loreconvo/config.json with {"pinning_enabled": false}.
    """
    if os.environ.get("LORECONVO_DISABLE_PINNING"):
        return False
    config_path = Path(db.config.db_path).parent / "config.json"
    if config_path.exists():
        try:
            import json as _json
            cfg = _json.loads(config_path.read_text(encoding="utf-8"))
            if cfg.get("pinning_enabled") is False:
                return False
        except Exception:
            pass  # malformed config -> pinning remains enabled (safe default)
    return True


def parse_session_id(raw: str) -> tuple:
    """Return (session_id, None) on success or (None, error_dict) on failure.

    Validates UUID format and canonicalizes to lowercase.
    SQL injection is prevented by parameterized queries in all callers.
    """
    import uuid as _uuid
    if not isinstance(raw, str) or not raw.strip():
        return None, {
            "ok": False,
            "code": "invalid_session_id",
            "message": "session_id must be a non-empty string.",
        }
    raw = raw.strip().lower()
    try:
        _uuid.UUID(raw)
    except ValueError:
        return None, {
            "ok": False,
            "code": "invalid_session_id",
            "message": "session_id must be a valid UUID (xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx).",
        }
    return raw, None


def _close_memory_item_row(conn, item_id, new_status, now, reason, closing_session_id):
    """The single lifecycle UPDATE for closing a memory item. Shared by
    transition_memory_item and apply_dream_proposal (SH-108295). The caller owns
    the transaction and has already validated the transition and redacted reason."""
    conn.execute(
        """UPDATE memory_items SET status=?, closed_at=?, closed_reason=?,
           closed_by_session_id=?, updated_at=? WHERE id=?""",
        (new_status, now, reason, closing_session_id, now, item_id)
    )


def _validate_memory_session_id(conn: sqlite3.Connection, session_id: Optional[str]) -> Optional[dict]:
    """Return an error dict if session_id is provided but not found; None on success.

    Belt-and-suspenders on top of the FK enforcement already active via
    PRAGMA foreign_keys=ON (set for every connection in _open_conn) -- this
    gives callers a structured application-layer error instead of a raw
    sqlite3.IntegrityError. [SH-12768 r4 HIGH #5]
    """
    if session_id is None:
        return None
    exists = conn.execute(
        "SELECT 1 FROM sessions WHERE id=?", (session_id,)
    ).fetchone()
    if not exists:
        return {
            "ok": False,
            "code": "session_not_found",
            "message": "The provided session_id does not exist.",
        }
    return None


_MEMORY_ITEM_FIELD_CAP = 4096


def _truncate_text(value):
    """Cap plain text at _MEMORY_ITEM_FIELD_CAP chars. Returns (value, truncated)."""
    if value is None or len(value) <= _MEMORY_ITEM_FIELD_CAP:
        return value, False
    return value[:_MEMORY_ITEM_FIELD_CAP], True


def truncate_session_fields(session: Session) -> bool:
    """Cap session.summary/reasoning_notes and each decisions/open_questions
    item at the ratified DIRECT-path lengths (SH-101938), mutating session
    in place. Text to be cut is redacted first: a cut through a key would
    leave a start that no longer looks like one.

    The direct-write path (save_session) deliberately allows MORE than the
    SessionEnd hook path: the hook caps (500/8000, SH-13531) defend against
    unbounded machine-generated transcript text with no human in the loop,
    while the direct path holds deliberate, bounded, authored content.
    The hook path keeps its own constants in auto_save.py -- this divergence
    is the ratified outcome of SH-101938, not drift. Do NOT re-unify.
    SH-101877 makes both paths share one truncation derivation
    (_truncate_if_needed in storage_core), so a cut always carries the
    [TRUNCATED: <field> exceeds <cap> chars] marker and the result never
    exceeds the cap INCLUDING the marker.
    Returns True if any field was cut.
    """
    truncated = False
    if session.summary and len(session.summary) > _MAX_DIRECT_SUMMARY_LENGTH:
        session.summary = _truncate_if_needed(
            redact_text(session.summary), _MAX_DIRECT_SUMMARY_LENGTH, "summary"
        )
        truncated = True
    if session.reasoning_notes and len(session.reasoning_notes) > _MAX_DIRECT_SUMMARY_LENGTH:
        session.reasoning_notes = _truncate_if_needed(
            redact_text(session.reasoning_notes), _MAX_DIRECT_SUMMARY_LENGTH, "reasoning_notes"
        )
        truncated = True

    def _cap_list(items, field_name):
        nonlocal truncated
        capped = []
        for item in items:
            if item and len(item) > _MAX_DIRECT_LIST_ITEM_LENGTH:
                capped.append(
                    _truncate_if_needed(redact_text(item), _MAX_DIRECT_LIST_ITEM_LENGTH, field_name)
                )
                truncated = True
            else:
                capped.append(item)
        return capped

    session.decisions = _cap_list(session.decisions, "decision")
    session.open_questions = _cap_list(session.open_questions, "open_question")
    return truncated


def _truncate_json_list(items: list) -> tuple:
    """Serialize a list to JSON, dropping trailing elements until it fits the cap.

    Dropping (rather than char-slicing the encoded string) keeps the result
    valid JSON, since memory_items.tags has CHECK(json_valid(tags) ...).
    """
    items = list(items)
    encoded = json.dumps(items)
    truncated = False
    while len(encoded) > _MEMORY_ITEM_FIELD_CAP and items:
        items.pop()
        truncated = True
        encoded = json.dumps(items)
    return encoded, truncated


def _truncate_json_dict(obj: dict) -> tuple:
    """Serialize a dict to JSON, dropping trailing keys until it fits the cap.

    Dropping (rather than char-slicing) keeps the result valid JSON, since
    memory_items.metadata has CHECK(json_valid(metadata)).
    """
    obj = dict(obj)
    encoded = json.dumps(obj)
    truncated = False
    while len(encoded) > _MEMORY_ITEM_FIELD_CAP and obj:
        obj.popitem()
        truncated = True
        encoded = json.dumps(obj)
    return encoded, truncated


_MEMORY_ITEM_TYPES = ('decision', 'open_question', 'artifact')
_MEMORY_ITEM_INITIAL_STATUS = {
    'decision': 'active',
    'open_question': 'open',
    'artifact': 'active',
}
# (item_type, transition) -> resulting status. Artifacts have no transition
# in v1 -- matches the architecture proposal's routing table, which only
# defines 'retire' (decision) and 'answer'/'wont-answer' (open_question).
_MEMORY_ITEM_TRANSITIONS = {
    ('decision', 'retire'): 'retired',
    ('open_question', 'answer'): 'answered',
    ('open_question', 'wont-answer'): 'wont-answer',
}
_MEMORY_ITEM_TERMINAL_STATUSES = {
    'decision': {'retired'},
    'open_question': {'answered', 'wont-answer'},
    'artifact': {'archived'},
}

# -- Open-question lifecycle bridge (SH-106986) --
# Mirror-on-save writes at most this many question rows per save, in one
# short separate transaction; the remainder is picked up by the backfill.
MIRROR_MAX_QUESTIONS_PER_SAVE = 50
# Backfill batch size (rows per transaction) and the total BUSY budget.
BACKFILL_BATCH_SIZE = 200
BACKFILL_MAX_BUSY_FAILURES = 3
_SQLITE_BUSY_MARKERS = ("database is locked", "database is busy")


def _open_question_rows(session_id, project, questions, origin, run_id, now, cap=None):
    """Build memory_items rows for a session's open questions.

    One row per distinct question key (dedup within the list), blank
    questions skipped, title capped by the same _truncate_text rule every
    memory item uses. Returns (rows, skipped_blank, truncated_to_cap).
    rows are tuples in _insert_open_question_rows order.
    """
    rows = []
    seen = set()
    skipped_blank = 0
    truncated_to_cap = False
    bucket = question_project(project)
    metadata_json = json.dumps({"origin": origin, "run_id": run_id})
    for q in questions or []:
        ext = question_external_id(q)
        if ext is None:
            skipped_blank += 1
            continue
        if ext in seen:
            continue
        seen.add(ext)
        if cap is not None and len(rows) >= cap:
            truncated_to_cap = True
            break
        title, _ = _truncate_text(str(q))
        rows.append((
            str(uuid.uuid4()), OPEN_QUESTION_ITEM_TYPE, session_id, bucket,
            "[]", metadata_json, title, None,
            _MEMORY_ITEM_INITIAL_STATUS[OPEN_QUESTION_ITEM_TYPE], ext, now, now,
        ))
    return rows, skipped_blank, truncated_to_cap


def _insert_open_question_rows(conn, rows) -> int:
    """Insert mirror rows inside the caller's open transaction.

    INSERT ... ON CONFLICT(project, external_id) DO NOTHING -- the single
    idempotent write both mirror-on-save and the backfill use. Returns the
    number of rows actually created.
    """
    created = 0
    for row in rows:
        conn.execute(
            """INSERT INTO memory_items
               (id, item_type, session_id, project, tags, metadata, title,
                body, status, external_id, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(project, external_id) DO NOTHING""",
            row,
        )
        # changes() excludes trigger rows (the FTS mirror trigger fires on
        # every insert), unlike Connection.total_changes.
        created += conn.execute("SELECT changes()").fetchone()[0]
    return created


def _is_sqlite_busy(exc) -> bool:
    text = str(exc).lower()
    return isinstance(exc, sqlite3.OperationalError) and any(
        marker in text for marker in _SQLITE_BUSY_MARKERS)


def _check_shared_environment_warning() -> None:
    """Warn if running over SSH on a shared account (unsupported trust model)."""
    if os.environ.get("LORECONVO_SKIP_SSH_WARN"):
        return
    ssh_indicators = ("SSH_CLIENT", "SSH_TTY", "SSH_CONNECTION")
    if any(os.environ.get(k) for k in ssh_indicators):
        logger.warning(
            "LoreConvo is running over an SSH connection. If this host has "
            "multiple OS users sharing an account, the trust model (OS user = "
            "sole authorized user) does not hold. Shared-account SSH environments "
            "are not a supported configuration. Set LORECONVO_SKIP_SSH_WARN=1 "
            "to suppress this warning."
        )


_NETWORK_FS_TYPES = frozenset({
    "nfs", "nfs4", "smbfs", "cifs", "afpfs", "webdav",
})

_MOUNT_LINE_RE = re.compile(r"^.+? on (?P<mountpoint>/.*?) \((?P<options>[^)]*)\)\s*$")


def _best_mount_match(resolved_path: str, mounts: List[tuple]) -> Optional[str]:
    """Return the fstype of the ``(mountpoint, fstype)`` entry whose mountpoint
    is the longest matching prefix of ``resolved_path``, or None if none match."""
    best_type, best_len = None, -1
    for mountpoint, fstype in mounts:
        mountpoint = mountpoint.rstrip("/") or "/"
        if (resolved_path == mountpoint or resolved_path.startswith(mountpoint + "/")) \
                and len(mountpoint) > best_len:
            best_type, best_len = fstype, len(mountpoint)
    return best_type


def _macos_fstype(resolved_path: str) -> Optional[str]:
    """Real filesystem type for ``resolved_path`` on macOS, via `mount`'s output.

    A path under /Volumes/ can be a local external APFS/HFS+ disk, not just a
    network share -- the mountpoint's actual type (parsed here, not guessed
    from the path) is what distinguishes them."""
    try:
        result = subprocess.run(
            ["mount"], capture_output=True, text=True, timeout=5, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    mounts = []
    for line in result.stdout.splitlines():
        m = _MOUNT_LINE_RE.match(line)
        if not m:
            continue
        fstype = m.group("options").split(",")[0].strip().lower()
        mounts.append((m.group("mountpoint"), fstype))
    return _best_mount_match(resolved_path, mounts)


def _linux_fstype(resolved_path: str) -> Optional[str]:
    """Real filesystem type for ``resolved_path`` on Linux, via /proc/mounts."""
    try:
        with open("/proc/mounts", "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return None
    mounts = []
    for line in lines:
        parts = line.split()
        if len(parts) < 3:
            continue
        mounts.append((parts[1], parts[2].lower()))
    return _best_mount_match(resolved_path, mounts)


def _get_mount_fstype(path: str) -> Optional[str]:
    """Return the OS-reported filesystem type name for ``path``'s mount, or
    None if it cannot be determined (unsupported platform, lookup failure)."""
    try:
        resolved = os.path.realpath(path)
    except OSError:
        return None
    if sys.platform == "darwin":
        return _macos_fstype(resolved)
    if sys.platform.startswith("linux"):
        return _linux_fstype(resolved)
    return None


def _check_network_filesystem_warning(db_path: str) -> None:
    """Warn if sessions.db is actually on a network filesystem.

    Checks the real mount filesystem type, not a path prefix: a local
    external disk on macOS mounts under /Volumes/ too, so a /Volumes/ path
    alone is not evidence of a network mount (SH-106181)."""
    if os.environ.get("LORECONVO_SKIP_NETWORK_FS_WARN"):
        return
    path = str(db_path)
    parent = os.path.dirname(path) or "."
    fstype = _get_mount_fstype(parent)
    if fstype in _NETWORK_FS_TYPES:
        logger.warning(
            "sessions.db path '%s' is on a %s network filesystem. "
            "chmod 600 does not prevent access by root-level backup agents "
            "or NFS/SMB servers. Move sessions.db to local storage if this "
            "is a concern. Set LORECONVO_SKIP_NETWORK_FS_WARN=1 to suppress.",
            path, fstype
        )


_IMPORT_FIELD_CAPS = {
    "title": 500,
    "summary": 100_000,
    "list_item": 1_000,
}
_MAX_SESSIONS_PER_FILE = 10_000
_MAX_IMPORT_BYTES = 50 * 1024 * 1024  # 50 MB
_INTERNAL_SOURCES = ("file_memory", "periodic")

_TAG_RATE_WINDOW = 60.0   # seconds per rate-limit window
_TAG_RATE_MAX = 20        # max tag_as_anti_pattern calls per window

# Agent context injection (SH-12766)
MAX_TOPICS_PER_CONFIG = 10
_AGENT_CONTEXT_TOPIC_MAX_LEN = 200
_AGENT_NAME_RE = re.compile(r'^[a-z][a-z0-9-]{1,63}$')
_AGENT_CONTEXT_PROJECT_RE = re.compile(r'^[a-z_][a-z0-9_]{0,63}$')

_STOPWORDS = frozenset({
    "a", "about", "after", "again", "ago", "all", "also", "an", "and",
    "any", "are", "as", "at", "be", "been", "being", "but", "by", "can",
    "could", "did", "do", "does", "done", "down", "during", "each",
    "either", "every", "few", "for", "from", "get", "got", "had", "has",
    "have", "he", "her", "here", "him", "his", "how", "i", "if", "in",
    "into", "is", "it", "its", "just", "like", "may", "me", "more",
    "most", "my", "neither", "new", "no", "nor", "not", "now", "of",
    "off", "on", "once", "only", "or", "other", "our", "out", "over",
    "own", "per", "run", "s", "set", "she", "so", "some", "such", "t",
    "than", "that", "the", "their", "them", "then", "there", "these",
    "they", "this", "those", "through", "to", "too", "under", "up",
    "use", "used", "was", "we", "were", "what", "when", "where", "which",
    "while", "who", "will", "with", "would", "yet", "you", "your",
})


class SessionLimitReachedError(Exception):
    """Raised when the free-tier session limit is reached.

    The BSL 1.1 Additional Use Grant allows personal/non-commercial use
    up to 50 sessions. Exceeding this requires a Pro license.
    """
    pass


def _validate_anti_pattern_schema(conn: sqlite3.Connection) -> None:
    """Validate anti_pattern_sessions schema at startup. Raises RuntimeError on mismatch.

    Checks column presence, PRIMARY KEY structure, FK existence, and FK enforcement.
    Called after CREATE TABLE IF NOT EXISTS so a fresh database always passes.
    """
    EXPECTED_COLS = {"session_id": "TEXT", "tagged_at": "TEXT", "source": "TEXT"}
    cols_info = conn.execute("PRAGMA table_info(anti_pattern_sessions)").fetchall()
    actual_by_name = {row[1]: row for row in cols_info}

    for col in EXPECTED_COLS:
        if col not in actual_by_name:
            row_count = conn.execute(
                "SELECT COUNT(*) FROM anti_pattern_sessions"
            ).fetchone()[0]
            backup_sql = (
                "CREATE TABLE anti_pattern_sessions_bak AS SELECT * FROM anti_pattern_sessions; "
                if row_count > 0 else "(table is empty -- safe to drop without backup)"
            )
            raise RuntimeError(
                f"anti_pattern_sessions schema mismatch: missing column '{col}'. "
                f"Found columns: {list(actual_by_name.keys())}. "
                f"Row count: {row_count}. "
                f"Backup if needed: {backup_sql} "
                f"Then: DROP TABLE anti_pattern_sessions; and restart."
            )

    pk_cols = [row[1] for row in cols_info if row[5] > 0]
    if pk_cols != ['session_id']:
        row_count = conn.execute(
            "SELECT COUNT(*) FROM anti_pattern_sessions"
        ).fetchone()[0]
        if row_count == 0:
            conn.execute("DROP TABLE anti_pattern_sessions")
            conn.executescript("""
                CREATE TABLE anti_pattern_sessions (
                    session_id TEXT NOT NULL,
                    tagged_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
                    source     TEXT NOT NULL DEFAULT 'unknown',
                    PRIMARY KEY (session_id),
                    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_anti_pattern_tagged_at
                    ON anti_pattern_sessions (tagged_at DESC);
            """)
            logger.warning("auto-migrated empty anti_pattern_sessions table to v0.8.0 schema")
            return
        raise RuntimeError(
            f"anti_pattern_sessions PRIMARY KEY mismatch. "
            f"Expected pk=['session_id'], got pk={pk_cols}. "
            f"Row count: {row_count}. "
            "Backup: CREATE TABLE anti_pattern_sessions_bak AS SELECT * FROM anti_pattern_sessions; "
            "DROP TABLE anti_pattern_sessions; then restart to recreate."
        )

    fk_list = conn.execute("PRAGMA foreign_key_list(anti_pattern_sessions)").fetchall()
    fk_cascade = [
        r for r in fk_list
        if r[2] == 'sessions' and r[3] == 'session_id'
        and r[4] == 'id' and r[6] == 'CASCADE'
    ]
    if not fk_cascade:
        row_count = conn.execute(
            "SELECT COUNT(*) FROM anti_pattern_sessions"
        ).fetchone()[0]
        if row_count == 0:
            conn.execute("DROP TABLE anti_pattern_sessions")
            conn.executescript("""
                CREATE TABLE anti_pattern_sessions (
                    session_id TEXT NOT NULL,
                    tagged_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
                    source     TEXT NOT NULL DEFAULT 'unknown',
                    PRIMARY KEY (session_id),
                    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_anti_pattern_tagged_at
                    ON anti_pattern_sessions (tagged_at DESC);
            """)
            logger.warning("auto-migrated empty anti_pattern_sessions table to v0.8.0 schema (FK)")
            return
        recreate_ddl = (
            "CREATE TABLE anti_pattern_sessions ("
            "session_id TEXT NOT NULL, "
            "tagged_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')), "
            "source TEXT NOT NULL DEFAULT 'unknown', "
            "PRIMARY KEY (session_id), "
            "FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE);"
        )
        backup_clause = (
            "Backup: CREATE TABLE anti_pattern_sessions_bak AS SELECT * FROM anti_pattern_sessions; "
            if row_count > 0 else "(table is empty -- safe to drop without backup) "
        )
        raise RuntimeError(
            "anti_pattern_sessions missing FOREIGN KEY to sessions(id) ON DELETE CASCADE. "
            f"Row count: {row_count}. "
            f"{backup_clause}"
            f"DROP TABLE anti_pattern_sessions; {recreate_ddl} then restart."
        )

    fk_status = conn.execute("PRAGMA foreign_keys").fetchone()
    if not fk_status or fk_status[0] != 1:
        raise RuntimeError(
            "PRAGMA foreign_keys = ON failed to take effect after _open_conn(). "
            "Check _open_conn() in database.py -- it must call "
            "conn.execute('PRAGMA foreign_keys = ON') before returning."
        )



_AGENT_CONTEXT_ERROR_MESSAGES = {
    "invalid_agent_name": "agent_name must match ^[a-z][a-z0-9-]{1,63}$.",
    "invalid_project": "project must match ^[a-z_][a-z0-9_]{0,63}$.",
    "invalid_topics": "Each topic must be a non-empty string of at most 200 characters.",
    "too_many_topics": "At most 10 topics are allowed per config.",
    "duplicate_topics": "Topics must be unique after normalization (strip/lowercase).",
    "invalid_max_results": "max_results_per_topic must be an integer between 1 and 10.",
}


def _stored_strings(raw: Optional[str]) -> List[str]:
    """The strings of a stored JSON list; [] for a damaged value, which must
    not keep the store from opening."""
    try:
        value = json.loads(raw or "[]")
    except (ValueError, RecursionError):
        value = None
    if not isinstance(value, list):
        logger.warning("ignored a damaged stored list")
        return []
    return [v for v in value if isinstance(v, str)]


class SessionDatabase(GraphMixin, PortabilityMixin, SemanticMixin, MemoryItemsMixin):
    def __init__(self, config: Optional[Config] = None):
        self.config = config or Config()
        self.config.ensure_db_dir()
        # The hooks log to ~/.loreconvo wherever the database is.
        for data_dir in {os.path.dirname(self.config.db_path), os.path.expanduser("~/.loreconvo")}:
            remediate_permissions(data_dir)
        # In-process write serialization for multi-statement mutations. Also
        # guards reopening self._conn so the idle watchdog's release cannot
        # close it out from under an in-flight write (see release_idle_connection).
        self._write_lock = threading.Lock()
        # _open_conn() sets isolation_level=None, WAL, busy_timeout=10000,
        # foreign_keys=ON, check_same_thread=False, row_factory=Row.
        self._conn = _open_conn(self.config.db_path)
        self._register_connection_functions(self._conn)
        # True only after an explicit close() -- distinguishes a terminal
        # close from an idle-watchdog release, which must keep reopening.
        self._closed = False
        self._lance_index = None  # lazy init; LanceIndex instance when Pro
        self._rebuild_state: dict = {}  # background rebuild progress (see rebuild_lance_index)
        self._rebuild_lock = threading.Lock()  # guards _rebuild_state reads/writes
        self._rebuild_thread: Optional[threading.Thread] = None
        _check_shared_environment_warning()
        _check_network_filesystem_warning(str(self.config.db_path))
        self._init_schema()
        self._maybe_upgrade_lance_compaction()

    @classmethod
    def open_readonly(cls, config: "Config") -> "SessionDatabase":
        """Open a search-capable handle on a `mode=ro` connection (SH-106987).

        Skips every write the normal constructor performs (WAL pragma, schema
        init, Lance compaction upgrade, directory creation), so it never
        creates or modifies a file. Raises sqlite3.Error if the store cannot
        be opened read-only. Release with `release_readonly()`, NOT `close()`
        (close() checkpoints the WAL, which is a write).
        """
        # mode=ro on an idle WAL store still creates empty -wal/-shm files
        # (SH-107000). When neither exists, no connection has the store open,
        # so immutable=1 is safe and creates nothing. If either exists, a
        # writer may be live: stay on plain mode=ro so we see its commits.
        conn = sqlite3.connect(readonly_uri(config.db_path), uri=True)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout=10000")
            cls._register_connection_functions(conn)
        except sqlite3.Error:
            conn.close()
            raise
        db = cls.__new__(cls)
        db.config = config
        db._write_lock = threading.Lock()
        db._conn = conn
        db._closed = False
        db._lance_index = None
        return db

    def release_readonly(self) -> None:
        """Close a handle from open_readonly() without checkpointing."""
        self._closed = True
        conn, self._conn = self._conn, None
        self._lance_index = None
        if conn is not None:
            conn.close()

    @property
    def conn(self) -> sqlite3.Connection:
        """The live connection, reopened lazily if idle-released.

        Fast path reads self._conn without the lock (a plain attribute read/
        write is atomic under the GIL); the lock is only needed to reopen.
        This leaves a narrow window where a reader can be handed a connection
        that the watchdog closes a moment later -- accepted the same way the
        wedged-writer risk is documented in loreconvo's CLAUDE.md, since
        closing the window fully would require every read call site to hold
        _write_lock for its whole duration.
        """
        conn = self._conn
        if conn is not None:
            return conn
        with self._write_lock:
            return self._ensure_conn_locked()

    @conn.setter
    def conn(self, value):
        self._conn = value

    def _ensure_conn_locked(self) -> sqlite3.Connection:
        """Return the live connection, opening one if needed.

        Caller must already hold self._write_lock. Raises if close() was
        called -- a terminal close never reopens; only the idle-watchdog's
        release_idle_connection() does.
        """
        if self._closed:
            raise sqlite3.ProgrammingError(
                "Cannot operate on a closed SessionDatabase; construct a new instance."
            )
        if self._conn is None:
            self._conn = _open_conn(self.config.db_path)
            self._register_connection_functions(self._conn)
        return self._conn

    @staticmethod
    def _register_connection_functions(conn: sqlite3.Connection) -> None:
        conn.create_function(
            "loreconvo_tag_matches",
            2,
            lambda stored, requested: int(
                requested in SessionDatabase._parse_json_field(stored)
            ),
            deterministic=True,
        )

    def release_idle_connection(self) -> None:
        """Close the connection to release the sqlite write lock while idle.

        Called by the idle watchdog instead of exiting the process (SH-13610):
        exiting a stdio server that a client parks (rather than re-spawns) left
        Claude Code/Desktop with a permanently dead MCP connection. Closing the
        connection still rolls back any dangling write transaction and releases
        the write lock -- the original purpose of the watchdog (SH-12881) --
        without killing the process. Blocks on _write_lock so it can never
        close a connection mid-transaction; the next access reopens lazily via
        the `conn` property / _write_context.
        """
        with self._write_lock:
            self._checkpoint_and_close_locked()

    def _checkpoint_and_close_locked(self) -> None:
        """Checkpoint the WAL into sessions.db, then close the connection.

        Caller must hold self._write_lock. SH-105344: without the explicit
        TRUNCATE checkpoint, data stays in sessions.db-wal whenever another
        connection keeps the DB open (SQLite only auto-checkpoints on the
        LAST close), so copying sessions.db alone is not portable. A failed
        checkpoint (e.g. a concurrent reader) is non-fatal: the WAL is intact
        and the next checkpoint folds it in.
        """
        if self._conn is None:
            return
        try:
            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error as exc:
            logger.warning("WAL checkpoint before close failed: %s", exc)
        self._conn.close()
        self._conn = None

    def _init_schema(self):
        self.conn.executescript(SCHEMA_SQL)
        self._migrate_fts_v2()
        self._migrate_add_source_column()
        self._migrate_add_team_memory_columns()
        self._migrate_add_external_tool_session_column()
        self._migrate_index_existing_cooccurrences()
        self._migrate_add_dreaming_columns()
        self._migrate_add_digest_safety_columns()
        self._migrate_add_reasoning_notes_column()
        self._migrate_fts_v3()
        self._migrate_add_project_instructions_column()
        self._migrate_add_previous_summary_column()
        self._migrate_add_summary_source_columns()
        self._migrate_add_cross_product_columns()
        self._migrate_add_cascade_fks()
        self._migrate_add_skill_position_column()
        # LAST among the migrations on purpose: any earlier step that recreates
        # the sessions table or its triggers is repaired by this one (SH-13438).
        self._migrate_fts_v4_external_content_triggers()
        if getattr(self, "_fts_created_over_rows", False):
            self.conn.execute("INSERT INTO sessions_fts(sessions_fts) VALUES('rebuild')")
            self.conn.commit()
            self._fts_created_over_rows = False
        self.conn.executescript(ANTI_PATTERN_SCHEMA_SQL)
        ensure_verbatim_schema(self.conn)
        _validate_anti_pattern_schema(self.conn)
        self._sweep_anti_pattern_orphans()
        self._sweep_cooccurrence_orphans()
        self._sweep_cross_project_cooccurrence_links()
        self._ensure_keep_forever_schema()
        self._migrate_add_agent_context_configs()
        self._migrate_add_memory_items_table()
        self._migrate_add_memory_validity_columns()
        self._migrate_normalize_start_date_utc()
        # Migration: clean up any rows with NULL id (bug where raw SQL
        # inserts bypassed the Session dataclass UUID generation).
        null_rows = self.conn.execute(
            "SELECT rowid, title FROM sessions WHERE id IS NULL"
        ).fetchall()
        if null_rows:
            import uuid
            for row in null_rows:
                new_id = str(uuid.uuid4())
                self.conn.execute(
                    "UPDATE sessions SET id = ? WHERE rowid = ?",
                    (new_id, row['rowid'])
                )
            self.conn.commit()
        self._migrate_normalize_project_names()
        self._migrate_normalize_other_project_names()

    def _migrate_normalize_other_project_names(self):
        """Normalize project names outside the sessions table, once per name.

        Two spellings of one project become one. Nothing is dropped: an item
        whose external_id is taken moves under a changed external_id, and
        differing project texts are joined.
        """
        def renames(table, column="project"):
            names = [r[0] for r in self.conn.execute(
                f"SELECT DISTINCT {column} FROM {table} WHERE {column} IS NOT NULL")]
            return [(project_key(n), n) for n in names if project_key(n) != n]

        projects = renames("projects", "name")
        configs = renames("agent_context_configs")
        items = renames("memory_items") if self._memory_items_available else []
        proposals = renames("dream_proposals") if self._memory_items_available else []
        if not (projects or configs or items or proposals):
            return
        with self._write_context() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                for new, old in projects:
                    self._merge_project_row(conn, new, old)
                for new, old in configs:
                    self._merge_agent_context_configs(conn, new, old)
                if items:
                    # The guard refuses to move one item of a superseded pair;
                    # here both items of every pair move together.
                    guard = conn.execute("SELECT sql FROM sqlite_master WHERE type='trigger' "
                                         "AND name='memory_items_project_link_guard'").fetchone()
                    if guard:
                        conn.execute("DROP TRIGGER memory_items_project_link_guard")
                    for new, old in items:
                        moved = conn.execute(
                            "UPDATE memory_items SET external_id = external_id || '#' || id "
                            "WHERE project = ? AND external_id IN "
                            "(SELECT external_id FROM memory_items WHERE project = ?)", (old, new))
                        if moved.rowcount:
                            logger.warning("project %s merged into %s: %d item(s) got a new external_id",
                                           old, new, moved.rowcount)
                        conn.execute("UPDATE memory_items SET project = ? WHERE project = ?", (new, old))
                    if guard:
                        conn.execute(guard[0])
                for new, old in proposals:
                    conn.execute("UPDATE dream_proposals SET project = ? WHERE project = ?", (new, old))
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

    @staticmethod
    def _merge_project_row(conn, new: str, old: str) -> None:
        """Move project row `old` to the name `new`, joining it with a row already there."""
        columns = "description, expected_skills, default_persona, instructions, created_at"
        moved = conn.execute(f"SELECT {columns} FROM projects WHERE name = ?", (old,)).fetchone()
        if moved is None:
            return  # another process renamed it first
        kept = conn.execute(f"SELECT {columns} FROM projects WHERE name = ?", (new,)).fetchone()
        values = list(moved)
        if kept:
            def join(column):
                texts = [t for t in (kept[column], moved[column]) if t]
                return "\n\n".join(dict.fromkeys(texts)) or None
            skills = _stored_strings(kept["expected_skills"]) + _stored_strings(moved["expected_skills"])
            values = [join("description"), json.dumps(list(dict.fromkeys(skills))),
                      kept["default_persona"] or moved["default_persona"], join("instructions"),
                      kept["created_at"]]
            logger.warning("project %s merged into %s", old, new)
        # copy, repoint, delete: the audit table references the name
        conn.execute(f"INSERT INTO projects (name, {columns}) VALUES (?, ?, ?, ?, ?, ?) "
                     "ON CONFLICT(name) DO UPDATE SET description=excluded.description, "
                     "expected_skills=excluded.expected_skills, default_persona=excluded.default_persona, "
                     "instructions=excluded.instructions", (new, *values))
        conn.execute("UPDATE project_instruction_audit SET project_name = ? WHERE project_name = ?", (new, old))
        conn.execute("DELETE FROM projects WHERE name = ?", (old,))

    @staticmethod
    def _merge_agent_context_configs(conn, new: str, old: str) -> None:
        """Move agent configs to the name `new`.

        An agent with a config under both names keeps the one in use; if both
        or neither are in use, one config gets the topics of both.
        """
        where = "WHERE agent_name = ? AND project = ?"
        for row in conn.execute("SELECT * FROM agent_context_configs WHERE project = ?", (old,)).fetchall():
            agent = row["agent_name"]
            kept = conn.execute(f"SELECT * FROM agent_context_configs {where}", (agent, new)).fetchone()
            in_use = [bool(r and r["enabled"] and r["status"] == "active") for r in (kept, row)]
            if kept is not None and in_use == [False, True]:
                conn.execute(f"DELETE FROM agent_context_configs {where}", (agent, new))
                kept = None
            if kept is None:
                conn.execute(f"UPDATE agent_context_configs SET project = ? {where}", (new, agent, old))
                continue
            if in_use[0] == in_use[1]:
                topics = list(dict.fromkeys(_stored_strings(kept["topics_json"]) + _stored_strings(row["topics_json"])))
                if len(topics) > MAX_TOPICS_PER_CONFIG:
                    logger.warning("agent context of %s for %s: kept %d of %d topics",
                                   agent, new, MAX_TOPICS_PER_CONFIG, len(topics))
                conn.execute(f"UPDATE agent_context_configs SET topics_json = ? {where}",
                             (json.dumps(topics[:MAX_TOPICS_PER_CONFIG]), agent, new))
            conn.execute(f"DELETE FROM agent_context_configs {where}", (agent, old))

    def _migrate_normalize_project_names(self):
        """Normalize all existing project names (SH-103918).

        Reads every distinct non-None project value, computes its canonical
        form via normalize_project_name(), and UPDATEs rows where it differs.
        Idempotent: normalizing an already-normalized name is a no-op.
        """
        rows = self.conn.execute(
            "SELECT DISTINCT project FROM sessions WHERE project IS NOT NULL"
        ).fetchall()
        changes = 0
        for row in rows:
            original = row["project"]
            normalized = normalize_project_name(original)
            if normalized is None or normalized == original:
                continue
            self.conn.execute(
                "UPDATE sessions SET project = ? WHERE project = ?",
                (normalized, original),
            )
            changes += 1
            logger.info(
                "migrate_normalize_project_names: %s -> %s", original, normalized
            )
        if changes:
            self.conn.commit()
            logger.info(
                "migrate_normalize_project_names: total groups normalized = %d",
                changes,
            )

    def _migrate_add_agent_context_configs(self):
        """Create agent_context_configs table (SH-12766, agent context injection).

        One row per (agent_name, project) pair; topics stored as a JSON array
        column (bounded at MAX_TOPICS_PER_CONFIG). Idempotent: CREATE TABLE/INDEX
        IF NOT EXISTS, run unconditionally on every startup -- no PRAGMA
        user_version gate. This deliberately diverges from the architecture
        proposal's version-gated design (SH-12766 disposition, migration HIGH
        findings): a version short-circuit can skip table creation if some other
        component bumped user_version first, leaving agent_context_configs
        missing despite the DB reporting itself "migrated." Following this
        file's existing unconditional-idempotent _migrate_* convention instead
        avoids that failure mode entirely.
        """
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS agent_context_configs (
                agent_name            TEXT NOT NULL,
                project               TEXT NOT NULL,
                topics_json           TEXT NOT NULL DEFAULT '[]',
                max_results_per_topic INTEGER NOT NULL DEFAULT 3
                                          CHECK (max_results_per_topic BETWEEN 1 AND 10),
                enabled               INTEGER NOT NULL DEFAULT 1
                                          CHECK (enabled IN (0, 1)),
                status                TEXT NOT NULL DEFAULT 'active'
                                          CHECK (status IN ('active', 'retired')),
                last_used_at          TEXT,
                retired_at            TEXT,
                created_at            TEXT NOT NULL
                                          DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
                updated_at            TEXT NOT NULL
                                          DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
                PRIMARY KEY (agent_name, project)
            );
            CREATE INDEX IF NOT EXISTS idx_agent_context_configs_project
                ON agent_context_configs(project, enabled);
        """)
        self.conn.commit()

    def _migrate_add_memory_items_table(self):
        """Create memory_items table + indexes (SH-12768, structured memory layer r4).

        Unconditional idempotent CREATE TABLE/INDEX IF NOT EXISTS, run on every
        startup -- the same convention as _migrate_add_agent_context_configs
        (SH-12766), not the schema_migration_log-gated apply/rollback design
        in the architecture proposal (SH-12363 r4). That gated design was
        rejected here for the same reason SH-12766 rejected it: a version
        short-circuit can skip table creation if some other component wrote
        the gate row first, leaving the table missing despite the DB reporting
        itself "migrated." No rollback function is added either, matching
        every other _migrate_* in this file -- these are additive-only.

        Degrades gracefully instead of blocking the whole feature: if this
        SQLite build predates json1 (<3.38.0) memory_items is left disabled
        entirely; if FTS5 is unavailable the table/indexes are still created
        and CRUD works, only full-text search over items is disabled.
        [SH-12768 r4 migration HIGH: "FTS5 prerequisite check blocks entire
        0.8.0 feature with no degraded mode"]

        PRAGMA foreign_keys=ON is already set for every connection in
        _open_conn(), so session_id/closed_by_session_id FK enforcement is
        active without any extra setup here. [r4 HIGH #8]
        """
        self._memory_items_available = False
        self._memory_items_fts_available = False

        version = tuple(
            int(x) for x in
            self.conn.execute("SELECT sqlite_version()").fetchone()[0].split(".")
        )
        if version < (3, 38, 0):
            logger.warning(
                "SQLite %s is older than 3.38.0 (no json_valid()): structured "
                "memory items (decisions/questions/artifacts) are disabled on "
                "this installation.",
                ".".join(str(p) for p in version),
            )
            return

        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS memory_items (
                id                   TEXT NOT NULL
                                     CHECK(
                                       length(id) = 36
                                       AND substr(id, 9, 1) = '-'
                                       AND substr(id, 14, 1) = '-'
                                       AND substr(id, 19, 1) = '-'
                                       AND substr(id, 24, 1) = '-'
                                       AND id = lower(id)
                                     ),
                item_type            TEXT NOT NULL
                                     CHECK(item_type IN ('decision','open_question','artifact')),
                session_id           TEXT REFERENCES sessions(id) ON DELETE SET NULL,
                project              TEXT NOT NULL DEFAULT 'unspecified',
                tags                 TEXT NOT NULL DEFAULT '[]'
                                     CHECK(json_valid(tags) AND tags LIKE '[%]'),
                metadata             TEXT NOT NULL DEFAULT '{}'
                                     CHECK(json_valid(metadata)),
                title                TEXT NOT NULL,
                body                 TEXT,
                status               TEXT NOT NULL
                                     CHECK(
                                       (item_type = 'decision'      AND status IN ('active','retired'))
                                       OR (item_type = 'open_question' AND status IN ('open','answered','wont-answer'))
                                       OR (item_type = 'artifact'      AND status IN ('active','archived'))
                                     ),
                external_id          TEXT,
                closed_at            TEXT,
                closed_reason        TEXT,
                closed_by_session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
                created_at           TEXT NOT NULL,
                updated_at           TEXT NOT NULL,
                PRIMARY KEY (id),
                CHECK(closed_by_session_id IS NULL OR closed_at IS NOT NULL),
                UNIQUE (project, external_id)
            );
            CREATE INDEX IF NOT EXISTS idx_memory_items_project_type_status
                ON memory_items(project, item_type, status);
            CREATE INDEX IF NOT EXISTS idx_memory_items_session_id
                ON memory_items(session_id);
            CREATE INDEX IF NOT EXISTS idx_memory_items_project_external_id
                ON memory_items(project, external_id)
                WHERE external_id IS NOT NULL;
        """)
        self._memory_items_available = True

        # SH-108295: correcting-dream proposals. Additive; no FKs by design (a
        # proposal outlives a deleted item/session as an audit row, read as stale).
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS dream_proposals (
                id                  TEXT PRIMARY KEY NOT NULL
                                    CHECK(
                                      length(id) = 36
                                      AND substr(id, 9, 1) = '-'
                                      AND substr(id, 14, 1) = '-'
                                      AND substr(id, 19, 1) = '-'
                                      AND substr(id, 24, 1) = '-'
                                      AND id = lower(id)
                                    ),
                item_id             TEXT NOT NULL,
                project             TEXT NOT NULL,
                action              TEXT NOT NULL
                                    CHECK(action IN ('retire','answer','wont-answer')),
                evidence_session_id TEXT NOT NULL,
                evidence_field      TEXT NOT NULL
                                    CHECK(evidence_field IN ('summary','decisions','open_questions')),
                evidence_quote      TEXT NOT NULL
                                    CHECK(length(evidence_quote) BETWEEN 20 AND 400),
                reason              TEXT NOT NULL CHECK(length(reason) <= 500),
                status              TEXT NOT NULL DEFAULT 'pending'
                                    CHECK(status IN ('pending','dismissed','applied')),
                run_id              TEXT NOT NULL,
                created_at          TEXT NOT NULL,
                resolved_at         TEXT,
                CHECK((status = 'pending') = (resolved_at IS NULL))
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_dream_proposals_pending_item
                ON dream_proposals(item_id) WHERE status = 'pending';
            CREATE INDEX IF NOT EXISTS idx_dream_proposals_project_status
                ON dream_proposals(project, status);
        """)

        try:
            self.conn.executescript("""
            CREATE VIRTUAL TABLE IF NOT EXISTS memory_items_fts USING fts5(
                title, body, tags,
                content=memory_items,
                content_rowid=rowid
            );
            CREATE TRIGGER IF NOT EXISTS after_insert_memory_items
                AFTER INSERT ON memory_items BEGIN
                    INSERT INTO memory_items_fts(rowid, title, body, tags)
                    VALUES (new.rowid, new.title, new.body, new.tags);
                END;
            CREATE TRIGGER IF NOT EXISTS after_delete_memory_items
                AFTER DELETE ON memory_items BEGIN
                    INSERT INTO memory_items_fts(memory_items_fts, rowid, title, body, tags)
                    VALUES ('delete', old.rowid, old.title, old.body, old.tags);
                END;
            CREATE TRIGGER IF NOT EXISTS after_update_memory_items
                AFTER UPDATE ON memory_items BEGIN
                    INSERT INTO memory_items_fts(memory_items_fts, rowid, title, body, tags)
                    VALUES ('delete', old.rowid, old.title, old.body, old.tags);
                    INSERT INTO memory_items_fts(rowid, title, body, tags)
                    VALUES (new.rowid, new.title, new.body, new.tags);
                END;
        """)
        except Exception:
            logger.warning(
                "SQLite FTS5 extension is not available: memory_items "
                "full-text search is disabled on this installation "
                "(save/query/transition/update still work)."
            )
            return
        self._memory_items_fts_available = True

    def _migrate_add_memory_validity_columns(self):
        """Add supersede/validity columns to memory_items (SH-108208, SH-107294 Part 1).

        Additive and idempotent. 'Superseded' is status='retired' AND
        superseded_by IS NOT NULL (SQLite cannot alter the status CHECK). The
        triggers enforce link integrity in the database; cycle freedom is
        checked by memory_validity.validate_supersede inside BEGIN IMMEDIATE.
        SQLite ADD COLUMN cannot add a cross-column CHECK, so the ordering
        invariant valid_from <= valid_until is enforced by
        memory_validity.validate_validity_window plus the validity_order triggers.
        """
        if not self._memory_items_available:
            return
        have = {r["name"] for r in self.conn.execute("PRAGMA table_info(memory_items)")}
        for col in ("superseded_by", "valid_from", "valid_until"):
            if col not in have:
                self.conn.execute("ALTER TABLE memory_items ADD COLUMN %s TEXT" % col)
        self.conn.executescript("""
            CREATE INDEX IF NOT EXISTS idx_memory_items_superseded_by
                ON memory_items(superseded_by) WHERE superseded_by IS NOT NULL;
            CREATE TRIGGER IF NOT EXISTS memory_items_validity_order_insert_guard
                BEFORE INSERT ON memory_items
                WHEN NEW.valid_from IS NOT NULL AND NEW.valid_until IS NOT NULL
                    AND julianday(NEW.valid_from) > julianday(NEW.valid_until)
            BEGIN
                SELECT RAISE(ABORT, 'invalid_validity_window');
            END;
            CREATE TRIGGER IF NOT EXISTS memory_items_validity_order_update_guard
                BEFORE UPDATE OF valid_from, valid_until ON memory_items
                WHEN NEW.valid_from IS NOT NULL AND NEW.valid_until IS NOT NULL
                    AND julianday(NEW.valid_from) > julianday(NEW.valid_until)
            BEGIN
                SELECT RAISE(ABORT, 'invalid_validity_window');
            END;
            CREATE TRIGGER IF NOT EXISTS memory_items_supersede_guard
                BEFORE UPDATE OF superseded_by ON memory_items
                WHEN NEW.superseded_by IS NOT NULL
            BEGIN
                SELECT RAISE(ABORT, 'invalid_supersede')
                WHERE NEW.status != 'retired'
                   OR NEW.superseded_by = NEW.id
                   OR NOT EXISTS (SELECT 1 FROM memory_items t
                                  WHERE t.id = NEW.superseded_by
                                    AND t.project = NEW.project);
            END;
            CREATE TRIGGER IF NOT EXISTS memory_items_project_link_guard
                BEFORE UPDATE OF project ON memory_items
                WHEN NEW.project != OLD.project AND (
                    OLD.superseded_by IS NOT NULL
                    OR EXISTS (SELECT 1 FROM memory_items p WHERE p.superseded_by = OLD.id))
            BEGIN
                SELECT RAISE(ABORT, 'invalid_supersede');
            END;
        """)
        self.conn.commit()

    def _migrate_normalize_start_date_utc(self):
        """Normalize legacy naive-local start_date to UTC+Z format (SH-100303 r4).

        One-time backfill: converts sessions.start_date values lacking timezone
        designators using the machine's current local offset. Idempotent.
        """
        try:
            unnormalized_count = self.conn.execute("""
                SELECT COUNT(*) FROM sessions
                WHERE start_date NOT LIKE '%Z'
                  AND start_date NOT GLOB '*[+-][0-9][0-9]:[0-9][0-9]'
            """).fetchone()[0]

            if unnormalized_count == 0:
                return

            offset_str = datetime.now().astimezone().strftime('%z')
            offset_formatted = f"{offset_str[:-2]}:{offset_str[-2:]}"

            # Appending the offset makes the value offset-aware, which SQLite
            # converts to UTC on its own. A trailing ' UTC' does NOT work here:
            # 'utc' is a modifier argument, and concatenating it into the time
            # string makes the whole string unparseable, so strftime returns
            # NULL for every row (SH-100511).
            #
            # Rows that still do not parse (malformed or date-only values) are
            # skipped by the IS NOT NULL guard rather than written as NULL --
            # without it one bad row aborts the entire migration on the
            # sessions.start_date NOT NULL constraint, and would blank out an
            # otherwise valid end_date/updated_at.
            start_date_cursor = self.conn.execute("""
                UPDATE sessions
                SET start_date = strftime('%Y-%m-%dT%H:%M:%SZ', start_date || ?)
                WHERE start_date NOT LIKE '%Z'
                  AND start_date NOT GLOB '*[+-][0-9][0-9]:[0-9][0-9]'
                  AND strftime('%Y-%m-%dT%H:%M:%SZ', start_date || ?) IS NOT NULL
            """, (offset_formatted, offset_formatted))
            converted_count = start_date_cursor.rowcount

            self.conn.execute("""
                UPDATE sessions
                SET end_date = strftime('%Y-%m-%dT%H:%M:%SZ', end_date || ?)
                WHERE end_date IS NOT NULL
                  AND end_date NOT LIKE '%Z'
                  AND end_date NOT GLOB '*[+-][0-9][0-9]:[0-9][0-9]'
                  AND strftime('%Y-%m-%dT%H:%M:%SZ', end_date || ?) IS NOT NULL
            """, (offset_formatted, offset_formatted))

            # NOTE (SH-100303 r4 HIGH disposition): the `sessions` table has no
            # `updated_at` column -- verified against storage_core.py's schema.
            # The architecture proposal conflated it with memory_digests.updated_at,
            # a separate table. An UPDATE against sessions.updated_at was removed
            # here: it always raised sqlite3.OperationalError, which the
            # top-level except swallowed silently, aborting this method before
            # the audit-log write below ever ran (isolation_level=None means the
            # start_date/end_date UPDATEs above still committed individually).

            # Records the one unrecoverable assumption this migration makes --
            # a naive-local row's original offset cannot be known, so the
            # machine's current offset stands in for it (SH-100303 r4 HIGH
            # disposition: "the assumed offset is recorded, not hidden").
            self.conn.execute("""
                INSERT OR REPLACE INTO schema_migration_log
                    (migration_name, from_version, to_version)
                VALUES (?, ?, ?)
            """, (
                "normalize_start_date_utc",
                "naive-local (assumed offset unknown)",
                f"utc+z (assumed_offset={offset_formatted}, converted={converted_count})",
            ))

            self.conn.commit()

        except Exception as e:
            logger.error(f"Migration _migrate_normalize_start_date_utc failed: {e}")

    def _migrate_fts_v2(self):
        """Migrate FTS5 index to v2: add tags and open_questions columns.

        The original FTS5 table indexed only (title, summary, decisions).
        v2 adds (tags, open_questions) so searches match tag keywords and
        unresolved questions. This runs on every startup but only rebuilds
        once -- after that the IF NOT EXISTS in FTS_SQL is a no-op.
        """
        needs_rebuild = False
        try:
            cursor = self.conn.execute("SELECT * FROM sessions_fts LIMIT 0")
            col_names = [desc[0] for desc in cursor.description]
            if 'tags' not in col_names:
                needs_rebuild = True
        except sqlite3.OperationalError:
            # FTS table does not exist yet -- fresh install, just create it
            needs_rebuild = False
            self.conn.executescript(FTS_SQL)
            self.conn.executescript(FTS_TRIGGERS)
            # SH-103036: a sessions table that predates sessions_fts already
            # has rows; an empty external-content index makes the first UPDATE
            # fire 'delete' for never-indexed rows -> "malformed". The rebuild
            # runs in _init_schema once every indexed column exists.
            self._fts_created_over_rows = self.conn.execute(
                "SELECT 1 FROM sessions LIMIT 1"
            ).fetchone() is not None
            return

        if not needs_rebuild:
            # Already on v2 schema -- ensure triggers exist (idempotent)
            self.conn.executescript(FTS_SQL)
            self.conn.executescript(FTS_TRIGGERS)
            return

        # --- Rebuild: drop old FTS table and triggers, recreate with v2 schema ---
        self.conn.executescript("""
            DROP TRIGGER IF EXISTS sessions_ai;
            DROP TRIGGER IF EXISTS sessions_au;
            DROP TRIGGER IF EXISTS sessions_ad;
            DROP TABLE IF EXISTS sessions_fts;
        """)

        # Create the new FTS5 table with expanded columns
        self.conn.executescript(FTS_SQL)

        # Repopulate from existing sessions
        self.conn.execute("""
            INSERT INTO sessions_fts(rowid, title, summary, decisions, tags, open_questions)
            SELECT rowid, title, summary, decisions, tags, open_questions
            FROM sessions
        """)

        # Recreate triggers for the new column set
        self.conn.executescript(FTS_TRIGGERS)

    def _migrate_add_source_column(self):
        """Add 'source' column to sessions table if not already present.

        Backward-compatible: existing rows default to 'session'.
        SQLite raises OperationalError on duplicate column add -- that's the
        signal that migration already ran.
        """
        try:
            self.conn.execute(
                "ALTER TABLE sessions ADD COLUMN source TEXT DEFAULT 'session'"
            )
        except sqlite3.OperationalError:
            pass  # column already exists

    def _migrate_add_team_memory_columns(self):
        """Add shared_by, origin_machine, content_hash columns for v0.4.0 team memory.

        Idempotent: each ALTER TABLE is wrapped in try/except for the duplicate-column
        OperationalError that SQLite raises when the column already exists.
        """
        for col_sql in (
            "ALTER TABLE sessions ADD COLUMN shared_by TEXT",
            "ALTER TABLE sessions ADD COLUMN origin_machine TEXT",
            "ALTER TABLE sessions ADD COLUMN content_hash TEXT",
        ):
            try:
                self.conn.execute(col_sql)
            except sqlite3.OperationalError:
                pass  # column already exists

    def _migrate_add_external_tool_session_column(self):
        """Add external_tool_session column for contamination control (RON-00115).

        Idempotent: wrapped in try/except for duplicate-column OperationalError.
        """
        try:
            self.conn.execute(
                "ALTER TABLE sessions ADD COLUMN external_tool_session INTEGER DEFAULT 0"
            )
        except sqlite3.OperationalError:
            pass  # column already exists

    def _migrate_add_reasoning_notes_column(self):
        """Add reasoning_notes column to sessions table if not already present.

        Idempotent: SQLite raises OperationalError on duplicate column add.
        """
        try:
            self.conn.execute(
                "ALTER TABLE sessions ADD COLUMN reasoning_notes TEXT"
            )
        except sqlite3.OperationalError:
            pass  # column already exists

    def _migrate_fts_v3(self):
        """Migrate FTS5 index to v3: add reasoning_notes column.

        Follows the same rebuild pattern as _migrate_fts_v2.
        Must be called after _migrate_add_reasoning_notes_column so the column exists.
        """
        needs_rebuild = False
        try:
            cursor = self.conn.execute("SELECT * FROM sessions_fts LIMIT 0")
            col_names = [desc[0] for desc in cursor.description]
            if 'reasoning_notes' not in col_names:
                needs_rebuild = True
        except sqlite3.OperationalError:
            needs_rebuild = False
            self.conn.executescript(FTS_SQL)
            self.conn.executescript(FTS_TRIGGERS)
            return

        if not needs_rebuild:
            self.conn.executescript(FTS_SQL)
            self.conn.executescript(FTS_TRIGGERS)
            return

        self.conn.executescript("""
            DROP TRIGGER IF EXISTS sessions_ai;
            DROP TRIGGER IF EXISTS sessions_au;
            DROP TRIGGER IF EXISTS sessions_ad;
            DROP TABLE IF EXISTS sessions_fts;
        """)
        self.conn.executescript(FTS_SQL)
        self.conn.execute("""
            INSERT INTO sessions_fts(rowid, title, summary, decisions, tags, open_questions, reasoning_notes)
            SELECT rowid, title, summary, decisions, tags, open_questions, reasoning_notes
            FROM sessions
        """)
        self.conn.executescript(FTS_TRIGGERS)

    def _migrate_fts_v4_external_content_triggers(self):
        """Repair FTS5 external-content triggers on EXISTING databases (SH-13438).

        FTS_TRIGGERS uses CREATE TRIGGER IF NOT EXISTS, so shipping the corrected
        constant fixes only NEWLY created databases -- every already-installed DB
        keeps its broken trigger bodies forever. This migration force-replaces
        them and rebuilds the index to discard tokens the old sessions_ad already
        orphaned (one per re-save, for the life of the product).

        Detection is on the trigger BODY, not a version counter: the defect
        predates any schema-version marker, and the body is the ground truth.
        Idempotent -- a DB whose triggers already carry the 'delete' command is
        left untouched, so this costs one sqlite_master read on normal startup.
        """
        try:
            rows = self.conn.execute(
                "SELECT name, sql FROM sqlite_master "
                "WHERE type = 'trigger' AND name IN ('sessions_au', 'sessions_ad')"
            ).fetchall()
        except sqlite3.OperationalError:
            return  # no schema yet; _init_schema creates the correct form

        if not rows:
            return

        legacy = [r for r in rows if r[1] and "'delete'" not in r[1]]
        if not legacy:
            return

        logger.info(
            "Migrating %d FTS5 trigger(s) to the external-content form and "
            "rebuilding the index (SH-13438).", len(legacy)
        )
        self.conn.executescript("""
            DROP TRIGGER IF EXISTS sessions_ai;
            DROP TRIGGER IF EXISTS sessions_au;
            DROP TRIGGER IF EXISTS sessions_ad;
        """)
        self.conn.executescript(FTS_TRIGGERS)
        # Discard everything the broken triggers left behind. 'rebuild'
        # regenerates the whole index from the content table, so orphaned rows
        # and stale tokens both go away.
        self.conn.execute("INSERT INTO sessions_fts(sessions_fts) VALUES('rebuild')")
        self.conn.commit()

    def _migrate_add_dreaming_columns(self):
        """Add dreaming/recall columns and memory_digests table (v0.6.0).

        Idempotent: each ALTER TABLE is wrapped in try/except for the duplicate-column
        OperationalError that SQLite raises when the column already exists.
        """
        self.conn.executescript(DREAMING_SCHEMA_SQL)
        for col_sql in (
            "ALTER TABLE sessions ADD COLUMN expires_at TEXT",
            "ALTER TABLE sessions ADD COLUMN staleness_hint TEXT",
        ):
            try:
                self.conn.execute(col_sql)
            except sqlite3.OperationalError:
                pass  # column already exists

    def _migrate_add_digest_safety_columns(self):
        """Add source provenance used to reject unsafe memory digests."""
        cols = {
            row[1] for row in self.conn.execute("PRAGMA table_info(memory_digests)")
        }
        if "source_session_ids" not in cols:
            self.conn.execute(
                "ALTER TABLE memory_digests ADD COLUMN source_session_ids TEXT"
            )
        if "safety_invalidated" not in cols:
            self.conn.execute(
                "ALTER TABLE memory_digests "
                "ADD COLUMN safety_invalidated INTEGER DEFAULT 0"
            )
        self.conn.commit()

    def _migrate_add_project_instructions_column(self):
        """Add instructions TEXT column to projects table.

        Idempotent: wrapped in try/except for duplicate-column OperationalError.
        """
        try:
            self.conn.execute(
                "ALTER TABLE projects ADD COLUMN instructions TEXT"
            )
        except sqlite3.OperationalError:
            pass  # column already exists

    def _migrate_add_previous_summary_column(self):
        """Add previous_summary column for session version history (SH-10398).

        Idempotent: uses PRAGMA table_info to skip if column already exists.
        Not indexed in FTS5 -- audit field, not search field.
        """
        cols = {row[1] for row in self.conn.execute("PRAGMA table_info(sessions)")}
        if "previous_summary" not in cols:
            self.conn.execute(
                "ALTER TABLE sessions ADD COLUMN previous_summary TEXT"
            )
            self.conn.commit()

    def _migrate_add_summary_source_columns(self):
        """Add async summarization columns and support tables (SH-10723, v0.7.0).

        New sessions columns: summary_source, summary_retry_count, fallback_reason.
        New tables: cap_state (daily API call budget), schema_migration_log.

        summary_source values: heuristic, summary_pending, claude_api,
                               claude_async, permanently_heuristic
        Idempotent: column adds wrapped in try/except; tables use IF NOT EXISTS.
        """
        for col_sql in (
            "ALTER TABLE sessions ADD COLUMN summary_source TEXT DEFAULT 'heuristic'",
            "ALTER TABLE sessions ADD COLUMN summary_retry_count INTEGER DEFAULT 0",
            "ALTER TABLE sessions ADD COLUMN fallback_reason TEXT",
        ):
            try:
                self.conn.execute(col_sql)
            except sqlite3.OperationalError:
                pass  # column already exists

        # Backfill: existing rows with a summary are pre_migration_unknown.
        # Pre-v0.7.0 summaries may be LLM-quality (from v0.5.1 save_session(summarize=True))
        # or heuristic; we cannot distinguish reliably. Use 'pre_migration_unknown'
        # and do not re-summarize unless user explicitly upgrades via save_session(summarize=True).
        self.conn.execute(
            "UPDATE sessions SET summary_source='pre_migration_unknown' "
            "WHERE summary_source IS NULL AND summary IS NOT NULL"
        )

        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS cap_state (
                date            TEXT PRIMARY KEY,
                calls_today     INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS schema_migration_log (
                migration_name  TEXT PRIMARY KEY,
                applied_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
                from_version    TEXT,
                to_version      TEXT
            );
        """)

        # SH-105343: record the marker session_summarizer._check_schema_ready
        # gates on -- the columns above are now guaranteed present. OR IGNORE
        # keeps a row already written by scripts/loreconvo_migrate_v06_v07.py.
        self.conn.execute(
            "INSERT OR IGNORE INTO schema_migration_log "
            "(migration_name, from_version, to_version) VALUES (?, ?, ?)",
            ("v06_v07", "0.6.x", "0.7.0"),
        )
        self.conn.commit()

    def _migrate_add_cross_product_columns(self):
        """Add Phase 2b cross-product linking columns to sessions (SH-10727, v0.7.1).

        cross_link_opt_out: user can prevent this session from appearing in
          cross-product links (soft suppression; links are filtered, not deleted).
        last_cross_linked_at: debounce timestamp; save-triggered linking skips
          sessions cross-linked within the last 10 minutes.
        Both columns are idempotent (try/except on duplicate-column OperationalError).
        """
        for col_sql in (
            "ALTER TABLE sessions ADD COLUMN cross_link_opt_out INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE sessions ADD COLUMN last_cross_linked_at TEXT DEFAULT NULL",
        ):
            try:
                self.conn.execute(col_sql)
            except sqlite3.OperationalError:
                pass  # column already exists

    def _migrate_add_cascade_fks(self):
        """Add ON DELETE CASCADE to session_links, session_skills, persona_sessions (SH-12795).

        Without CASCADE, prune_expired_sessions() fails with FK constraint errors
        when linked/skilled sessions are deleted. This recreates those tables with
        CASCADE directives. Idempotent: checks if migration already applied by
        inspecting the table CREATE DDL for ON DELETE CASCADE.

        If orphaned rows exist (FK references to deleted sessions), they are cleaned
        up before migration to allow the new tables to be created with CASCADE.
        """
        try:
            result = self.conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='session_links'"
            ).fetchone()
            if result and result[0] and 'ON DELETE CASCADE' in result[0]:
                logger.info("Migration already applied: session_links has ON DELETE CASCADE")
                return
        except Exception as e:
            logger.info(f"Error checking session_links migration status: {e}")

        try:
            logger.info("Starting migration to add ON DELETE CASCADE to foreign keys")

            logger.info("Cleaning up stale migration tables if present")
            self.conn.execute("DROP TABLE IF EXISTS session_links_new")
            self.conn.execute("DROP TABLE IF EXISTS session_skills_new")
            self.conn.execute("DROP TABLE IF EXISTS persona_sessions_new")

            logger.info("Cleaning up orphaned rows in session_links")
            self.conn.execute('''\
                DELETE FROM session_links
                WHERE from_session_id NOT IN (SELECT id FROM sessions)
                   OR to_session_id NOT IN (SELECT id FROM sessions)
            ''')

            logger.info("Cleaning up orphaned rows in session_skills")
            self.conn.execute('''\
                DELETE FROM session_skills
                WHERE session_id NOT IN (SELECT id FROM sessions)
            ''')

            logger.info("Cleaning up orphaned rows in persona_sessions")
            self.conn.execute('''\
                DELETE FROM persona_sessions
                WHERE session_id NOT IN (SELECT id FROM sessions)
            ''')

            logger.info("Creating new session_links table with CASCADE")
            self.conn.execute('''\
                CREATE TABLE session_links_new (
                    from_session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    to_session_id   TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    link_type       TEXT DEFAULT 'continues',
                    PRIMARY KEY (from_session_id, to_session_id)
                )
            ''')

            logger.info("Creating new session_skills table with CASCADE")
            self.conn.execute('''\
                CREATE TABLE session_skills_new (
                    session_id       TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    skill_name       TEXT NOT NULL,
                    skill_source     TEXT,
                    invocation_count INTEGER DEFAULT 1,
                    PRIMARY KEY (session_id, skill_name)
                )
            ''')

            logger.info("Creating new persona_sessions table with CASCADE")
            self.conn.execute('''\
                CREATE TABLE persona_sessions_new (
                    persona_name    TEXT NOT NULL,
                    session_id      TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    relevance_note  TEXT,
                    PRIMARY KEY (persona_name, session_id)
                )
            ''')

            logger.info("Copying data to session_links_new")
            self.conn.execute('''\
                INSERT INTO session_links_new
                SELECT from_session_id, to_session_id, link_type
                FROM session_links
            ''')

            logger.info("Copying data to session_skills_new")
            self.conn.execute('''\
                INSERT INTO session_skills_new
                SELECT session_id, skill_name, skill_source, invocation_count
                FROM session_skills
            ''')

            logger.info("Copying data to persona_sessions_new")
            self.conn.execute('''\
                INSERT INTO persona_sessions_new
                SELECT persona_name, session_id, relevance_note
                FROM persona_sessions
            ''')

            logger.info("Dropping old session_links table")
            self.conn.execute('DROP TABLE session_links')

            logger.info("Dropping old session_skills table")
            self.conn.execute('DROP TABLE session_skills')

            logger.info("Dropping old persona_sessions table")
            self.conn.execute('DROP TABLE persona_sessions')

            logger.info("Renaming session_links_new to session_links")
            self.conn.execute('ALTER TABLE session_links_new RENAME TO session_links')

            logger.info("Renaming session_skills_new to session_skills")
            self.conn.execute('ALTER TABLE session_skills_new RENAME TO session_skills')

            logger.info("Renaming persona_sessions_new to persona_sessions")
            self.conn.execute('ALTER TABLE persona_sessions_new RENAME TO persona_sessions')

            self.conn.commit()
            logger.info("Migration completed successfully: ON DELETE CASCADE applied")

        except Exception as e:
            self.conn.rollback()
            logger.error(f"Migration failed with error: {e}")
            raise

    def _migrate_add_skill_position_column(self):
        """Add a `position` column to session_skills (SH-103920).

        Preserves the order skills were used in. Without it, get_session
        returns skills in alphabetical order because the query planner serves
        the WHERE session_id=? lookup from the (session_id, skill_name)
        primary-key index. Idempotent: no-op when the column already exists.
        """
        skill_cols = {
            row[1] for row in self.conn.execute(
                "PRAGMA table_info(session_skills)"
            ).fetchall()
        }
        if "position" not in skill_cols:
            self.conn.execute(
                "ALTER TABLE session_skills "
                "ADD COLUMN position INTEGER NOT NULL DEFAULT 0"
            )
            self.conn.commit()
            logger.info("Migration: added session_skills.position column")

    # -- keep_forever / session pinning (v0.8.1) --

    def _keep_forever_schema_present(self) -> bool:
        """Quick read-only check: True only if all keep_forever schema components
        are present AND their bodies are valid.

        Called before acquiring the EXCLUSIVE lock to avoid blocking short-lived
        CLI invocations on every startup. Returns False on any error or body
        mismatch (triggers slow path).
        """
        try:
            rows = self.conn.execute("PRAGMA table_info(sessions)").fetchall()
            if not any(row[1] == "keep_forever" for row in rows):
                return False
            view_row = self.conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='view' "
                "AND name='sessions_prunable'"
            ).fetchone()
            if not view_row:
                return False
            view_sql = view_row[0] or ""
            if "keep_forever" not in view_sql or "= 0" not in view_sql:
                return False
            bt_row = self.conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='trigger' "
                "AND name='prevent_delete_pinned_sessions'"
            ).fetchone()
            if not bt_row:
                return False
            bt_sql = bt_row[0] or ""
            if "RAISE(ABORT" not in bt_sql or "LORECONVO_PINNED_SESSION" not in bt_sql:
                return False
            iodt_row = self.conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='trigger' "
                "AND name='sessions_prunable_delete'"
            ).fetchone()
            if not iodt_row:
                return False
            iodt_sql = iodt_row[0] or ""
            if "keep_forever = 0" not in iodt_sql:
                return False
            return True
        except Exception:
            return False

    def _ensure_keep_forever_schema(self) -> None:
        """Ensure keep_forever column, view, index, and triggers exist. Idempotent.

        Fast path: if _keep_forever_schema_present() returns True, returns
        immediately without acquiring any lock.

        Slow path: acquires BEGIN EXCLUSIVE for DDL serialization. EXCLUSIVE
        failure raises RuntimeError immediately.
        """
        if self._keep_forever_schema_present():
            return
        saved_isolation = self.conn.isolation_level
        self.conn.isolation_level = None
        try:
            try:
                self.conn.execute("BEGIN EXCLUSIVE")
            except Exception as exc:
                raise RuntimeError(
                    "LoreConvo: keep_forever migration failed to acquire exclusive lock. "
                    "Another process may be holding the DB connection. "
                    "Recovery: ensure no other LoreConvo processes are running, then restart. "
                    "Path: " + str(self.config.db_path)
                ) from exc
            try:
                self._run_keep_forever_migration()
                self.conn.execute("COMMIT")
            except Exception:
                try:
                    self.conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
        finally:
            self.conn.isolation_level = saved_isolation

    def _run_keep_forever_migration(self) -> None:
        """Execute migration steps inside an already-open EXCLUSIVE transaction."""
        rows = list(self.conn.execute("PRAGMA table_info(sessions)"))
        if not rows:
            raise RuntimeError(
                "LoreConvo: sessions table not found. The database may be corrupted "
                "or not a LoreConvo database. "
                "Recovery: restore sessions.db from your most recent backup. "
                "Path: " + str(self.config.db_path)
            )
        try:
            self.conn.execute("SELECT COUNT(*) FROM sessions LIMIT 1").fetchone()
        except sqlite3.DatabaseError as exc:
            raise RuntimeError(
                "LoreConvo: sessions table is inaccessible despite table_info returning "
                "rows. The database may be partially corrupted. "
                "Recovery: restore sessions.db from your most recent backup. "
                "Path: " + str(self.config.db_path)
            ) from exc

        col_map = {row[1]: row for row in rows}
        if "keep_forever" not in col_map:
            self.conn.execute(
                "ALTER TABLE sessions ADD COLUMN keep_forever INTEGER NOT NULL DEFAULT 0"
            )
        else:
            row = col_map["keep_forever"]
            if row[2].upper() != "INTEGER":
                raise RuntimeError(
                    "LoreConvo: keep_forever column has type {!r} (expected INTEGER). "
                    "Schema modified by incompatible tool. "
                    "Recovery: (1) back up sessions.db, "
                    "(2) ALTER TABLE sessions RENAME COLUMN keep_forever TO keep_forever_old, "
                    "(3) ALTER TABLE sessions ADD COLUMN keep_forever INTEGER NOT NULL DEFAULT 0, "
                    "(4) UPDATE sessions SET keep_forever = "
                    "CASE WHEN typeof(keep_forever_old)='integer' "
                    "AND keep_forever_old IN (0,1) THEN keep_forever_old ELSE 0 END.".format(row[2])
                )
            if row[3] != 1 or str(row[4]).strip("'") != "0":
                logger.warning(
                    "keep_forever column has non-standard nullability=%s or default=%s; "
                    "expected NOT NULL DEFAULT 0. Values coerced to 0/1 by application code.",
                    row[3], row[4]
                )

        existing_indexes = {
            r[0] for r in self.conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            )
        }
        if "idx_sessions_keep_forever" not in existing_indexes:
            _create_keep_forever_index(self.conn)

        trigger_row = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='trigger' "
            "AND name='prevent_delete_pinned_sessions'"
        ).fetchone()
        if trigger_row is None:
            self.conn.execute(_CREATE_TRIGGER_SQL)
        else:
            sql_body = trigger_row[0] or ""
            if "RAISE(ABORT" not in sql_body or "LORECONVO_PINNED_SESSION" not in sql_body:
                logger.warning(
                    "Trigger prevent_delete_pinned_sessions has unexpected body; recreating."
                )
                self.conn.execute("DROP TRIGGER prevent_delete_pinned_sessions")
                self.conn.execute(_CREATE_TRIGGER_SQL)

        view_row = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='view' AND name='sessions_prunable'"
        ).fetchone()
        if view_row is None:
            self.conn.execute(_CREATE_SESSIONS_PRUNABLE_VIEW_SQL)
        else:
            view_sql = view_row[0] or ""
            if "keep_forever" not in view_sql or "= 0" not in view_sql:
                logger.warning(
                    "sessions_prunable view has unexpected body; recreating."
                )
                self.conn.execute("DROP TRIGGER IF EXISTS sessions_prunable_delete")
                self.conn.execute("DROP VIEW sessions_prunable")
                self.conn.execute(_CREATE_SESSIONS_PRUNABLE_VIEW_SQL)

        del_trigger_row = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='trigger' "
            "AND name='sessions_prunable_delete'"
        ).fetchone()
        if del_trigger_row is None:
            self.conn.execute(_CREATE_SESSIONS_PRUNABLE_DELETE_SQL)
        else:
            del_sql = del_trigger_row[0] or ""
            if "keep_forever = 0" not in del_sql:
                logger.warning(
                    "sessions_prunable_delete trigger has unexpected body; recreating."
                )
                self.conn.execute("DROP TRIGGER sessions_prunable_delete")
                self.conn.execute(_CREATE_SESSIONS_PRUNABLE_DELETE_SQL)

        row = self.conn.execute(
            "SELECT COUNT(*) FROM sessions WHERE keep_forever=1"
        ).fetchone()
        pinned_count = row[0] if row else 0
        logger.info("keep_forever schema ready; %d session(s) pinned.", pinned_count)

    def set_keep_forever(self, session_id: str, keep_forever: bool) -> bool:
        """Set or clear keep_forever on a session. Returns False if not found.

        When pinning: clears expires_at atomically in the same UPDATE.
        When unpinning: leaves expires_at unchanged.
        """
        with self.conn:
            if keep_forever:
                cursor = self.conn.execute(
                    "UPDATE sessions SET keep_forever=1, expires_at=NULL WHERE id=?",
                    (session_id,),
                )
            else:
                cursor = self.conn.execute(
                    "UPDATE sessions SET keep_forever=0 WHERE id=?",
                    (session_id,),
                )
        return cursor.rowcount > 0

    def prune_expired_sessions(self, cutoff_ts: str) -> int:
        """Delete sessions with expires_at < cutoff_ts, excluding pinned. Returns count deleted.

        INSTEAD OF triggers on views do not update cursor.rowcount on the originating
        DELETE, so we must count rows before deletion to get the accurate count.
        """
        expired_ids = [
            r["id"] for r in self.conn.execute(
                "SELECT id FROM sessions_prunable "
                "WHERE julianday(expires_at) < julianday(?)", (cutoff_ts,)
            ).fetchall()
        ]
        with self.conn:
            self.conn.execute(
                "DELETE FROM sessions_prunable "
                "WHERE julianday(expires_at) < julianday(?)", (cutoff_ts,)
            )
        if not expired_ids:
            logger.debug(
                "prune_expired_sessions: 0 rows deleted before %s "
                "(no expired unpinned sessions, or all matching sessions are pinned).",
                cutoff_ts
            )
        else:
            self._lance_delete_safe(expired_ids)
        return len(expired_ids)

    # -- Anti-pattern storage (v0.8.0) --

    @contextmanager
    def _write_context(self):
        """Structural write-lock context manager. ALL mutations MUST use this.

        Acquires self._write_lock and yields the live connection (reopening
        it if the idle watchdog released it). Does not manage transactions --
        callers issue BEGIN IMMEDIATE / COMMIT / ROLLBACK explicitly (required
        for cross-process serialization via SQLite WAL). Read-only SELECT
        calls do NOT use this context manager.
        """
        with self._write_lock:
            yield self._ensure_conn_locked()

    def _sweep_anti_pattern_orphans(self):
        """Startup fallback: remove orphaned anti_pattern_sessions rows.

        Called after _ensure_schema. Safe to run repeatedly; no-op when all
        rows have matching sessions entries. Logs a warning with the count if
        any orphans are removed (indicates prior FK enforcement gap).
        """
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self.conn.execute("""
                DELETE FROM anti_pattern_sessions
                WHERE session_id NOT IN (SELECT id FROM sessions)
            """)
            orphan_count = self.conn.execute("SELECT changes()").fetchone()[0]
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

        if orphan_count > 0:
            logger.warning(
                "Startup sweep removed %d orphaned anti_pattern_sessions rows. "
                "PRAGMA foreign_keys may not have been enforced on all prior connections. "
                "Verify _open_conn() is used for every connection in database.py.",
                orphan_count,
            )

    def _sweep_cooccurrence_orphans(self):
        """Startup cleanup: remove orphaned session_cooccurrences rows (SH-100951).

        Rows whose session_id references a deleted sessions row are legacy
        residue from deletes performed before FK enforcement existed or
        through connections that bypassed _open_conn(). The schema declares
        ON DELETE CASCADE, but CASCADE only fires when PRAGMA foreign_keys=ON,
        which SQLite defaults OFF per connection. All current delete paths
        (delete_session, prune_expired_sessions) go through _open_conn()
        connections with FK enforcement, so no new orphans accumulate -- this
        sweep repairs existing damage only. Idempotent: a second run removes
        0 rows and does not error. Logs the count removed so a customer with
        a large repair sees what happened.
        """
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self.conn.execute("""
                DELETE FROM session_cooccurrences
                WHERE session_id NOT IN (SELECT id FROM sessions)
            """)
            orphan_count = self.conn.execute("SELECT changes()").fetchone()[0]
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

        if orphan_count > 0:
            logger.warning(
                "Startup sweep removed %d orphaned session_cooccurrences rows. "
                "These are legacy residue from deletes performed before FK "
                "enforcement existed or through connections that bypassed "
                "_open_conn(). No new orphans should accumulate through the "
                "supported path.",
                orphan_count,
            )

    def _sweep_cross_project_cooccurrence_links(self):
        """Startup cleanup: remove stale cross-project auto:cooccurrence links (SH-104737).

        SH-104211 stopped _auto_link_cooccurrences and the get_related_sessions
        cooc_rows query from creating or surfacing links between sessions in
        different projects, but it was a forward fix only: session_links rows
        already written by the old code stay in the database. This sweep
        deletes those existing rows. NULL-safe: uses the same `IS` comparison
        as the SH-104211 fix, so two NULL-project sessions are treated as the
        same project (not cross-project) and are left alone. Manual links and
        auto:embedding links are untouched regardless of project. Idempotent:
        a second run deletes 0 rows and does not error.
        """
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self.conn.execute("""
                DELETE FROM session_links
                WHERE link_type = 'auto:cooccurrence'
                  AND rowid IN (
                      SELECT sl.rowid
                      FROM session_links sl
                      JOIN sessions s1 ON sl.from_session_id = s1.id
                      JOIN sessions s2 ON sl.to_session_id = s2.id
                      WHERE sl.link_type = 'auto:cooccurrence'
                        AND NOT (s2.project IS s1.project)
                  )
            """)
            removed_count = self.conn.execute("SELECT changes()").fetchone()[0]
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

        if removed_count > 0:
            logger.warning(
                "Startup sweep removed %d stale cross-project auto:cooccurrence "
                "session_links rows (SH-104737). These were written before "
                "SH-104211 scoped cooccurrence auto-linking to same-project "
                "sessions; no new cross-project auto:cooccurrence links should "
                "accumulate through the supported path.",
                removed_count,
            )

    def _check_rate_limit_db(self, conn) -> bool:
        """DB-backed rate limit check. Called inside an open BEGIN IMMEDIATE transaction.

        Returns True if the call is within the rate limit, False if exceeded.
        Caller must already hold _write_lock (via _write_context).
        """
        import time as _time
        now = _time.time()
        now_iso = _time.strftime('%Y-%m-%dT%H:%M:%SZ', _time.gmtime(now))

        row = conn.execute(
            "SELECT window_start, call_count FROM anti_pattern_rate_state WHERE operation = 'tag'"
        ).fetchone()

        if row is None:
            conn.execute(
                "INSERT INTO anti_pattern_rate_state (operation, window_start, call_count) "
                "VALUES ('tag', ?, 1)",
                (now_iso,)
            )
            return True

        try:
            window_start_ts = calendar.timegm(
                _time.strptime(row[0], '%Y-%m-%dT%H:%M:%SZ')
            )
        except ValueError:
            logger.warning(
                "anti_pattern_rate_state: malformed window_start %r, resetting rate window",
                row[0],
            )
            window_start_ts = now - _TAG_RATE_WINDOW - 1

        if now - window_start_ts > _TAG_RATE_WINDOW:
            conn.execute(
                "UPDATE anti_pattern_rate_state SET window_start = ?, call_count = 1 "
                "WHERE operation = 'tag'",
                (now_iso,)
            )
            return True

        if row[1] >= _TAG_RATE_MAX:
            return False

        conn.execute(
            "UPDATE anti_pattern_rate_state SET call_count = call_count + 1 "
            "WHERE operation = 'tag'"
        )
        return True

    def mark_anti_pattern(self, session_id: str,
                           source: str = "unknown",
                           reason: str = "") -> str:
        """Mark a session as an anti-pattern. Idempotent.

        Returns 'added' or 'already_present'. Writes an audit log row on every call.

        Raises:
            ValueError: on invalid session_id format.
            LookupError: if session does not exist.
            RuntimeError: if rate limit exceeded (use str(exc) for the error message).
        """
        if not isinstance(session_id, str) or not session_id.strip() or len(session_id) > 255:
            raise ValueError("Invalid session_id: must be a non-empty string <= 255 chars")

        source = (source or "unknown").strip()[:128]
        reason = redact_text(reason or "").strip()[:500]

        with self._write_context() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if not self._check_rate_limit_db(conn):
                    conn.execute("ROLLBACK")
                    raise RuntimeError("rate_limit_exceeded: tag_as_anti_pattern")

                row = conn.execute(
                    "SELECT id FROM sessions WHERE id = ?", (session_id,)
                ).fetchone()
                if row is None:
                    conn.execute("ROLLBACK")
                    raise LookupError(f"Session not found: {session_id}")

                conn.execute(
                    "INSERT OR IGNORE INTO anti_pattern_sessions (session_id, source) VALUES (?, ?)",
                    (session_id, source)
                )
                # Capture changes() immediately after INSERT OR IGNORE, before audit INSERT
                changes = conn.execute("SELECT changes()").fetchone()[0]

                conn.execute(
                    "INSERT INTO anti_pattern_audit_log (session_id, action, source, reason) "
                    "VALUES (?, 'tag', ?, ?)",
                    (session_id, source, reason or None)
                )
                conn.execute("COMMIT")
            except (LookupError, RuntimeError):
                raise
            except Exception:
                conn.execute("ROLLBACK")
                raise

        return "added" if changes else "already_present"

    def remove_anti_pattern(self, session_id: str,
                             source: str = "unknown",
                             reason: str = "") -> str:
        """Remove an anti-pattern tag from a session. Idempotent.

        Returns 'removed' or 'not_present'. Writes an audit log row only on
        successful removal (no-op path skips audit).

        Raises:
            ValueError: on invalid session_id format.
        """
        if not isinstance(session_id, str) or not session_id.strip() or len(session_id) > 255:
            raise ValueError("Invalid session_id: must be a non-empty string <= 255 chars")

        source = (source or "unknown").strip()[:128]
        reason = redact_text(reason or "").strip()[:500]

        with self._write_context() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    "DELETE FROM anti_pattern_sessions WHERE session_id = ?",
                    (session_id,)
                )
                changes = conn.execute("SELECT changes()").fetchone()[0]

                if changes > 0:
                    conn.execute(
                        "INSERT INTO anti_pattern_audit_log (session_id, action, source, reason) "
                        "VALUES (?, 'untag', ?, ?)",
                        (session_id, source, reason or None)
                    )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

        return "removed" if changes else "not_present"

    def get_anti_patterns(
        self,
        topic: Optional[str] = None,
        limit: int = 10,
        project: Optional[str] = None,
    ) -> list:
        """Retrieve sessions marked as anti-patterns.

        Returns a list of dicts with a 'truncated' boolean. Mirrors the
        MCP server's get_anti_patterns tool so the fallback script and CLI
        can delegate here instead of re-implementing the query.

        Args:
            topic: Optional keyword to filter within anti-patterns. Omit
                   for all anti-patterns ordered by recency. When provided,
                   uses FTS5 search_sessions with a fan-out heuristic;
                   result may be truncated if anti-patterns are sparse.
            limit: Max results to return (1-100). Defaults to 10.
            project: Restrict to a specific project.
        """
        if not isinstance(limit, int) or limit < 1 or limit > 100:
            return [{"error": "limit must be an integer 1-100", "status": "error"}]

        topic_clean = (topic or "").strip()[:500]
        project_clean = project_key(project) if project else None
        truncated = False

        if not topic_clean:
            params: list = []
            sql = (
                "SELECT s.* FROM sessions s "
                "JOIN anti_pattern_sessions ap ON ap.session_id = s.id"
            )
            if project_clean is not None:
                sql += " WHERE s.project = ?"
                params.append(project_clean)
            sql += " ORDER BY s.start_date DESC LIMIT ?"
            params.append(limit)
            rows = self.conn.execute(sql, params).fetchall()
            sessions_list = [self._row_to_session(r) for r in rows]
        else:
            fetch_limit = min(limit * 4, 400)
            fts_results = self.search_sessions(
                query=topic_clean,
                project=project,
                limit=fetch_limit,
            )
            if not fts_results:
                sessions_list = []
            else:
                candidate_ids = [r.session.id for r in fts_results]
                placeholders = ",".join("?" * len(candidate_ids))
                anti_ids = set(
                    row[0] for row in self.conn.execute(
                        "SELECT session_id FROM anti_pattern_sessions "
                        "WHERE session_id IN ({})".format(placeholders),
                        candidate_ids,
                    ).fetchall()
                )
                sessions_list = [
                    r.session for r in fts_results if r.session.id in anti_ids
                ][:limit]
            truncated = len(sessions_list) < limit

        return [
            {
                "session_id": s.id or "",
                "session_title": s.title or "",
                "date": s.start_date or "",
                "project": s.project or "",
                "summary": (s.summary or "")[:2000],
                "decisions": list(s.decisions) if isinstance(s.decisions, list) else [],
                "open_questions": list(s.open_questions) if isinstance(s.open_questions, list) else [],
                "truncated": truncated,
            }
            for s in sessions_list
        ]

    def _migrate_index_existing_cooccurrences(self):
        """Populate session_cooccurrences for existing sessions on first run.

        Idempotent: only runs when the table is empty, indicating first install
        of this schema version. Subsequent startups skip the work.
        Skips rows with NULL id (legacy migration artifact).
        """
        count = self.conn.execute(
            "SELECT COUNT(*) FROM session_cooccurrences"
        ).fetchone()[0]
        if count > 0:
            return  # already indexed

        rows = self.conn.execute(
            "SELECT id, summary, decisions, project, tags FROM sessions WHERE id IS NOT NULL"
        ).fetchall()
        for row in rows:
            self._index_session_cooccurrences(
                row[0], row[1], row[2], row[3], row[4]
            )

    @staticmethod
    def _extract_keywords(text: str, top_n: int = 30) -> List[tuple]:
        """Extract top-N keywords from text using simple term frequency.

        Returns list of (term, frequency) tuples sorted descending by frequency.
        Only includes tokens of 3+ characters not in the stopword list.
        """
        if not text:
            return []
        tokens = re.findall(r'[a-z]{3,}', text.lower())
        counts: dict = {}
        for token in tokens:
            if token not in _STOPWORDS:
                counts[token] = counts.get(token, 0) + 1
        return sorted(counts.items(), key=lambda x: x[1], reverse=True)[:top_n]

    def _index_session_cooccurrences(
        self,
        session_id: str,
        summary: Optional[str],
        decisions_json: Optional[str],
        project: Optional[str],
        tags_json: Optional[str],
    ) -> None:
        """Index keyword co-occurrences for a session.

        Extracts keywords from summary, decisions, project, and tags.
        Stores results in session_cooccurrences, replacing any prior index
        for this session (idempotent for re-saves).
        """
        self.conn.execute(
            "DELETE FROM session_cooccurrences WHERE session_id = ?",
            (session_id,)
        )

        parts: List[str] = []
        if summary:
            parts.append(summary)
        if decisions_json:
            try:
                decisions = json.loads(decisions_json)
                if isinstance(decisions, list):
                    parts.extend(str(d) for d in decisions)
            except (json.JSONDecodeError, TypeError):
                parts.append(str(decisions_json))
        if project:
            parts.append(project)

        text = " ".join(parts)
        keywords = self._extract_keywords(text)
        for term, freq in keywords:
            self.conn.execute(
                "INSERT OR REPLACE INTO session_cooccurrences (term, session_id, frequency) "
                "VALUES (?, ?, ?)",
                (term, session_id, freq)
            )

        # Boost tags as explicit terms (frequency 5 to weight them above noise)
        if tags_json:
            try:
                tags = json.loads(tags_json)
                if isinstance(tags, list):
                    for tag in tags:
                        if isinstance(tag, str):
                            tag_term = re.sub(r'[^a-z]', '', tag.lower())
                            if len(tag_term) >= 3 and tag_term not in _STOPWORDS:
                                self.conn.execute(
                                    "INSERT OR REPLACE INTO session_cooccurrences "
                                    "(term, session_id, frequency) VALUES (?, ?, ?)",
                                    (tag_term, session_id, 5)
                                )
            except (json.JSONDecodeError, TypeError):
                pass

    def _auto_link_cooccurrences(self, session_id: str, min_shared_terms: int = 3) -> None:
        """Create auto-links for sessions sharing >= min_shared_terms terms.

        Links are stored in session_links with link_type='auto:cooccurrence'.
        Uses INSERT OR IGNORE so manual links are never overwritten.
        Caps at 20 new links per session to avoid link explosion.
        Same-project scoping enforced (SH-104211): candidates must share the
        source session's project, mirroring _auto_link_embeddings's policy.
        """
        candidates = self.conn.execute(
            """SELECT sc2.session_id, COUNT(*) as shared_count
               FROM session_cooccurrences sc1
               JOIN session_cooccurrences sc2 ON sc1.term = sc2.term
               JOIN sessions s1 ON sc1.session_id = s1.id
               JOIN sessions s2 ON sc2.session_id = s2.id
               WHERE sc1.session_id = ?
                 AND sc2.session_id != ?
                 AND s2.project IS s1.project
               GROUP BY sc2.session_id
               HAVING COUNT(*) >= ?
               ORDER BY shared_count DESC
               LIMIT 20""",
            (session_id, session_id, min_shared_terms)
        ).fetchall()

        for row in candidates:
            other_id = row[0]
            self.conn.execute(
                "INSERT OR IGNORE INTO session_links "
                "(from_session_id, to_session_id, link_type) VALUES (?, ?, 'auto:cooccurrence')",
                (session_id, other_id)
            )

    # -- Consolidation / digest / context payloads (SH-101929/101930) --

    def consolidate_memories_payload(
        self,
        project: str,
        surface: Optional[str] = None,
        max_sessions: int = 50,
        mode: str = "heuristic",
        dedup: Optional[str] = None,
    ) -> dict:
        """Run memory consolidation for (project, surface) (SH-101930).

        Shared core version of the consolidate_memories tool body: the
        HeuristicConsolidator wiring, lore_dir resolution, and the
        on-demand trigger live in ONE place; the fallback script and
        loreconvo-cli are second callers of this method. Only
        mode='heuristic' exists. Any other value (including 'llm', which
        never shipped) is rejected with status='mode_unavailable' instead
        of silently running heuristic (SH-107124); nothing runs and no
        daily consolidation is consumed.
        """
        from .consolidation import HeuristicConsolidator

        if mode != "heuristic":
            return {
                "status": "mode_unavailable",
                "mode_requested": mode,
                "available_modes": ["heuristic"],
                "message": (
                    f"consolidate_memories mode={mode!r} is not available. "
                    "Only mode='heuristic' is supported; no consolidation was run."
                ),
            }

        lore_dir = str(Path(self.config.db_path).parent)
        consolidator = HeuristicConsolidator(lore_dir=lore_dir)
        return consolidator.consolidate(
            project=project,
            surface=surface,
            db=self,
            max_sessions=max_sessions,
            mode="heuristic",
            is_pro=self.config.is_pro,
            trigger="on-demand",
            dedup=dedup,
        )

    def memory_digest_payload(
        self,
        project: str,
        surface: Optional[str],
        disable: Optional[bool] = None,
        max_tokens: int = 2000,
    ) -> dict:
        """Assemble the get_memory_digest MCP response envelope (SH-101930).

        Shared core version of the server.py tool body: the optional
        disable write, the no_digest envelope, and the max_tokens
        truncation live in ONE place; the fallback script and
        loreconvo-cli are second callers of this method.
        """
        if disable is not None:
            self.update_digest_disabled(project, surface, disabled=disable)
        digest = self.get_memory_digest(project, surface)
        if digest is None:
            return {
                "status": "no_digest",
                "message": "No memory digest found. Run consolidate_memories to generate one.",
                "project": project,
                "surface": surface,
            }
        digest_md = digest.get("digest_markdown", "")
        if digest_md and max_tokens > 0:
            estimated_tokens = len(digest_md) // 4
            if estimated_tokens > max_tokens:
                # Truncate at estimated token boundary (max_tokens * 4 chars)
                truncate_at = max_tokens * 4
                digest_md = digest_md[:truncate_at] + (
                    "\n\n[TRUNCATED -- request smaller max_tokens or "
                    "run consolidation with fewer sources]"
                )
        return {
            "status": "ok",
            "project": digest["project"],
            "surface": digest["surface"],
            "mode": digest.get("mode", "heuristic"),
            "source_count": digest.get("source_count", 0),
            "updated_at": digest.get("updated_at", ""),
            "disabled": bool(digest.get("disabled", 0)),
            "digest_markdown": digest_md,
            "decisions": digest.get("decisions"),
            "open_questions": digest.get("open_questions"),
            "known_stack": digest.get("known_stack"),
        }

    def compose_session(
        self, *, title: str, surface: str, summary: str,
        decisions: Optional[List[str]] = None, artifacts: Optional[List[str]] = None,
        open_questions: Optional[List[str]] = None, tags: Optional[List[str]] = None,
        skills_used: Optional[List[str]] = None, project: Optional[str] = None,
        start_date: Optional[str] = None, end_date: Optional[str] = None,
        session_id: Optional[str] = None, external_tool_session: bool = False,
        reasoning_notes: Optional[str] = None,
    ) -> tuple:
        """Build the Session a save_session call describes, without saving it.

        With the session_id of an existing record, that record's artifacts and
        start_date are kept unless the caller supplies them. Shared by the MCP
        server and the Hermes provider. Returns (session, fields_truncated).
        """
        existing = self.get_session(session_id) if session_id is not None else None
        if existing:
            artifacts = artifacts or existing.artifacts
            start_date = start_date or existing.start_date
        session = Session(
            title=title, surface=surface, summary=summary,
            decisions=decisions or [], artifacts=artifacts or [],
            open_questions=open_questions or [], tags=_normalize_tags(tags),
            skills_used=skills_used or [], project=project,
            external_tool_session=external_tool_session,
            reasoning_notes=reasoning_notes or None,
        )
        if session_id is not None:
            session.id = session_id
        if start_date:
            session.start_date = start_date
        if end_date:
            session.end_date = end_date
        return session, truncate_session_fields(session)

    def pin_session_payload(self, session_id: str, keep_forever: object = True) -> dict:
        """The pin_session tool body, shared by the MCP server and the Hermes provider."""
        # Explicit bool coercion: accept True/False/1/0/"true"/"false"/"1"/"0"
        if isinstance(keep_forever, str):
            kf_lower = keep_forever.lower()
            if kf_lower in ("true", "1"):
                keep_forever = True
            elif kf_lower in ("false", "0"):
                keep_forever = False
            else:
                return {"ok": False, "code": "invalid_param",
                        "message": "keep_forever must be true or false; got an unrecognized string."}
        elif isinstance(keep_forever, int) and not isinstance(keep_forever, bool):
            # Reject non-0/1 integers [r6 HIGH #6]
            if keep_forever not in (0, 1):
                return {"ok": False, "code": "invalid_param",
                        "message": "keep_forever as an integer must be 0 or 1."}
            keep_forever = bool(keep_forever)
        elif not isinstance(keep_forever, bool):
            return {"ok": False, "code": "invalid_param",
                    "message": "keep_forever must be a boolean."}

        if not _pinning_enabled(self):
            return {"ok": False, "code": "feature_disabled",
                    "message": "Session pinning is disabled by configuration."}

        sid, err = parse_session_id(session_id)
        if err:
            return err
        try:
            found = self.set_keep_forever(sid, keep_forever)
        except Exception as exc:
            logging.getLogger("loreconvo").error(
                "pin_session DB error for session %s: %s", sid, exc, exc_info=True
            )
            return {"ok": False, "code": "db_error",
                    "message": "Database error occurred. Check logs for details."}
        if not found:
            return {"ok": False, "code": "session_not_found",
                    "message": "No session found with the given id."}
        logging.getLogger("loreconvo").info(
            "pin_session: %s set to keep_forever=%s", sid, keep_forever
        )
        return {"ok": True, "session_id": sid, "keep_forever": keep_forever}

    def inspect_sessions_payload(
        self, session_id: Optional[str] = None, search: Optional[str] = None,
        tag: Optional[str] = None, surface: Optional[str] = None,
        since: Optional[str] = None, limit: int = 20, show_stats: bool = False,
    ) -> dict:
        """The inspect_sessions tool body, shared by the MCP server and the Hermes provider."""
        if session_id:
            session = self.get_session(session_id)
            if not session:
                return {"error": f"Session {session_id} not found"}
            decision_status = self.apply_decision_status([session], include_resolved=True)
            return {
                "id": session.id,
                "title": session.title,
                "decision_status": decision_status,
                "date": session.start_date[:16] if session.start_date else "",
                "surface": session.surface,
                "project": session.project,
                "tags": session.tags,
                "summary": session.summary,
                "decisions": session.decisions,
                "artifacts": session.artifacts,
                "open_questions": session.open_questions,
                "skills_used": session.skills_used,
                "keep_forever": 1 if session.keep_forever else 0,
            }

        sessions = self.inspect_sessions(
            search=search, tag=tag, surface=surface, since=since, limit=limit
        )

        result: dict = {
            "sessions": [
                {
                    "id": s.id[:8] if s.id else "",
                    "full_id": s.id,
                    "date": s.start_date[:10] if s.start_date else "",
                    "surface": s.surface,
                    "tags": s.tags,
                    "title": s.title,
                }
                for s in sessions
            ],
            "count": len(sessions),
        }

        if show_stats:
            result["stats"] = self.get_inspect_stats()

        return result

    def context_for_payload(
        self,
        topic: str,
        max_results: int = 5,
        include_external: bool = False,
        semantic: bool = False,
        include_passages: bool = True,
        include_resolved: bool = False,
    ) -> List[dict]:
        """Assemble the get_context_for MCP response (SH-101930).

        Retrieves via get_context_for() and applies the SH-13436 trust
        framing in one place -- the fallback script and loreconvo-cli get
        the same untrusted-session-content boundary as the MCP tool.
        SH-106986: open questions are rendered status-aware (resolved rows
        hidden unless include_resolved); each item carries question_status
        'applied' or 'unavailable' so machine callers know whether the list
        is authoritative.
        """
        results = self.get_context_for(
            topic, max_results, include_external=include_external,
            semantic=semantic, include_passages=include_passages,
        )
        question_status = self.apply_question_status(
            [r.session for r in results], include_resolved=include_resolved)
        decision_status = self.apply_decision_status(
            [r.session for r in results], include_resolved=include_resolved)
        out = []
        for r in results:
            s = r.session
            # SH-13436: wrap content-bearing fields in the untrusted-session-content
            # delimiter. session_title/date/match_score stay raw (not recalled
            # content -- metadata only). Only non-empty strings are wrapped.
            # SH-106224: passages are recalled conversation text -- same treatment
            # as decisions/open_questions.
            passages = r.passages if include_passages else []
            out.append({
                "session_title": s.title,
                "date": s.start_date,
                "summary": trust_framing.wrap_untrusted(s.summary) if s.summary else s.summary,
                "decisions": [trust_framing.wrap_untrusted(d) if d else d for d in s.decisions] if s.decisions else s.decisions,
                "open_questions": [trust_framing.wrap_untrusted(q) if q else q for q in s.open_questions] if s.open_questions else s.open_questions,
                "passages": [trust_framing.wrap_untrusted(p) if p else p for p in passages] if passages else [],
                "match_score": r.match_score,
                "question_status": question_status,
                "decision_status": decision_status,
            })
        return out

    def close(self):
        with self._write_lock:
            self._closed = True
            self._checkpoint_and_close_locked()
            # SH-104068: drop the LanceIndex (and the ~120 MB embedding model
            # it holds). A closed DB that is still referenced -- e.g. by a
            # pytest class instance that outlives the test -- otherwise pins
            # the model; across a test suite that reached 15-31 GB.
            self._lance_index = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    @staticmethod
    def compute_content_hash(title: str, summary: str, created_at: str) -> str:
        """Compute a stable SHA-256 hash for deduplication on merge."""
        raw = f"{title}|{summary}|{created_at}"
        return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()

    @staticmethod
    def _get_origin_machine() -> str:
        return os.environ.get("LORECONVO_USER_ID", "") or socket.gethostname()

    # -- Session CRUD --

    def record_session_source(self, session_id, surface, external_session_id=None,
                              id_source=None, transcript_path=None) -> None:
        """Link a session to the tool session it came from (SH-106224)."""
        with self._write_context():
            exists = self.conn.execute(
                "SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if not exists:
                raise ValueError(f"session not found: {session_id}")
            _verbatim.record_source(
                self.conn, session_id, surface,
                external_session_id=external_session_id,
                id_source=id_source, transcript_path=transcript_path)

    # Where each surface keeps transcripts, as glob patterns under the root.
    _TRANSCRIPT_ROOTS = {
        s.name: s.root for s in _verbatim.SURFACES.values()
        if s.reader is not None and s.root is not None}
    _TRANSCRIPT_GLOBS = {
        s.name: s.glob for s in _verbatim.SURFACES.values()
        if s.reader is not None and s.root is not None}

    def verbatim_status(self) -> dict:
        row = self.conn.execute(
            "SELECT count(DISTINCT session_id), count(*), coalesce(sum(char_count), 0) "
            "FROM session_chunks").fetchone()
        return {
            "enabled": _verbatim.verbatim_capture_enabled(Path(self.config.db_path).parent),
            "sessions_with_text": row[0], "chunks": row[1], "chars": row[2],
        }

    def set_verbatim_capture(self, enabled: bool) -> None:
        save_verbatim_capture(Path(self.config.db_path).parent, enabled)

    def delete_verbatim(self, session_id=None) -> int:
        with self._write_context():
            return _verbatim.delete_chunks(self.conn, session_id)

    def _transcript_index(self, transcript_roots=None) -> dict:
        """Map (surface, transcript file stem) -> path for files on disk."""
        roots = dict(self._TRANSCRIPT_ROOTS)
        if transcript_roots:
            roots = dict(transcript_roots)
        index = {}
        ambiguous = set()
        for surface, root in roots.items():
            pattern = os.path.join(os.path.expanduser(root), self._TRANSCRIPT_GLOBS[surface])
            stem_of = _verbatim.SURFACES[surface].stem_of
            for path in sorted(glob.glob(pattern)):
                stem = stem_of(path)
                if stem is None:
                    continue
                key = (surface, stem)
                if key in index and index[key] != path:
                    ambiguous.add(key)
                    continue
                index[key] = path
        for key in ambiguous:
            del index[key]
        return index

    def backfill_verbatim(self, apply: bool = False, transcript_roots=None) -> dict:
        """Store conversation text for past sessions whose transcript survives.

        Dry run by default: reports what it would do and writes nothing.
        Sessions that already have text are skipped, so an interrupted run
        can be restarted. A session with no source record is first matched
        to a transcript by its own id (hook-saved Claude Code and Cowork
        sessions use the tool's id as their key); that is the only place the
        id match is used, and with apply=True it is written down as a source
        record.
        """
        db_dir = Path(self.config.db_path).parent
        if apply and not _verbatim.verbatim_capture_enabled(db_dir):
            raise RuntimeError(
                "Verbatim capture is off. Turn it on before running a backfill.")
        index = self._transcript_index(transcript_roots)
        # Custom roots are scanned above, so the reader must accept them too
        # (SH-106804); otherwise every such transcript reads as missing.
        extra_roots = tuple(os.path.expanduser(r) for r in
                            (transcript_roots or {}).values())
        report = {
            "applied": bool(apply), "sessions_total": 0, "already_filled": 0,
            "seeded": 0, "fillable": 0, "filled": 0, "chunks_written": 0,
            "no_source": 0, "no_reader": 0, "no_transcript": 0, "estimated_chars": 0,
        }
        filled = {r[0] for r in self.conn.execute(
            "SELECT DISTINCT session_id FROM session_chunks")}
        sources = {}
        for r in self.conn.execute(
                "SELECT session_id, surface, external_session_id, transcript_path "
                "FROM session_sources"):
            sources.setdefault(r[0], []).append((r[1], r[2], r[3]))
        session_ids = [r[0] for r in self.conn.execute("SELECT id FROM sessions")]
        for sid in session_ids:
            report["sessions_total"] += 1
            if sid in filled:
                report["already_filled"] += 1
                continue
            candidates = list(sources.get(sid, []))
            seeded_surface = None
            if not candidates:
                for surface in self._TRANSCRIPT_GLOBS:
                    if (surface, sid) in index:
                        candidates = [(surface, sid, index[(surface, sid)])]
                        seeded_surface = surface
                        break
            if not candidates:
                report["no_source"] += 1
                continue
            readable = [c for c in candidates if c[0] in _verbatim.READERS]
            if not readable:
                report["no_reader"] += 1
                continue
            surface, external_id, stored_path = readable[0]
            path = stored_path if stored_path and os.path.exists(stored_path) else None
            if path is None and external_id:
                path = index.get((surface, external_id))
            if path is None:
                report["no_transcript"] += 1
                continue
            try:
                exchanges = _verbatim.READERS[surface](path, extra_roots=extra_roots)
            except (_verbatim.FormatDrift, _verbatim.SnapshotError):
                exchanges = []
            if not exchanges:
                report["no_transcript"] += 1
                continue
            if seeded_surface is not None:
                report["seeded"] += 1
            report["fillable"] += 1
            report["estimated_chars"] += sum(len(e) for e in exchanges)
            if not apply:
                continue
            with self._write_context() as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    _verbatim.record_source(
                        conn, sid, surface, external_session_id=external_id,
                        id_source="seed:session_id" if seeded_surface else None,
                        transcript_path=path)
                    # An explicit backfill is the user asking for the text back,
                    # so it lifts an earlier delete's watermark (SH-106804).
                    conn.execute(
                        "DELETE FROM session_text_purges WHERE session_id = ?", (sid,))
                    written = _verbatim.store_exchanges(
                        conn, sid, surface, exchanges, redact_text, source="backfill")
                    conn.execute("COMMIT")
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
            report["filled"] += 1
            report["chunks_written"] += written
        return report

    def save_session(self, session: Session) -> str:
        if not session.id:
            raise ValueError(
                "Session id must not be None or empty. "
                "Use the Session dataclass (which auto-generates a UUID) "
                "instead of raw SQL inserts."
            )
        # Redact secret-shaped text before any further processing (hashing,
        # truncation, insert) [r4/sec-H6]. Redact before cap, never after
        # [r4/ops-L1], so the marker can't be pushed past the field cap.
        session.title, _ = redact_secrets(session.title)
        session.summary, _ = redact_secrets(session.summary)
        if session.reasoning_notes:
            session.reasoning_notes, _ = redact_secrets(session.reasoning_notes)
        session.decisions = [redact_secrets(d)[0] for d in session.decisions]
        session.artifacts = [redact_secrets(a)[0] for a in session.artifacts]
        session.open_questions = [redact_secrets(q)[0] for q in session.open_questions]
        truncate_session_fields(session)
        # SH-103918: normalize project name on write so the store never
        # accumulates spelling variants of the same project.
        session.project = project_key(session.project) or None
        existing = self.conn.execute(
            "SELECT summary, project, surface, source, external_tool_session, "
            "start_date FROM sessions WHERE id = ?",
            (session.id,),
        ).fetchone()
        # Enforce BSL 1.1 free-tier session limit.
        # Pro mode (valid LORECONVO_PRO license key) bypasses this check.
        if not existing and not self.config.is_pro:
            current_count = self.session_count()
            if current_count >= self.config.max_free_sessions:
                raise SessionLimitReachedError(
                    f"Free tier limit reached: {current_count} of "
                    f"{self.config.max_free_sessions} sessions stored. "
                    f"Upgrade at {LORECONVO_UPGRADE_URL} to unlock unlimited "
                    "sessions, then set your LORECONVO_PRO license key."
                )
        content_hash = (
            session.content_hash
            or self.compute_content_hash(session.title, session.summary, session.created_at)
        )
        origin_machine = session.origin_machine or self._get_origin_machine()
        self.conn.execute(
            """INSERT INTO sessions
               (id, title, surface, project, start_date, end_date, summary,
                decisions, artifacts, open_questions, tags, created_at, source,
                shared_by, origin_machine, content_hash, external_tool_session,
                reasoning_notes, previous_summary)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
               source = excluded.source,
               shared_by = excluded.shared_by,
               origin_machine = excluded.origin_machine,
               content_hash = excluded.content_hash,
               external_tool_session = excluded.external_tool_session,
               reasoning_notes = excluded.reasoning_notes,
               previous_summary = CASE
                   WHEN sessions.summary IS NOT excluded.summary
                   THEN sessions.summary
                   ELSE sessions.previous_summary
               END""",
            (
                session.id, session.title, session.surface, session.project,
                session.start_date, session.end_date, session.summary,
                json.dumps(session.decisions), json.dumps(session.artifacts),
                json.dumps(session.open_questions), json.dumps(session.tags),
                session.created_at, session.source,
                session.shared_by, origin_machine, content_hash,
                1 if session.external_tool_session else 0,
                session.reasoning_notes if session.reasoning_notes else None,
                None,
            )
        )
        if existing and any((
            existing["summary"] != session.summary,
            existing["project"] != session.project,
            existing["surface"] != session.surface,
            existing["source"] != session.source,
            bool(existing["external_tool_session"])
            != session.external_tool_session,
            existing["start_date"] != session.start_date,
        )):
            self._invalidate_memory_digests_for_session_scope(
                existing["project"], existing["surface"]
            )
            self._invalidate_memory_digests_for_session_scope(
                session.project, session.surface
            )
        # Preserve insertion order via the position column (SH-103920).
        # INSERT OR REPLACE updates position in place, so a same-set re-save
        # reorders correctly without needing a delete-first. (A shrink that
        # removes a skill is out of scope here -- that is a pre-existing,
        # separate behaviour and a delete-first would also break the
        # cascade-safety invariant in test_database_cascade_safety.py.)
        for position, skill_name in enumerate(session.skills_used):
            self.conn.execute(
                """INSERT OR REPLACE INTO session_skills
                   (session_id, skill_name, invocation_count, position)
                   VALUES (?, ?, 1, ?)""",
                (session.id, skill_name, position)
            )
        self.conn.commit()

        # SH-106986: mirror open questions into memory_items as a SEPARATE
        # short transaction after the session commit; never fails the save.
        if session.open_questions:
            self._mirror_open_questions_safe(session.id)
        if session.decisions:
            self._mirror_decisions_safe(session.id)

        # Index co-occurrences and auto-link related sessions (additive, non-blocking)
        try:
            self._index_session_cooccurrences(
                session.id,
                session.summary,
                json.dumps(session.decisions),
                session.project,
                json.dumps(session.tags),
            )
            self._auto_link_cooccurrences(session.id)
            self.conn.commit()
        except Exception:
            pass  # co-occurrence index is best-effort; never fail a save

        # Dual-write to Lance index (Pro only, errors never propagate)
        self._lance_write_safe(session)

        # Phase 2a: embedding-based auto-link (Pro only, errors never propagate)
        self._auto_link_embeddings(session)

        # Phase 2b: save-triggered cross-product linking (Pro only, best-effort)
        try:
            self.cross_link_session(session.id, session.summary or "")
        except Exception:
            pass

        return session.id

    def cross_link_session(self, session_id: str, session_text: str) -> int:
        """Trigger save-time cross-product linking for a LoreConvo session.

        Queries the LoreDocs docs.lance index for semantically similar documents,
        writes up to 5 links into LoreDocs cross_product_links. Pro-only.
        Updates sessions.last_cross_linked_at for debounce.

        Returns count of links written (0 if LoreDocs unavailable, not Pro, etc).
        """
        import logging as _logging
        log = _logging.getLogger(__name__)

        if not self.config.is_pro:
            return 0

        # Check debounce
        now_str = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
        row = self.conn.execute(
            "SELECT last_cross_linked_at FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
        if row and row["last_cross_linked_at"]:
            try:
                last = datetime.fromisoformat(row["last_cross_linked_at"].replace("Z", "+00:00"))
                if (datetime.now(timezone.utc) - last).total_seconds() < CROSS_LINK_DEBOUNCE_SECS:
                    return 0
            except Exception:
                pass

        # Check session opt-out
        opt_row = self.conn.execute(
            "SELECT cross_link_opt_out FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
        if opt_row and opt_row["cross_link_opt_out"]:
            return 0

        # Discover LoreDocs and its Lance index
        # (SH-100670: direct sqlite3 access -- the loredocs package is not
        # importable from LoreConvo's isolated tool-runner environment.)
        try:
            ld_db = discover_loredocs_db()
        except LoreDocsAccessError as exc:
            log.warning(
                "cross_link_session: LoreDocs installed but unreachable (%s)",
                exc,
            )
            return 0
        if ld_db is None:
            log.debug("cross_link_session: LoreDocs not installed")
            return 0

        lance_path = get_lancedb_path(ld_db)
        if lance_path is None:
            log.debug(
                "cross_link_session: LoreDocs installed but Pro index not "
                "built (docs.lance missing) -- skipping auto cross-link"
            )
            return 0

        query_text = session_text[:2000] if session_text else ""
        if not query_text:
            return 0

        try:
            import lancedb as _lancedb
            from .hybrid_search import get_shared_embedding_model

            # Same BGE-small model as before, ONNX-quantized. Vectors differ
            # slightly from the old torch fp32 output, which is why the 0.8.7
            # CHANGELOG recommends a one-time rebuild_index.
            model = get_shared_embedding_model(CROSS_LINK_EMBEDDING_MODEL)
            q_vec = next(iter(model.embed([query_text]))).tolist()

            ld_lance_db = _lancedb.connect(str(lance_path))
            table = ld_lance_db.open_table("docs")
            raw = table.search(
                q_vec, vector_column_name="vector", query_type="vector"
            ).limit(50).to_list()

            # Deduplicate to best distance per doc_id
            best: dict = {}
            for r in raw:
                did = r.get("doc_id")
                dist = r.get("_distance", 999.0)
                if not did:
                    continue
                if dist > CROSS_LINK_L2_THRESHOLD:
                    continue
                if did not in best or dist < best[did]:
                    best[did] = dist

            # Write cross-product links directly into the LoreDocs DB
            # (SH-100670 bridge; mirrors VaultStorage._write_cross_product_link
            # and the LoreDocs->LoreConvo write precedent).
            written = 0
            with _connect_readwrite(ld_db) as conn:
                _verify_schema(conn)
                # SH-106636: acquire the write lock BEFORE count/rank/insert/
                # evict so concurrent writers are serialized.  Without this,
                # two save_session calls can both count 500, both select the
                # same lowest-similarity victim, both INSERT, and both attempt
                # to DELETE that victim -- one DELETE is a no-op (row already
                # gone) and the document ends up at 501 auto links.
                conn.execute("BEGIN IMMEDIATE")
                for did, dist in sorted(best.items(), key=lambda x: x[1])[:CROSS_LINK_CAP]:
                    if written >= CROSS_LINK_CAP:
                        break
                    # Check vault opt-out
                    vault_row = conn.execute(
                        """SELECT v.cross_link_opt_out FROM documents d
                           JOIN vaults v ON d.vault_id = v.id
                           WHERE d.id = ? AND d.deleted = 0""",
                        (did,)
                    ).fetchone()
                    if not vault_row or vault_row[0]:
                        continue
                    cosine = max(0.0, 1.0 - dist)
                    new_score = round(cosine, 4)
                    # SH-106620: per-document lifetime cap, counted on the
                    # doc endpoint in both directions (same rule as
                    # VaultStorage.cross_link_doc). At cap, replace the
                    # lowest-similarity auto link only if this one scores
                    # higher; otherwise skip. Manual links never count.
                    lowest_to_evict = None
                    if count_doc_auto_links(conn, did) >= LIFETIME_AUTO_LINK_CAP:
                        lowest = doc_auto_links_lowest_first(conn, did, limit=1)
                        if not lowest or not (new_score > lowest[0]["similarity_score"]):
                            continue
                        lowest_to_evict = lowest[0]["id"]
                    status = write_cross_product_link(
                        conn,
                        source_product="loreconvo",
                        source_id=session_id,
                        target_product="loredocs",
                        target_id=did,
                        similarity_score=new_score,
                        embedding_model=CROSS_LINK_EMBEDDING_MODEL,
                        embedding_dim=CROSS_LINK_EMBEDDING_DIM,
                        link_type="auto",
                        tier_required="pro",
                    )
                    if lowest_to_evict is not None and status == "created":
                        conn.execute(
                            "DELETE FROM cross_product_links WHERE id = ?",
                            (lowest_to_evict,),
                        )
                    written += 1

            self.conn.execute(
                "UPDATE sessions SET last_cross_linked_at = ? WHERE id = ?",
                (now_str, session_id),
            )
            self.conn.commit()
            log.debug("cross_link_session: wrote %d links for session %s", written, session_id)
            return written
        except LoreDocsSchemaError as exc:
            log.warning("cross_link_session: LoreDocs schema too old (%s)", exc)
            return 0
        except Exception as exc:
            log.warning("cross_link_session: unavailable (%s)", type(exc).__name__)
            return 0

    def get_session(self, session_id: str) -> Optional[Session]:
        """Return one session, or None.

        ``skills_used`` is returned in insertion order (the order skills were
        saved), not alphabetical -- preserved via the ``position`` column
        (SH-103920).
        """
        row = self.conn.execute(
            "SELECT * FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
        if not row:
            return None
        session = self._row_to_session(row)
        skills = self.conn.execute(
            "SELECT skill_name FROM session_skills WHERE session_id = ? "
            "ORDER BY position, skill_name",
            (session_id,)
        ).fetchall()
        session.skills_used = [s["skill_name"] for s in skills]
        return session

    def get_recent_sessions(
        self, limit: int = 10, days_back: int = 30,
        project: Optional[str] = None, skill: Optional[str] = None,
        include_external: bool = False,
        include_expired: bool = False,
        surface: Optional[str] = None,
    ) -> List[Session]:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days_back)).isoformat().replace('+00:00', 'Z')
        query = "SELECT * FROM sessions WHERE start_date >= ? AND (source IS NULL OR source NOT IN ('periodic', 'file_memory'))"
        query += session_visibility_clause(
            include_external=include_external, include_expired=include_expired
        )
        params = [cutoff]

        if project:
            query += " AND project = ?"
            params.append(project_key(project))

        if skill:
            query += " AND id IN (SELECT session_id FROM session_skills WHERE skill_name = ?)"
            params.append(skill)

        if surface:
            query += " AND surface = ?"
            params.append(surface)

        query += " ORDER BY start_date DESC LIMIT ?"
        params.append(limit)

        rows = self.conn.execute(query, params).fetchall()
        return [self._row_to_session(r) for r in rows]

    # FTS5 query preprocessing lives in storage_core -- the single definition
    # shared with the fallback script. These remain as staticmethods so
    # existing callers and tests keep working.
    _expand_compound_token = staticmethod(expand_compound_token)
    _sanitize_fts_query = staticmethod(sanitize_fts_query)

    def _search_filter_sql(self, persona, tags, skills, normalized_project,
                           include_external, include_expired, after, before):
        """Filter clauses shared by summary search and chunk search.

        Returns (sql_fragment, params). The fragment starts with ' AND' or is
        empty and refers to the sessions table as s.
        """
        sql = session_visibility_clause(
            "s.", include_external=include_external, include_expired=include_expired)
        params = []
        if after is not None:
            sql += " AND s.start_date >= ?"
            params.append(after)
        if before is not None:
            sql += " AND s.start_date < ?"
            params.append(before)
        if persona:
            sql += " AND s.id IN (SELECT session_id FROM persona_sessions WHERE persona_name LIKE ?)"
            params.append(persona + "%")
        if normalized_project is not None:
            sql += " AND s.project = ?"
            params.append(normalized_project)
        if skills:
            placeholders = ",".join("?" * len(skills))
            sql += f" AND s.id IN (SELECT session_id FROM session_skills WHERE skill_name IN ({placeholders}))"
            params.extend(skills)
        if tags:
            tag_checks = " OR ".join(
                "loreconvo_tag_matches(s.tags, ?) = 1" for _ in tags)
            sql += f" AND ({tag_checks})"
            params.extend(tags)
        return sql, params

    def _fetch_sessions_by_ids(self, session_ids, filter_sql, filter_params):
        """Load sessions by id, applying the same filters as summary search."""
        if not session_ids:
            return []
        placeholders = ",".join("?" * len(session_ids))
        rows = self.conn.execute(
            f"SELECT s.* FROM sessions s "
            f"WHERE s.id IN ({placeholders}){filter_sql}",
            list(session_ids) + list(filter_params)).fetchall()
        return [SearchResult(session=self._row_to_session(row), match_score=0.0)
                for row in rows]

    def _search_chunk_hits(self, query, limit, filter_sql, filter_params,
                           snippet_tokens=48, max_passage_chars=300,
                           passages_per_session=3):
        """Chunk search with the session filters applied inside the query.

        Falls back to an any-word match when the all-words match finds
        nothing, unless the query holds a precise lookup token.
        """
        fts_query = self._sanitize_fts_query(query)
        hits = _verbatim.search_chunks(
            self.conn, fts_query, limit,
            passages_per_session=passages_per_session,
            session_filter_sql=filter_sql, session_filter_params=filter_params,
            snippet_tokens=snippet_tokens, max_chars=max_passage_chars)
        if not hits and not has_precise_lookup_token(query):
            or_query = self._sanitize_fts_query(query, match_any=True)
            if or_query != fts_query:
                hits = _verbatim.search_chunks(
                    self.conn, or_query, limit,
                    passages_per_session=passages_per_session,
                    session_filter_sql=filter_sql,
                    session_filter_params=filter_params,
                    snippet_tokens=snippet_tokens, max_chars=max_passage_chars)
        return hits

    def _merge_chunk_hits(self, base, query, limit, include_passages,
                          filter_sql, filter_params, snippet_tokens=48,
                          max_passage_chars=300, passages_per_session=3):
        """Merge verbatim chunk hits into summary results (SH-106224).

        A session found by both lists ranks higher (reciprocal rank fusion).
        Any failure in the chunk index returns the summary results untouched.
        """
        try:
            hits = self._search_chunk_hits(
                query, limit * 3, filter_sql, filter_params,
                snippet_tokens=snippet_tokens,
                max_passage_chars=max_passage_chars,
                passages_per_session=passages_per_session)
        except sqlite3.Error as exc:
            logger.warning("Verbatim chunk search failed; using summaries only: %s", exc)
            return base
        if not hits:
            return base
        by_id = {r.session.id: r for r in base}
        missing = [h["session_id"] for h in hits if h["session_id"] not in by_id]
        for result in self._fetch_sessions_by_ids(missing, filter_sql, filter_params):
            by_id[result.session.id] = result
        hits = [h for h in hits if h["session_id"] in by_id]
        merged = _rrf_merge(
            [{"session_id": r.session.id} for r in base],
            [{"session_id": h["session_id"]} for h in hits],
            k=60, limit=limit)
        chunk_info = {h["session_id"]: h for h in hits}
        out = []
        for row in merged:
            result = by_id[row["session_id"]]
            info = chunk_info.get(result.session.id)
            if info is not None:
                if include_passages:
                    result.passages = list(info["passages"])
                if not result.match_score:
                    result.match_score = abs(info["rank"])
            out.append(result)
        return out

    def search_sessions(
        self, query: str, persona: Optional[str] = None,
        tags: Optional[List[str]] = None, skills: Optional[List[str]] = None,
        project: Optional[str] = None, limit: int = 10,
        include_external: bool = False,
        semantic: bool = False,
        include_expired: bool = False,
        after: Optional[str] = None,
        before: Optional[str] = None,
        include_passages: bool = True,
        snippet_tokens: int = 48,
        max_passage_chars: int = 300,
        passages_per_session: int = 3,
    ) -> List[SearchResult]:
        normalized_project = project_key(project) if project else None
        filter_sql, filter_params = self._search_filter_sql(
            persona, tags, skills, normalized_project,
            include_external, include_expired, after, before)
        # Semantic path: Pro tier + Lance index available
        if semantic and self.config.is_pro:
            lance = self._get_lance_index()
            if lance.is_available():
                session_ids = lance.search(
                    query,
                    project=normalized_project,
                    limit=limit * 3,
                    half_life_days=SEARCH_HALF_LIFE_DAYS,
                )
                if session_ids:
                    base = self._fetch_sessions_for_semantic(
                        session_ids, persona, tags, skills, limit, include_external,
                        include_expired=include_expired,
                        after=after, before=before, project=normalized_project,
                    )
                    return self._merge_chunk_hits(
                        base, query, limit, include_passages,
                        filter_sql, filter_params,
                        snippet_tokens=snippet_tokens,
                        max_passage_chars=max_passage_chars,
                        passages_per_session=passages_per_session)
            # Fall through to FTS5 if Lance unavailable or no results

        fts_query = self._sanitize_fts_query(query)
        sql = """
            SELECT s.*, sessions_fts.rank
            FROM sessions s
            JOIN sessions_fts ON s.rowid = sessions_fts.rowid
            WHERE sessions_fts MATCH ?
        """
        sql += filter_sql
        params = [fts_query] + list(filter_params)

        sql += " ORDER BY sessions_fts.rank LIMIT ?"
        params.append(limit)

        rows = self.conn.execute(sql, params).fetchall()

        # SH-106145: an AND query across every derived keyword returns
        # nothing the moment one keyword is absent from a summary, even
        # when the other keywords uniquely identify the right session.
        # Retry once with the same tokens OR-ed together (still BM25-
        # ranked, so sessions matching more terms still sort first)
        # instead of surfacing zero results.
        if not rows and not has_precise_lookup_token(query):
            or_query = self._sanitize_fts_query(query, match_any=True)
            if or_query != fts_query:
                or_params = list(params)
                or_params[0] = or_query
                rows = self.conn.execute(sql, or_params).fetchall()

        results = []
        for row in rows:
            session = self._row_to_session(row)
            results.append(SearchResult(
                session=session,
                match_score=abs(row["rank"]) if row["rank"] else 0.0
            ))

        return self._merge_chunk_hits(
            results, query, limit, include_passages, filter_sql, filter_params,
            snippet_tokens=snippet_tokens,
            max_passage_chars=max_passage_chars,
            passages_per_session=passages_per_session)

    def _attach_passages(self, results, query, known):
        """Give semantic results the same stored-text passages FTS results get.

        Reuses passages already found by the FTS search and runs one chunk
        search limited to the remaining sessions (SH-106804). Any chunk
        index failure leaves the results without passages.
        """
        found = {r.session.id: r.passages for r in known if r.passages}
        missing = [r.session.id for r in results if r.session.id not in found]
        if missing:
            placeholders = ",".join("?" * len(missing))
            try:
                hits = self._search_chunk_hits(
                    query, len(missing), f" AND s.id IN ({placeholders})", missing)
            except sqlite3.Error as exc:
                logger.warning("Verbatim chunk search failed: %s", exc)
                hits = []
            for h in hits:
                found[h["session_id"]] = list(h["passages"])
        for r in results:
            if not r.passages and r.session.id in found:
                r.passages = list(found[r.session.id])

    def get_context_for(
        self,
        topic: str,
        max_results: int = 5,
        include_external: bool = False,
        semantic: bool = False,
        half_life_days: int = SEARCH_HALF_LIFE_DAYS,
        include_passages: bool = True,
    ) -> List[SearchResult]:
        # SH-103918: normalize the topic for project-name tolerance.
        # When the topic looks like a project identifier, also run a
        # project-filtered search so sessions under that project are
        # found even if the exact spelling only appears in the project
        # column (not in the FTS5-indexed text).
        normalized_topic = normalize_project_name(topic) if topic else topic
        fts_results = self.search_sessions(
            query=topic,
            limit=max_results,
            include_external=include_external,
            include_passages=include_passages,
        )
        if semantic and self.config.is_pro:
            lance = self._get_lance_index()
            if lance.is_available():
                session_ids = lance.search(
                    topic,
                    limit=max_results * 3,
                    half_life_days=half_life_days,
                )
                if session_ids:
                    sem_results = self._fetch_sessions_for_semantic(
                        session_ids, None, None, None, max_results, include_external
                    )
                    # Merge: semantic first, then FTS to fill remaining slots
                    sem_ids = {r.session.id for r in sem_results}
                    if include_passages and sem_results:
                        self._attach_passages(sem_results, topic, fts_results)
                    merged = list(sem_results)
                    for r in fts_results:
                        if r.session.id not in sem_ids and len(merged) < max_results:
                            merged.append(r)
                    return merged
        # If normalized topic differs from original AND is non-empty,
        # also do a project-filtered search and merge (dedup by session id).
        if normalized_topic and normalized_topic != (topic or "").strip().lower():
            proj_results = self.search_sessions(
                query=normalized_topic,
                project=normalized_topic,
                limit=max_results,
                include_external=include_external,
                include_passages=include_passages,
            )
            seen = {r.session.id for r in fts_results}
            merged = list(fts_results)
            for r in proj_results:
                if r.session.id not in seen and len(merged) < max_results:
                    merged.append(r)
                    seen.add(r.session.id)
            return merged[:max_results]
        return fts_results[:max_results]

    def list_all_skills(self) -> List[dict]:
        """Return all distinct skill names with session counts, sorted by use count desc."""
        rows = self.conn.execute(
            """SELECT skill_name, COUNT(*) as session_count
               FROM session_skills
               GROUP BY skill_name
               ORDER BY session_count DESC, skill_name ASC"""
        ).fetchall()
        return [{"skill_name": r["skill_name"], "session_count": r["session_count"]} for r in rows]

    def get_skill_history(
        self, skill_name: str, days_back: int = 90
    ) -> List[Session]:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days_back)).isoformat().replace('+00:00', 'Z')
        rows = self.conn.execute(
            """SELECT s.* FROM sessions s
               JOIN session_skills sk ON s.id = sk.session_id
               WHERE sk.skill_name = ? AND s.start_date >= ?
               ORDER BY s.start_date DESC""",
            (skill_name, cutoff)
        ).fetchall()
        return [self._row_to_session(r) for r in rows]

    # -- Agent context injection (SH-12766) --

    @staticmethod
    def _validate_agent_context_agent_name(agent_name: str) -> None:
        if not isinstance(agent_name, str) or not _AGENT_NAME_RE.match(agent_name):
            raise ValueError("invalid_agent_name")

    @staticmethod
    def _validate_agent_context_project(project: str) -> None:
        if not isinstance(project, str) or not _AGENT_CONTEXT_PROJECT_RE.match(project):
            raise ValueError("invalid_project")

    @staticmethod
    def _normalize_agent_context_topics(topics: List[str]) -> List[str]:
        """Strip/lower/dedupe topics per PART:data-model. Raises ValueError with
        one of the tool's documented error codes (invalid_topics,
        too_many_topics, duplicate_topics) -- server.py maps these directly
        to the MCP error response.
        """
        if not isinstance(topics, list) or not all(isinstance(t, str) for t in topics):
            raise ValueError("invalid_topics")
        if not topics:
            raise ValueError("invalid_topics")
        if len(topics) > MAX_TOPICS_PER_CONFIG:
            raise ValueError("too_many_topics")
        normalized = []
        seen = set()
        for raw in topics:
            cleaned = "".join(ch for ch in raw if ch == "\t" or ord(ch) >= 0x20)
            # before lower(): some key shapes are upper case only
            cleaned = redact_text(cleaned).strip().lower()
            if not cleaned or len(cleaned) > _AGENT_CONTEXT_TOPIC_MAX_LEN:
                raise ValueError("invalid_topics")
            if cleaned in seen:
                raise ValueError("duplicate_topics")
            seen.add(cleaned)
            normalized.append(cleaned)
        return normalized

    def skill_history_payload(self, skill_name: str, days_back: int = 90) -> List[dict]:
        """The get_skill_history tool body, shared by MCP and Hermes."""
        return [
            {"id": s.id, "title": s.title, "date": s.start_date,
             "surface": s.surface, "project": s.project}
            for s in self.get_skill_history(skill_name, days_back)
        ]

    def retrieval_health_payload(self, **options: Any) -> dict:
        """The get_retrieval_health tool body, shared by MCP and Hermes."""
        from .retrieval_health import run_retrieval_health
        return run_retrieval_health(self.config, **options)

    def configure_agent_context(
        self,
        agent_name: str,
        project: str,
        topics: List[str],
        max_results_per_topic: int = 3,
        enabled: bool = True,
        retire: bool = False,
    ) -> dict:
        """Store or update a named topic configuration for an agent. Atomic upsert.

        `retire=True` sets status='retired' (soft-disable path, PART:data-model);
        any other write sets status='active' and clears retired_at, which is how
        a previously retired config gets reactivated.

        Returns {"topic_count": int, "reactivated_retired_config": bool}.
        Raises ValueError(<error code>) on validation failure -- server.py
        catches this and maps it to the MCP tool's {"status": "error", ...}
        response; this method never returns an error dict itself.
        """
        self._validate_agent_context_agent_name(agent_name)
        project = project_key(project) if isinstance(project, str) else project
        self._validate_agent_context_project(project)
        if not isinstance(max_results_per_topic, int) or isinstance(max_results_per_topic, bool) \
                or not (1 <= max_results_per_topic <= 10):
            raise ValueError("invalid_max_results")
        normalized_topics = self._normalize_agent_context_topics(topics)
        status = "retired" if retire else "active"
        retired_at_expr = "strftime('%Y-%m-%dT%H:%M:%SZ', 'now')" if retire else "NULL"

        with self._write_context() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT status FROM agent_context_configs WHERE agent_name = ? AND project = ?",
                    (agent_name, project),
                ).fetchone()
                reactivated = bool(row and row["status"] == "retired" and not retire)

                conn.execute(
                    f"""
                    INSERT INTO agent_context_configs
                        (agent_name, project, topics_json, max_results_per_topic,
                         enabled, status, retired_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, {retired_at_expr},
                            strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
                    ON CONFLICT(agent_name, project) DO UPDATE SET
                        topics_json = excluded.topics_json,
                        max_results_per_topic = excluded.max_results_per_topic,
                        enabled = excluded.enabled,
                        status = excluded.status,
                        retired_at = excluded.retired_at,
                        updated_at = excluded.updated_at
                    """,
                    (agent_name, project, json.dumps(normalized_topics),
                     max_results_per_topic, 1 if enabled else 0, status),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

        logger.info(
            "agent_context configured: agent_name=%s project=%s topic_count=%d enabled=%s",
            agent_name, project, len(normalized_topics), enabled,
        )
        return {
            "topic_count": len(normalized_topics),
            "reactivated_retired_config": reactivated,
        }

    def configure_agent_context_payload(
        self, agent_name: str, project: str, topics: List[str], **options: Any
    ) -> dict:
        """The configure_agent_context tool body, shared by MCP and Hermes."""
        if os.environ.get("LORECONVO_DISABLE_CONTEXT_WRITE"):
            return {
                "status": "error", "code": "feature_disabled",
                "message": "Context configuration is disabled by LORECONVO_DISABLE_CONTEXT_WRITE.",
            }
        try:
            result = self.configure_agent_context(agent_name, project, topics, **options)
        except ValueError as exc:
            code = str(exc)
            return {
                "status": "error", "code": code,
                "message": _AGENT_CONTEXT_ERROR_MESSAGES.get(code, "Invalid input."),
            }
        except Exception:
            logger.warning("configure_agent_context: DB error", exc_info=True)
            return {"status": "error", "code": "db_error", "message": "Database error occurred."}
        return {"status": "ok", "agent_name": agent_name, "project": project, **result}

    def get_agent_context_config(self, agent_name: str, project: str) -> Optional[dict]:
        """Read the stored config row (any status) for (agent_name, project), or None."""
        project = project_key(project)
        row = self.conn.execute(
            "SELECT * FROM agent_context_configs WHERE agent_name = ? AND project = ?",
            (agent_name, project),
        ).fetchone()
        if row is None:
            return None
        config = dict(row)
        config["topics"] = json.loads(config.pop("topics_json") or "[]")
        config["enabled"] = bool(config["enabled"])
        return config

    def touch_agent_context_last_used(self, agent_name: str, project: str) -> None:
        """Update last_used_at on a successful inject_agent_context call."""
        project = project_key(project)
        with self._write_context() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    "UPDATE agent_context_configs SET last_used_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') "
                    "WHERE agent_name = ? AND project = ?",
                    (agent_name, project),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def rollback_agent_context_tables(self, backup_dir: Optional[Path] = None) -> str:
        """Export agent_context_configs to a JSON backup, then DROP the table.

        Admin/recovery operation -- not exposed via MCP. Mirrors the proposal's
        rollback procedure (PART:migration): retries BEGIN EXCLUSIVE up to 3
        times with backoff [H-M2], checks table existence before SELECT
        [H-M3], chmod 600 on the backup file / 700 on the backup dir [H-M4].
        No PRAGMA user_version bookkeeping -- this feature's migration doesn't
        use it (see _migrate_add_agent_context_configs docstring); the table
        is simply recreated idempotently on the next startup.
        """
        import time

        ts = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H%M%SZ')

        if backup_dir is None:
            backup_dir = Path(self.config.db_path).parent
        backup_dir = Path(backup_dir)
        backup_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(str(backup_dir), 0o700)

        backup_path = backup_dir / f"agent_context_backup_{ts}.json"
        tmp_path = backup_path.with_suffix(".tmp")

        with self._write_context() as conn:
            for attempt in range(3):
                try:
                    conn.execute("BEGIN EXCLUSIVE")
                    break
                except sqlite3.OperationalError as exc:
                    if "database is locked" not in str(exc).lower() or attempt == 2:
                        raise RuntimeError(
                            "Could not acquire exclusive lock for rollback after 3 attempts. "
                            "Ensure all LoreConvo processes are stopped and retry."
                        ) from exc
                    time.sleep(0.5 * (attempt + 1))

            try:
                extant = {
                    r[0] for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' "
                        "AND name='agent_context_configs'"
                    )
                }
                configs = (
                    conn.execute("SELECT * FROM agent_context_configs").fetchall()
                    if "agent_context_configs" in extant else []
                )
                backup = {
                    "schema_version": 1,
                    "exported_at": ts,
                    "configs": [dict(r) for r in configs],
                }
                tmp_path.write_text(json.dumps(backup, indent=2))
                parsed = json.loads(tmp_path.read_text())
                assert len(parsed["configs"]) == len(configs), \
                    "Backup verify: config count mismatch"
                os.replace(str(tmp_path), str(backup_path))
                os.chmod(str(backup_path), 0o600)

                if "agent_context_configs" in extant:
                    conn.execute("DROP TABLE IF EXISTS agent_context_configs")
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                if tmp_path.exists():
                    tmp_path.unlink(missing_ok=True)
                raise

        return str(backup_path)

    # -- Persona operations --

    def tag_session(
        self, session_id: str, persona_name: str,
        relevance_note: Optional[str] = None
    ):
        self.conn.execute(
            """INSERT OR REPLACE INTO persona_sessions
               (persona_name, session_id, relevance_note)
               VALUES (?, ?, ?)""",
            (persona_name, session_id, relevance_note and redact_text(relevance_note))
        )
        self.conn.commit()

    def get_persona_sessions(
        self, persona_name: str, limit: int = 20
    ) -> List[Session]:
        rows = self.conn.execute(
            """SELECT s.* FROM sessions s
               JOIN persona_sessions ps ON s.id = ps.session_id
               WHERE ps.persona_name LIKE ?
               ORDER BY s.start_date DESC LIMIT ?""",
            (persona_name + "%", limit)
        ).fetchall()
        return [self._row_to_session(r) for r in rows]

    # -- Session linking --

    def link_sessions(
        self, from_id: str, to_id: str, link_type: str = "continues"
    ):
        self.conn.execute(
            """INSERT OR REPLACE INTO session_links
               (from_session_id, to_session_id, link_type)
               VALUES (?, ?, ?)""",
            (from_id, to_id, link_type)
        )
        self.conn.commit()

    def link_sessions_payload(
        self, from_id: str, to_id: str, link_type: str = "continues"
    ) -> dict:
        """The link_sessions tool body, shared by MCP and Hermes."""
        self.link_sessions(from_id, to_id, link_type)
        return {"status": "linked", "from": from_id, "to": to_id, "type": link_type}

    def get_session_chain(
        self, session_id: str, include_auto: bool = False
    ) -> List[Session]:
        """Return the user-curated chain containing session_id.

        A chain is the explicit narrative thread: sessions reachable through
        link_sessions() links ('continues' / 'related' / 'supersedes').
        Machine auto-links ('auto:cooccurrence', 'auto:embedding') are
        similarity signals, not curation -- traversing them turned one
        explicit link into a 12-session similarity blob (SH-101421).

        include_auto=True opts into the similarity walk for callers that
        genuinely want the connected component of the full link graph.
        """
        link_predicate = "link_type NOT LIKE 'auto:%'"
        if include_auto:
            link_predicate = "1=1"
        chain_ids = set()
        to_visit = [session_id]
        while to_visit:
            current = to_visit.pop(0)
            if current in chain_ids:
                continue
            chain_ids.add(current)
            links = self.conn.execute(
                f"""SELECT to_session_id FROM session_links
                    WHERE from_session_id = ? AND {link_predicate}
                    UNION
                    SELECT from_session_id FROM session_links
                    WHERE to_session_id = ? AND {link_predicate}""",
                (current, current)
            ).fetchall()
            for link in links:
                to_visit.append(link[0])

        sessions = []
        for sid in chain_ids:
            s = self.get_session(sid)
            if s:
                sessions.append(s)
        sessions.sort(key=lambda s: s.start_date)
        return sessions

    # -- Project operations --

    def create_project(
        self, name: str, description: str = "",
        expected_skills: Optional[List[str]] = None,
        default_persona: Optional[str] = None,
        instructions: Optional[str] = None,
        session_id: Optional[str] = None
    ):
        name = project_key(name)
        description = description and redact_text(description)
        instructions = instructions and redact_text(instructions)
        old_row = self.conn.execute(
            "SELECT instructions FROM projects WHERE name = ?", (name,)
        ).fetchone()
        old_instructions = old_row[0] if old_row else None

        self.conn.execute(
            """INSERT OR REPLACE INTO projects
               (name, description, expected_skills, default_persona, instructions)
               VALUES (?, ?, ?, ?, ?)""",
            (name, description, json.dumps(expected_skills or []), default_persona, instructions)
        )

        if instructions != old_instructions:
            self._audit_log_instruction_change(name, old_instructions, instructions, session_id)

        self.conn.commit()

    def create_project_payload(self, name: str, *args: Any, **kwargs: Any) -> dict:
        """The create_project tool body, shared by MCP and Hermes."""
        self.create_project(name, *args, **kwargs)
        return {"status": "created", "project": project_key(name)}

    def _audit_log_instruction_change(
        self, project_name: str, old_value: Optional[str],
        new_value: Optional[str], session_id: Optional[str] = None
    ):
        """Log a change to project instructions for audit trail."""
        # an older version may have stored the old value with a key in it
        old_value = old_value and redact_text(old_value)
        self.conn.execute(
            """INSERT INTO project_instruction_audit
               (project_name, session_id, old_value, new_value)
               VALUES (?, ?, ?, ?)""",
            (project_name, session_id, old_value, new_value)
        )

    def get_project(self, project_name: str) -> Optional[dict]:
        project_name = project_key(project_name)
        row = self.conn.execute(
            "SELECT * FROM projects WHERE name = ?", (project_name,)
        ).fetchone()
        if not row:
            return None

        sessions = self.get_recent_sessions(
            limit=20, days_back=365, project=project_name
        )

        skill_counts = {}
        for s in sessions:
            skill_rows = self.conn.execute(
                "SELECT skill_name, invocation_count FROM session_skills WHERE session_id = ?",
                (s.id,)
            ).fetchall()
            for sr in skill_rows:
                skill_counts[sr["skill_name"]] = skill_counts.get(sr["skill_name"], 0) + sr["invocation_count"]

        return {
            "name": row["name"],
            "description": row["description"],
            "expected_skills": json.loads(row["expected_skills"] or "[]"),
            "default_persona": row["default_persona"],
            "instructions": row["instructions"],
            "session_count": len(sessions),
            "recent_sessions": [
                {"id": s.id, "title": s.title, "date": s.start_date}
                for s in sessions[:10]
            ],
            "skill_usage": dict(sorted(skill_counts.items(), key=lambda x: -x[1]))
        }

    def list_projects(self) -> List[dict]:
        rows = self.conn.execute("""
            SELECT p.name, p.description,
                   COUNT(s.id) AS session_count
            FROM projects p
            LEFT JOIN sessions s ON s.project = p.name
            GROUP BY p.name, p.description
            ORDER BY p.name
        """).fetchall()
        return [
            {
                "name": row["name"],
                "description": row["description"],
                "session_count": row["session_count"]
            }
            for row in rows
        ]

    # -- Suggestions --

    def get_suggestions(
        self, project: Optional[str] = None,
        persona: Optional[str] = None,
        days_back: int = 14, limit: int = 5
    ) -> dict:
        """Generate proactive context suggestions.

        Finds sessions worth revisiting based on:
        - Unresolved open questions
        - Recent decisions that may need follow-up
        - Skill gaps (expected by project but not used recently)

        When a project is specified and returns empty results, automatically expands
        the search window to older sessions (progressively: 30, 90, 365 days, all-time).
        """
        normalized_project = project_key(project) if project else None
        result = self._get_suggestions_with_window(project, persona, days_back, limit)

        if result["suggestions"] or not normalized_project:
            return result

        project_has_sessions = self.conn.execute(
            "SELECT COUNT(*) as c FROM sessions WHERE project = ?",
            (normalized_project,)
        ).fetchone()["c"] > 0

        if not project_has_sessions:
            return result

        for expanded_days in [30, 90, 365, 36500]:
            expanded_result = self._get_suggestions_with_window(project, persona, expanded_days, limit)
            if expanded_result["suggestions"]:
                # Preserve initial skill_gaps when merging with expanded suggestions
                expanded_result["skill_gaps"] = result["skill_gaps"]
                expanded_result["metadata"]["window_expanded"] = True
                expanded_result["metadata"]["expanded_to_days"] = expanded_days
                expanded_result["metadata"]["expansion_note"] = "No results in initial %d-day window; expanded to %d days" % (days_back, expanded_days)
                expanded_result["metadata"]["initial_days_back"] = days_back
                return expanded_result

        expanded_result = self._get_suggestions_with_window(project, persona, 36500, limit)
        # Preserve initial skill_gaps in final all-time window result
        expanded_result["skill_gaps"] = result["skill_gaps"]
        expanded_result["metadata"]["window_expanded"] = True
        expanded_result["metadata"]["expanded_to_days"] = 36500
        expanded_result["metadata"]["expansion_note"] = "No suggestions found even after expanding to all-time window"
        expanded_result["metadata"]["initial_days_back"] = days_back
        return expanded_result

    def _get_suggestions_with_window(
        self, project: Optional[str] = None,
        persona: Optional[str] = None,
        days_back: int = 14, limit: int = 5
    ) -> dict:
        """Get suggestions with a specific window. Internal helper method."""
        normalized_project = project_key(project) if project else None
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days_back)).isoformat().replace('+00:00', 'Z')
        suggestions = []

        # 1. Sessions with open questions (highest priority)
        oq_sql = """
            SELECT * FROM sessions
            WHERE start_date >= ?
              AND open_questions IS NOT NULL
              AND open_questions != '[]'
        """
        oq_params: list = [cutoff]
        if normalized_project is not None:
            oq_sql += " AND project = ?"
            oq_params.append(normalized_project)
        if persona:
            oq_sql += " AND id IN (SELECT session_id FROM persona_sessions WHERE persona_name LIKE ?)"
            oq_params.append(persona + "%")
        oq_sql += " ORDER BY start_date DESC"

        rows = self.conn.execute(oq_sql, oq_params).fetchall()
        for row in rows:
            session = self._row_to_session(row)
            if session.open_questions:
                suggestions.append({
                    "session_id": session.id,
                    "title": session.title,
                    "date": session.start_date,
                    "reason": "Has %d unresolved open question(s)" % len(session.open_questions),
                    "type": "open_questions",
                    "priority": 1,
                    "open_questions": session.open_questions,
                    "summary_preview": session.summary[:300] + "..." if len(session.summary) > 300 else session.summary,
                })

        # 2. Sessions with decisions worth reviewing
        dec_sql = """
            SELECT * FROM sessions
            WHERE start_date >= ?
              AND decisions IS NOT NULL
              AND decisions != '[]'
        """
        dec_params: list = [cutoff]
        if normalized_project is not None:
            dec_sql += " AND project = ?"
            dec_params.append(normalized_project)
        if persona:
            dec_sql += " AND id IN (SELECT session_id FROM persona_sessions WHERE persona_name LIKE ?)"
            dec_params.append(persona + "%")
        dec_sql += " ORDER BY start_date DESC"

        seen_ids = {s["session_id"] for s in suggestions}
        rows = self.conn.execute(dec_sql, dec_params).fetchall()
        for row in rows:
            session = self._row_to_session(row)
            self.apply_decision_status([session], include_resolved=False)
            if session.id not in seen_ids and len(session.decisions) >= 2:
                suggestions.append({
                    "session_id": session.id,
                    "title": session.title,
                    "date": session.start_date,
                    "reason": "Contains %d key decisions worth reviewing" % len(session.decisions),
                    "type": "decisions",
                    "priority": 2,
                    "decisions": session.decisions,
                    "summary_preview": session.summary[:300] + "..." if len(session.summary) > 300 else session.summary,
                })
                seen_ids.add(session.id)

        # 3. Skill gaps (project expected_skills not used recently)
        skill_gaps = []
        if normalized_project is not None:
            proj_row = self.conn.execute(
                "SELECT expected_skills FROM projects WHERE name = ?",
                (normalized_project,)
            ).fetchone()
            if proj_row:
                expected = json.loads(proj_row["expected_skills"] or "[]")
                if expected:
                    recent_skills = self.conn.execute(
                        """SELECT DISTINCT sk.skill_name
                           FROM session_skills sk
                           JOIN sessions s ON sk.session_id = s.id
                           WHERE s.start_date >= ? AND s.project = ?""",
                        (cutoff, normalized_project)
                    ).fetchall()
                    used = {r["skill_name"] for r in recent_skills}
                    for skill in expected:
                        if skill not in used:
                            last = self.conn.execute(
                                """SELECT s.start_date FROM sessions s
                                   JOIN session_skills sk ON s.id = sk.session_id
                                   WHERE sk.skill_name = ?
                                   ORDER BY s.start_date DESC LIMIT 1""",
                                (skill,)
                            ).fetchone()
                            skill_gaps.append({
                                "skill": skill,
                                "last_used": last["start_date"] if last else None,
                                "reason": "Expected in project '%s' but not used in last %d days" % (project, days_back),
                            })

        # Sort by priority, then recency
        suggestions.sort(key=lambda s: (s["priority"], s["date"]))
        # Remove priority field from output, take top N
        for s in suggestions:
            del s["priority"]
        suggestions = suggestions[:limit]

        total_scanned = self.conn.execute(
            "SELECT COUNT(*) as c FROM sessions WHERE start_date >= ?",
            (cutoff,)
        ).fetchone()["c"]

        return {
            "suggestions": suggestions,
            "skill_gaps": skill_gaps,
            "metadata": {
                "total_sessions_scanned": total_scanned,
                "days_back": days_back,
                "suggestions_returned": len(suggestions),
                "project_filter": project,
                "persona_filter": persona,
                "window_expanded": False,
            }
        }

    # -- Helpers --

    @staticmethod
    def _parse_json_field(value, default="[]"):
        """Parse a JSON field that may contain a raw string instead of a JSON array.

        Handles three storage formats found in the database:
        1. JSON array (current format):  '["tag1", "tag2"]'
        2. Comma-separated string (legacy tags): 'tag1,tag2,tag3'
        3. Plain text blob (Gina architecture proposals in decisions field)

        Always returns a list so callers never need to handle multiple types.
        """
        raw = value or default
        try:
            result = json.loads(raw)
            if not isinstance(result, list):
                return [str(result)]
            return result
        except (json.JSONDecodeError, ValueError):
            if not raw or raw == default:
                return []
            # Legacy comma-separated tags (e.g. 'security,supply-chain,audit')
            # Detect by checking whether the string looks like a CSV tag list:
            # short tokens, no spaces, commas present.
            stripped = raw.strip().rstrip(',')
            tokens = [t.strip() for t in stripped.split(',') if t.strip()]
            all_short = all(len(t) <= 60 and ' ' not in t for t in tokens)
            if len(tokens) > 1 and all_short:
                return tokens
            # Plain text blob (architecture proposals, free-form text) -- keep as one item
            return [raw]

    def _row_to_session(self, row) -> Session:
        row_keys = row.keys()
        return Session(
            id=row["id"],
            title=row["title"],
            surface=row["surface"],
            project=row["project"],
            start_date=row["start_date"],
            end_date=row["end_date"],
            summary=row["summary"] or "",
            decisions=self._parse_json_field(row["decisions"]),
            artifacts=self._parse_json_field(row["artifacts"]),
            open_questions=self._parse_json_field(row["open_questions"]),
            tags=self._parse_json_field(row["tags"]),
            created_at=row["created_at"] or "",
            source=row["source"] if "source" in row_keys else "session",
            shared_by=row["shared_by"] if "shared_by" in row_keys else None,
            origin_machine=row["origin_machine"] if "origin_machine" in row_keys else None,
            content_hash=row["content_hash"] if "content_hash" in row_keys else None,
            external_tool_session=bool(row["external_tool_session"]) if "external_tool_session" in row_keys else False,
            reasoning_notes=row["reasoning_notes"] if "reasoning_notes" in row_keys else None,
            previous_summary=row["previous_summary"] if "previous_summary" in row_keys else None,
            keep_forever=bool(row["keep_forever"]) if "keep_forever" in row_keys else False,
            expires_at=row["expires_at"] if "expires_at" in row_keys else None,
            staleness_hint=row["staleness_hint"] if "staleness_hint" in row_keys else None,
        )

    def get_sessions_for_shared_export(
        self,
        project: Optional[str] = None,
        session_id_filter: Optional[List[str]] = None,
        export_all: bool = False,
    ) -> List[Session]:
        """Return sessions formatted for team-memory shared export.

        SEC-00071: source='periodic' sessions are excluded.
        SH-10121: external_tool_session sessions excluded -- re-exporting imported
        sessions creates circular contamination once Phase 3 import lands.
        """
        query = "SELECT * FROM sessions WHERE (source IS NULL OR source NOT IN ('periodic', 'file_memory'))"
        # include_expired=True: this export has never filtered by expires_at,
        # only the external_tool_session piece of the shared clause applies here.
        query += session_visibility_clause(include_expired=True)
        params: list = []

        if not export_all:
            if session_id_filter:
                placeholders = ",".join("?" * len(session_id_filter))
                query += f" AND id IN ({placeholders})"
                params.extend(session_id_filter)
            elif project:
                query += " AND project = ?"
                params.append(project_key(project))

        query += " ORDER BY start_date DESC LIMIT 1000"
        rows = self.conn.execute(query, params).fetchall()
        return [self._row_to_session(r) for r in rows]

    def merge_session(self, session_dict: dict, shared_by: str) -> str:
        """Import one session from a shared export dict. Returns 'imported' or 'skipped'.

        SEC-00067: skip-on-exist only, no replace option.
        SEC-00068: field length caps applied before any DB insert.
        SEC-00069: content_hash always recomputed locally; imported value is ignored.
        """
        session_id = str(session_dict.get("id", "")).strip()
        if not session_id:
            return "skipped"

        # UUID-exists check (exact duplicate)
        if self.conn.execute(
            "SELECT id FROM sessions WHERE id = ?", (session_id,)
        ).fetchone():
            return "skipped"

        # Redact secret-shaped text before caps are applied [r4/sec-H6,
        # r4/ops-L1: redact before cap, never after].
        title_redacted, _ = redact_secrets(str(session_dict.get("title", "") or ""))
        summary_redacted, _ = redact_secrets(str(session_dict.get("summary", "") or ""))

        # Apply field caps (SEC-00068)
        title = title_redacted[:_IMPORT_FIELD_CAPS["title"]]
        summary = summary_redacted[:_IMPORT_FIELD_CAPS["summary"]]
        created_at = str(session_dict.get("created_at", "") or "")

        # Recompute content_hash locally; never trust the imported value (SEC-00069)
        local_hash = self.compute_content_hash(title, summary, created_at)

        # Content-hash dedup (same content, different UUID path)
        if self.conn.execute(
            "SELECT id FROM sessions WHERE content_hash = ?", (local_hash,)
        ).fetchone():
            return "skipped"

        tags = [str(t)[:_IMPORT_FIELD_CAPS["list_item"]]
                for t in (session_dict.get("tags") or [])]
        decisions = [redact_secrets(str(d))[0][:_IMPORT_FIELD_CAPS["list_item"]]
                     for d in (session_dict.get("decisions") or [])]
        open_questions = [redact_secrets(str(q))[0][:_IMPORT_FIELD_CAPS["list_item"]]
                          for q in (session_dict.get("open_questions") or [])]
        # SEC-00070: strip artifacts to basename only
        import os as _os
        artifacts = [redact_secrets(_os.path.basename(str(a)))[0]
                     for a in (session_dict.get("artifacts") or [])]

        surface = str(session_dict.get("surface", "") or "")
        project = project_key(str(session_dict.get("project") or "")) or None
        origin_machine = str(session_dict.get("origin_machine", "") or "")

        self.conn.execute(
            """INSERT OR IGNORE INTO sessions
               (id, title, surface, project, start_date, end_date, summary,
                decisions, artifacts, open_questions, tags, created_at, source,
                shared_by, origin_machine, content_hash)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                session_id, title, surface, project,
                created_at, None, summary,
                json.dumps(decisions), json.dumps(artifacts),
                json.dumps(open_questions), json.dumps(tags),
                created_at, "imported",
                shared_by, origin_machine, local_hash,
            )
        )
        self.conn.commit()
        return "imported"

    def session_exists(self, session_id: str) -> bool:
        row = self.conn.execute(
            "SELECT id FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
        return row is not None

    def session_count(self) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) as c FROM sessions WHERE source IS NULL OR source != 'file_memory'"
        ).fetchone()
        return row["c"]

    def inspect_sessions(
        self,
        search: Optional[str] = None,
        tag: Optional[str] = None,
        surface: Optional[str] = None,
        since: Optional[str] = None,
        limit: int = 20,
    ) -> List[Session]:
        """Return sessions matching inspect filters."""
        if search:
            results = self.search_sessions(search, limit=limit)
            sessions = [r.session for r in results]
            sessions = [s for s in sessions if s.source not in ('periodic', 'file_memory')]
            if surface:
                sessions = [s for s in sessions if s.surface == surface]
            if tag:
                sessions = [s for s in sessions if any(tag in t for t in s.tags)]
            if since:
                sessions = [s for s in sessions if s.start_date >= since]
            return sessions[:limit]

        query = "SELECT * FROM sessions WHERE (source IS NULL OR source NOT IN ('periodic', 'file_memory'))"
        params: list = []

        if since:
            query += " AND start_date >= ?"
            params.append(since)
        if surface:
            query += " AND surface = ?"
            params.append(surface)
        if tag:
            query += " AND tags LIKE ?"
            params.append(f'%{tag}%')

        query += " ORDER BY start_date DESC LIMIT ?"
        params.append(limit)

        rows = self.conn.execute(query, params).fetchall()
        return [self._row_to_session(r) for r in rows]

    def get_inspect_stats(self) -> dict:
        """Return aggregate stats for inspect --show-stats."""
        _src_filter = "(source IS NULL OR source NOT IN ('periodic', 'file_memory'))"
        total = self.conn.execute(
            f"SELECT COUNT(*) as c FROM sessions WHERE {_src_filter}"
        ).fetchone()["c"]
        by_surface = self.conn.execute(
            f"SELECT surface, COUNT(*) as c FROM sessions WHERE {_src_filter} "
            "GROUP BY surface ORDER BY c DESC"
        ).fetchall()
        by_project = self.conn.execute(
            f"SELECT project, COUNT(*) as c FROM sessions WHERE {_src_filter} "
            "AND project IS NOT NULL GROUP BY project ORDER BY c DESC LIMIT 10"
        ).fetchall()
        with_oq = self.conn.execute(
            f"SELECT COUNT(*) as c FROM sessions WHERE {_src_filter} "
            "AND open_questions IS NOT NULL AND open_questions != '[]'"
        ).fetchone()["c"]
        return {
            "total": total,
            "by_surface": {r["surface"]: r["c"] for r in by_surface},
            "by_project": {r["project"]: r["c"] for r in by_project},
            "with_open_questions": with_oq,
        }

    def delete_session(self, session_id: str) -> bool:
        """Delete a session by ID. Returns True if deleted, False if not found or pinned.

        Pinned sessions (keep_forever=1) cannot be deleted; unpin first.
        All deletes are routed through sessions_prunable to honour the
        keep_forever enforcement layer.
        """
        row = self.conn.execute(
            "SELECT keep_forever FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
        if not row:
            return False
        if row["keep_forever"]:
            return False  # caller should surface "unpin first" guidance
        self.conn.execute("DELETE FROM session_skills WHERE session_id = ?", (session_id,))
        self.conn.execute("DELETE FROM persona_sessions WHERE session_id = ?", (session_id,))
        self.conn.execute(
            "DELETE FROM session_links WHERE from_session_id = ? OR to_session_id = ?",
            (session_id, session_id)
        )
        self.conn.execute("DELETE FROM sessions_prunable WHERE id = ?", (session_id,))
        self.conn.commit()
        self._lance_delete_safe([session_id])
        return True

    def delete_session_payload(self, session_id: str, confirm: bool = False) -> dict:
        """Validated delete returning the MCP delete_session result dict.

        Shared by the MCP tool and the fallback script (one derivation).
        """
        if not confirm:
            return {
                "status": "error",
                "error": "Deletion requires confirmation. Set confirm=True to proceed."
            }

        existing = self.get_session(session_id)
        if not existing:
            return {
                "status": "error",
                "error": f"Session '{session_id}' not found."
            }

        if existing.keep_forever:
            return {
                "status": "error",
                "error": f"Session '{session_id}' is pinned and cannot be deleted. "
                         "Unpin it first with pin_session(keep_forever=False)."
            }

        if self.delete_session(session_id):
            return {"status": "deleted", "session_id": session_id}
        return {
            "status": "error",
            "error": "Failed to delete session (internal error)."
        }

    def update_session_payload(
        self,
        session_id: str,
        *,
        title: Optional[str] = None,
        summary: Optional[str] = None,
        surface: Optional[str] = None,
        project: Optional[str] = None,
        tags: Optional[List[str]] = None,
        decisions: Optional[List[str]] = None,
        artifacts: Optional[List[str]] = None,
        open_questions: Optional[List[str]] = None,
        reasoning_notes: Optional[str] = None,
    ) -> dict:
        """Validated in-place update returning the MCP update_session result dict.

        Shared by the MCP tool and the fallback script (one derivation).
        """
        if surface is not None and surface not in ALLOWED_SURFACES:
            return {
                "status": "error",
                "error": f"Invalid surface '{surface}'. Must be one of: {', '.join(ALLOWED_SURFACES)}"
            }

        if not self.get_session(session_id):
            return {
                "status": "error",
                "error": f"Session '{session_id}' not found."
            }

        update_kwargs: dict = {}
        if title is not None:
            update_kwargs["title"] = title
        if summary is not None:
            update_kwargs["summary"] = summary
        if surface is not None:
            update_kwargs["surface"] = surface
        if project is not None:
            update_kwargs["project"] = project
        if tags is not None:
            update_kwargs["tags"] = _normalize_tags(tags)
        if decisions is not None:
            update_kwargs["decisions"] = decisions
        if artifacts is not None:
            update_kwargs["artifacts"] = artifacts
        if open_questions is not None:
            update_kwargs["open_questions"] = open_questions
        if reasoning_notes is not None:
            update_kwargs["reasoning_notes"] = reasoning_notes

        if not update_kwargs:
            return {
                "status": "error",
                "error": "No fields provided to update. Pass at least one of: "
                         "title, summary, surface, project, tags, decisions, "
                         "artifacts, open_questions, reasoning_notes."
            }

        updated = self.update_session(session_id, **update_kwargs)
        if updated:
            return {
                "status": "updated",
                "session_id": session_id,
                "title": updated.title,
            }
        return {
            "status": "error",
            "error": "Failed to update session (internal error)."
        }

    def update_session(
        self,
        session_id: str,
        title: Optional[str] = None,
        summary: Optional[str] = None,
        surface: Optional[str] = None,
        project: Optional[str] = None,
        tags: Optional[List[str]] = None,
        decisions: Optional[List[str]] = None,
        artifacts: Optional[List[str]] = None,
        open_questions: Optional[List[str]] = None,
        reasoning_notes: Optional[str] = None,
    ) -> Optional[Session]:
        """Update metadata fields on an existing session in place.

        Only fields that are not None are updated; fields omitted by the
        caller retain their current values.  No new record is created -- if
        the session_id does not exist, returns None.

        Secret redaction is applied to every text field before the UPDATE.
        The FTS index is refreshed by the ``sessions_au`` trigger.  The Lance
        index entry is deleted and re-written so semantic search sees the
        new content.
        """
        existing = self.get_session(session_id)
        if not existing:
            return None

        # Capture old values for digest invalidation
        old_project = existing.project
        old_surface = existing.surface
        old_summary = existing.summary

        # Build SET clause + params only for fields the caller provided.
        set_parts: list[str] = []
        params: list = []

        if title is not None:
            title, _ = redact_secrets(title)
            set_parts.append("title = ?")
            params.append(title)
            existing.title = title

        if summary is not None:
            summary, _ = redact_secrets(summary)
            # Check if summary is actually changing
            if summary != existing.summary:
                set_parts.append("previous_summary = ?")
                params.append(existing.summary)
            set_parts.append("summary = ?")
            params.append(summary)
            existing.summary = summary

        if surface is not None:
            set_parts.append("surface = ?")
            params.append(surface)
            existing.surface = surface

        if project is not None:
            project = project_key(project) or None
            set_parts.append("project = ?")
            params.append(project)
            existing.project = project

        if tags is not None:
            tag_list = tags
            set_parts.append("tags = ?")
            params.append(json.dumps(tag_list))
            existing.tags = tag_list

        if decisions is not None:
            dec_list = [redact_secrets(d)[0] for d in decisions]
            set_parts.append("decisions = ?")
            params.append(json.dumps(dec_list))
            existing.decisions = dec_list

        if artifacts is not None:
            art_list = [redact_secrets(a)[0] for a in artifacts]
            set_parts.append("artifacts = ?")
            params.append(json.dumps(art_list))
            existing.artifacts = art_list

        if open_questions is not None:
            oq_list = [redact_secrets(q)[0] for q in open_questions]
            set_parts.append("open_questions = ?")
            params.append(json.dumps(oq_list))
            existing.open_questions = oq_list

        if reasoning_notes is not None:
            reasoning_notes, _ = redact_secrets(reasoning_notes)
            set_parts.append("reasoning_notes = ?")
            params.append(reasoning_notes if reasoning_notes else None)
            existing.reasoning_notes = reasoning_notes if reasoning_notes else None

        if not set_parts:
            # Nothing to update -- return the session unchanged.
            return existing

        # Recompute content_hash if title or summary changed.
        if title is not None or summary is not None:
            new_hash = self.compute_content_hash(
                existing.title, existing.summary, existing.created_at
            )
            set_parts.append("content_hash = ?")
            params.append(new_hash)

        params.append(session_id)
        sql = f"UPDATE sessions SET {', '.join(set_parts)} WHERE id = ?"
        # Same write-lock + BEGIN IMMEDIATE contract as every other mutation
        # (SH-106804), so a concurrent writer cannot interleave.
        with self._write_context() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(sql, params)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

        # SH-106986: a replaced question list is mirrored after the commit.
        if open_questions:
            self._mirror_open_questions_safe(session_id)

        # Invalidate memory digests if summary, project, or surface changed.
        # Source-affecting writes invalidate both old and new (project, surface) scopes.
        summary_changed = summary is not None and summary != old_summary
        scope_changed = project is not None or surface is not None

        if summary_changed or scope_changed:
            self._invalidate_memory_digests_for_session_scope(old_project, old_surface)
            if scope_changed:
                self._invalidate_memory_digests_for_session_scope(existing.project, existing.surface)

        # Refresh Lance index: delete stale entry, write fresh one.
        self._lance_delete_safe([session_id])
        self._lance_write_safe(existing)

        # Re-read to return the authoritative row.
        return self.get_session(session_id)

    def _lance_delete_safe(self, session_ids: List[str]) -> None:
        """Best-effort cleanup of an existing derived index, on every tier."""
        if not session_ids or _is_in_memory_db(self.config.db_path):
            return
        lance_dir = Path(self.config.db_path).parent / 'sessions.lance'
        if not lance_dir.is_dir():
            return
        try:
            with self._lance_publication_context():
                if not lance_dir.is_dir():
                    return
                from .hybrid_search import LanceIndex
                index = LanceIndex(lance_dir)
                if not index.delete_sessions(session_ids):
                    raise RuntimeError('Derived index cleanup failed')
                self._lance_index = index
        except Exception as exc:
            logger.warning("Lance cleanup failed for %d session(s): %s", len(session_ids), exc)

    def get_usage_stats(self) -> dict:
        """Return aggregate usage statistics for the get_stats MCP tool.

        Excludes periodic snapshots and file_memory entries (internal sources).
        """
        _s = _INTERNAL_SOURCES

        total = self.conn.execute(
            "SELECT COUNT(*) as c FROM sessions "
            "WHERE (source IS NULL OR source NOT IN (?, ?))",
            _s,
        ).fetchone()["c"]

        by_surface = self.conn.execute(
            "SELECT surface, COUNT(*) as c FROM sessions "
            "WHERE (source IS NULL OR source NOT IN (?, ?)) "
            "GROUP BY surface ORDER BY c DESC",
            _s,
        ).fetchall()

        by_project = self.conn.execute(
            "SELECT COALESCE(project, '(none)') as project, COUNT(*) as c "
            "FROM sessions WHERE (source IS NULL OR source NOT IN (?, ?)) "
            "GROUP BY project ORDER BY c DESC LIMIT 10",
            _s,
        ).fetchall()

        recent_5 = self.conn.execute(
            "SELECT title, start_date, surface, project FROM sessions "
            "WHERE (source IS NULL OR source NOT IN (?, ?)) "
            "ORDER BY start_date DESC LIMIT 5",
            _s,
        ).fetchall()

        # Tag breakdown: parse JSON tags column in Python
        tag_rows = self.conn.execute(
            "SELECT tags FROM sessions "
            "WHERE tags IS NOT NULL AND tags != '[]' "
            "AND (source IS NULL OR source NOT IN (?, ?))",
            _s,
        ).fetchall()
        tag_counts: dict = {}
        for row in tag_rows:
            for tag in self._parse_json_field(row["tags"]):
                tag_counts[tag] = tag_counts.get(tag, 0) + 1
        top_tags = dict(sorted(tag_counts.items(), key=lambda x: -x[1])[:10])

        # Storage metrics
        db_size_bytes = 0
        if os.path.exists(self.config.db_path):
            db_size_bytes = os.path.getsize(self.config.db_path)

        char_count_row = self.conn.execute(
            "SELECT SUM(LENGTH(COALESCE(title,'')) + LENGTH(COALESCE(summary,'')) + "
            "LENGTH(COALESCE(decisions,'')) + LENGTH(COALESCE(open_questions,''))) as total_chars "
            "FROM sessions WHERE (source IS NULL OR source NOT IN (?, ?))",
            _s,
        ).fetchone()
        total_chars = char_count_row["total_chars"] or 0

        result = {
            "total_sessions": total,
            "by_surface": {r["surface"]: r["c"] for r in by_surface},
            "by_project": {r["project"]: r["c"] for r in by_project},
            "top_tags": top_tags,
            "recent_sessions": [
                {
                    "title": r["title"],
                    "date": r["start_date"][:10] if r["start_date"] else "",
                    "surface": r["surface"],
                    "project": r["project"],
                }
                for r in recent_5
            ],
            "storage": {
                "db_size_bytes": db_size_bytes,
                "db_size_mb": round(db_size_bytes / (1024 * 1024), 2),
                "estimated_tokens": total_chars // 4,
            },
        }

        # LanceDB index stats (Pro only)
        if self.config.is_pro:
            try:
                lance_index = self._get_lance_index()
                if lance_index.is_available():
                    # Include coverage check (SH-103940)
                    coverage = self.check_lance_coverage()
                    result["semantic_index"] = {
                        "available": True,
                        "sessions_indexed": lance_index.row_count(),
                        "eligible_sessions": coverage["eligible_sessions"],
                        "coverage_pct": coverage["coverage_pct"],
                    }
                    if coverage.get("warning"):
                        result["semantic_index"]["warning"] = coverage["warning"]
                else:
                    result["semantic_index"] = {
                        "available": False,
                        "message": "Index not yet built. Call rebuild_index() to create it.",
                    }
            except Exception:
                result["semantic_index"] = {"available": False, "message": "Could not read index."}

        return result

    def check_lance_coverage(self) -> dict:
        """Check Lance index coverage against eligible SQLite sessions (Pro only).

        Compares the Lance index row count to the number of SQLite sessions
        that pass the _should_index filter.  When coverage is critically low
        (< 50%), logs a warning so the gap is visible to operators and users
        rather than silently degrading semantic search recall.

        Returns a dict with:
          coverage_pct: float (0-100), 0 when no index exists
          lance_rows: int
          eligible_sessions: int
          warning: str or None
        """
        if not self.config.is_pro:
            return {
                "coverage_pct": 0,
                "lance_rows": 0,
                "eligible_sessions": 0,
                "warning": None,
            }

        # Count eligible sessions using the same filters as rebuild_lance_index
        rows = self.conn.execute(
            "SELECT id, title, summary, external_tool_session, source FROM sessions "
            "WHERE id IS NOT NULL AND title IS NOT NULL"
        ).fetchall()

        from .hybrid_search import _should_index
        eligible = 0
        for r in rows:
            ext = bool(r["external_tool_session"]) if r["external_tool_session"] else False
            src = r["source"]
            title = r["title"]
            summary = r["summary"]
            if title and summary is not None and _should_index(title, ext, src, summary):
                eligible += 1

        try:
            lance = self._get_lance_index()
            lance_rows = lance.row_count() if lance.is_available() else 0
        except Exception:
            lance_rows = 0

        if eligible > 0:
            coverage_pct = round(100.0 * lance_rows / eligible, 1)
        else:
            coverage_pct = 100.0 if lance_rows == 0 else 0.0

        warning = None
        if eligible > 0 and coverage_pct < 50.0:
            warning = (
                "Lance index coverage is critically low: "
                f"{lance_rows}/{eligible} sessions indexed ({coverage_pct}%). "
                "Semantic search recall will be severely degraded. "
                "Run rebuild_index() to backfill missing sessions."
            )
            import logging as _log
            _log.getLogger(__name__).warning("Lance coverage gap: %s", warning)

        return {
            "coverage_pct": coverage_pct,
            "lance_rows": lance_rows,
            "eligible_sessions": eligible,
            "warning": warning,
        }


    def upsert_memory_digest(self, project: str, surface: Optional[str], data: dict) -> None:
        """Insert or update a memory digest keyed by (project, surface)."""
        project = project_key(project) or ""
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        source_session_ids = data.get("source_session_ids")
        source_session_ids_json = (
            json.dumps(source_session_ids)
            if source_session_ids is not None
            else None
        )
        existing = self.conn.execute(
            "SELECT id FROM memory_digests WHERE project=? AND surface IS ?",
            (project, surface)
        ).fetchone()
        if existing:
            self.conn.execute(
                """UPDATE memory_digests SET
                   updated_at=?,
                   source_count=COALESCE(?,source_count),
                   oldest_session_date=COALESCE(?,oldest_session_date),
                   newest_session_date=COALESCE(?,newest_session_date),
                   decisions=COALESCE(?,decisions),
                   open_questions=COALESCE(?,open_questions),
                   known_stack=COALESCE(?,known_stack),
                   stale_facts=COALESCE(?,stale_facts),
                   digest_markdown=COALESCE(?,digest_markdown),
                   mode=COALESCE(?,mode),
                   tier=COALESCE(?,tier),
                   api_key_found=COALESCE(?,api_key_found),
                   source_session_ids=COALESCE(?,source_session_ids),
                   safety_invalidated=CASE WHEN ? IS NOT NULL THEN 0
                                           ELSE safety_invalidated END
                   WHERE project=? AND surface IS ?""",
                (
                    now,
                    data.get("source_count"),
                    data.get("oldest_session_date"),
                    data.get("newest_session_date"),
                    data.get("decisions"),
                    data.get("open_questions"),
                    data.get("known_stack"),
                    data.get("stale_facts"),
                    data.get("digest_markdown"),
                    data.get("mode"),
                    data.get("tier"),
                    data.get("api_key_found"),
                    source_session_ids_json,
                    source_session_ids_json,
                    project, surface,
                )
            )
        else:
            digest_id = __import__("uuid").uuid4().hex
            self.conn.execute(
                """INSERT INTO memory_digests
                   (id, project, surface, created_at, updated_at,
                    source_count, oldest_session_date, newest_session_date,
                    decisions, open_questions, known_stack, stale_facts,
                    digest_markdown, mode, tier, api_key_found,
                    source_session_ids, safety_invalidated)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)""",
                (
                    digest_id, project, surface, now, now,
                    data.get("source_count", 0),
                    data.get("oldest_session_date"),
                    data.get("newest_session_date"),
                    data.get("decisions"),
                    data.get("open_questions"),
                    data.get("known_stack"),
                    data.get("stale_facts"),
                    data.get("digest_markdown"),
                    data.get("mode", "heuristic"),
                    data.get("tier", "free"),
                    data.get("api_key_found", 1),
                    source_session_ids_json,
                )
            )
        self.conn.commit()

    def _digest_sources_are_eligible(self, digest: dict) -> bool:
        """Return whether every recorded source is still recall-eligible."""
        if digest.get("safety_invalidated"):
            return False
        try:
            source_ids = json.loads(digest.get("source_session_ids") or "null")
        except (TypeError, json.JSONDecodeError):
            return False
        if (
            not isinstance(source_ids, list)
            or not source_ids
            or any(not isinstance(item, str) or not item for item in source_ids)
            or len(set(source_ids)) != len(source_ids)
            or digest.get("source_count") != len(source_ids)
        ):
            return False

        placeholders = ",".join("?" for _ in source_ids)
        sql = (
            "SELECT id FROM sessions "
            f"WHERE id IN ({placeholders}) AND COALESCE(project, '')=? "
            "AND (source IS NULL OR source NOT IN ('periodic', 'file_memory'))"
        )
        sql += session_visibility_clause()
        params: list = [*source_ids, digest["project"]]
        if digest.get("surface") is not None:
            sql += " AND surface=?"
            params.append(digest["surface"])
        rows = self.conn.execute(sql, params).fetchall()
        return len(rows) == len(source_ids)

    def get_memory_digest(self, project: str, surface: Optional[str]) -> Optional[dict]:
        """Return the current digest for (project, surface) as a dict, or None."""
        project = project_key(project)
        row = self.conn.execute(
            "SELECT * FROM memory_digests WHERE project=? AND surface IS ?",
            (project or "", surface)
        ).fetchone()
        if not row:
            return None
        digest = dict(row)
        return digest if self._digest_sources_are_eligible(digest) else None

    def _invalidate_memory_digests_for_session_scope(
        self, project: Optional[str], surface: Optional[str]
    ) -> None:
        self.conn.execute(
            "UPDATE memory_digests SET safety_invalidated=1 "
            "WHERE project=? AND (surface IS NULL OR surface IS ?)",
            (project or "", surface),
        )

    def update_digest_disabled(self, project: str, surface: Optional[str], disabled: bool) -> None:
        """Set the disabled flag on a digest to suppress auto-load injection."""
        project = project_key(project)
        self.conn.execute(
            "UPDATE memory_digests SET disabled=? WHERE project=? AND surface IS ?",
            (1 if disabled else 0, project or "", surface)
        )
        self.conn.commit()

    def set_session_expiry(self, session_id: str, expires_at: Optional[str]) -> dict:
        """Set or clear the expires_at field on a session.

        Returns dict with 'ok', 'code', and optionally 'message'.
        Refuses to set expiry on a pinned (keep_forever=1) session.
        """
        row = self.conn.execute(
            "SELECT keep_forever, project, surface FROM sessions WHERE id=?",
            (session_id,),
        ).fetchone()
        if not row:
            return {"ok": False, "code": "session_not_found", "message": "Session not found."}
        if row["keep_forever"]:
            return {"ok": False, "code": "session_pinned",
                    "message": "Session is pinned. Unpin before setting expiry."}
        if expires_at is not None:
            try:
                expires_at = normalize_expiry_timestamp(expires_at)
            except (TypeError, ValueError):
                return {
                    "ok": False,
                    "code": "invalid_expiry",
                    "message": (
                        "expires_at must be an ISO 8601 timestamp with a "
                        "timezone offset"
                    ),
                }
        self.conn.execute(
            "UPDATE sessions SET expires_at=? WHERE id=?",
            (expires_at, session_id)
        )
        self._invalidate_memory_digests_for_session_scope(
            row["project"], row["surface"]
        )
        self.conn.commit()
        return {"ok": True}

    def set_session_staleness(self, session_id: str, hint: Optional[str]) -> None:
        """Set or clear the staleness_hint field on a session."""
        self.conn.execute(
            "UPDATE sessions SET staleness_hint=? WHERE id=?",
            (hint, session_id)
        )
        self.conn.commit()

    def get_sessions_for_consolidation(
        self,
        project: str,
        surface: Optional[str],
        max_sessions: int = 50,
        exclude_no_llm: bool = False,
    ) -> List[dict]:
        """Return up to max_sessions recent sessions for a (project, surface) pair.

        Excludes periodic/file_memory sources. When exclude_no_llm=True, also
        excludes sessions tagged 'no-llm'.
        """
        params: list = [project or ""]
        sql = (
            "SELECT id, title, summary, decisions, open_questions, tags, "
            "start_date, created_at, staleness_hint, expires_at, source "
            "FROM sessions "
            "WHERE COALESCE(project, '')=? "
            "AND (source IS NULL OR source NOT IN ('periodic', 'file_memory'))"
        )
        sql += session_visibility_clause()
        if surface is not None:
            sql += " AND surface=?"
            params.append(surface)
        sql += " ORDER BY start_date DESC LIMIT ?"
        params.append(max_sessions)

        rows = self.conn.execute(sql, params).fetchall()
        results = [dict(r) for r in rows]

        if exclude_no_llm:
            filtered = []
            for r in results:
                tags = self._parse_json_field(r.get("tags"))
                if "no-llm" not in tags:
                    filtered.append(r)
            results = filtered

        return results

    def count_consolidations_today(
        self,
        project: str,
        surface: Optional[str],
        log_path: Optional[str] = None,
    ) -> int:
        """Count how many consolidation runs occurred today for this (project, surface).

        Reads from consolidation.log (JSON-lines format). Returns 0 if log missing.
        """
        if log_path is None:
            lore_dir = Path(self.config.db_path).parent
            log_path = str(lore_dir / "consolidation.log")

        if not Path(log_path).is_file():
            return 0

        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        count = 0
        try:
            for line in Path(log_path).read_text().splitlines():
                line = line.strip()
                if not line:
                    continue
                entry = json.loads(line)
                ts = entry.get("ts", "")
                if (
                    entry.get("project") == project
                    and entry.get("surface") == surface
                    and ts.startswith(today)
                ):
                    count += 1
        except Exception:
            pass
        return count

    def get_consolidation_log_entries(
        self,
        project: Optional[str] = None,
        surface: Optional[str] = None,
        limit: int = 10,
        log_path: Optional[str] = None,
    ) -> List[dict]:
        """Return recent consolidation log entries, newest first.

        Filters by project/surface when provided. Reads from consolidation.log.
        """
        if log_path is None:
            lore_dir = Path(self.config.db_path).parent
            log_path = str(lore_dir / "consolidation.log")

        entries = []
        if not Path(log_path).is_file():
            return entries

        try:
            for line in Path(log_path).read_text().splitlines():
                line = line.strip()
                if not line:
                    continue
                entry = json.loads(line)
                if project is not None and entry.get("project") != project:
                    continue
                if surface and entry.get("surface") != surface:
                    continue
                entries.append(entry)
        except Exception:
            pass

        entries.reverse()
        return entries[:limit]

    # -- Open-question lifecycle bridge (SH-106986) --

    def mirror_open_questions(self, session_id: str) -> dict:
        """Upsert a session's open_questions list into memory_items.

        Runs as its own short BEGIN IMMEDIATE transaction AFTER the session
        save has committed; at most MIRROR_MAX_QUESTIONS_PER_SAVE rows per
        call (the rest are picked up by backfill_open_questions). Idempotent:
        a repeat is a no-op (created=0). The session list itself is never
        edited -- the memory_items row is the lifecycle record.
        """
        if not self._memory_items_available:
            return {"ok": False, "code": "memory_items_unavailable", "created": 0}
        row = self.conn.execute(
            "SELECT project, open_questions FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
        if row is None:
            return {"ok": False, "code": "not_found", "created": 0}
        questions = self._parse_json_field(row["open_questions"])
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows, skipped_blank, truncated_to_cap = _open_question_rows(
            session_id, row["project"], questions, "mirror", session_id, now,
            cap=MIRROR_MAX_QUESTIONS_PER_SAVE,
        )
        created = 0
        if rows:
            with self._write_context() as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    created = _insert_open_question_rows(conn, rows)
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
        return {
            "ok": True, "created": created, "considered": len(rows),
            "skipped_blank": skipped_blank, "truncated_to_cap": truncated_to_cap,
        }

    def mirror_decisions(self, session_id: str) -> dict:
        """Mirror a session's decisions into memory_items under epoch identity.

        Own short BEGIN IMMEDIATE after the session commit; epoch selection and
        INSERT are one transaction so racing saves collide on the UNIQUE
        (project, external_id) key and DO NOTHING (SH-108208).
        """
        if not self._memory_items_available:
            return {"ok": False, "code": "memory_items_unavailable", "created": 0}
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self._write_context() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                created = memory_validity.mirror_session_decisions(conn, session_id, now)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return {"ok": True, "created": created}

    def _mirror_decisions_safe(self, session_id: str) -> None:
        """A mirror failure never fails the (already committed) session save."""
        try:
            self.mirror_decisions(session_id)
        except Exception as exc:
            logger.warning("decision mirror failed for session %s (save unaffected): %s",
                           session_id, exc)

    def decision_statuses(self, sessions) -> dict:
        """{(session_id, decision_text): memory_items row} per memory_validity."""
        if not self._memory_items_available:
            raise StatusLookupError("memory_items_unavailable")
        return memory_validity.decision_statuses_for(self.conn, sessions)

    def _mirror_open_questions_safe(self, session_id: str) -> None:
        """Mirror after a save; a failure (BUSY, disk) never fails the save.

        The session is already committed when this runs. On failure the
        questions simply render as open (pre-feature behaviour) until the
        idempotent backfill reconciles them.
        """
        try:
            self.mirror_open_questions(session_id)
        except Exception as exc:
            logger.warning(
                "open-question mirror failed for session %s (session save is "
                "unaffected; run --backfill-open-questions to reconcile): %s",
                session_id, exc,
            )

    def question_statuses(self, project: Optional[str], keys) -> dict:
        """{key: status} for the given question keys within one project.

        Keys with no row are absent. Raises StatusLookupError when the lookup
        itself fails; returns an error-free empty dict only when there are
        genuinely no rows.
        """
        if not self._memory_items_available:
            raise StatusLookupError("memory_items_unavailable")
        bucket = question_project(project)
        found = question_statuses(self.conn, keys)
        return {k: s for (p, k), s in found.items() if p == bucket}

    def apply_question_status(self, sessions, include_resolved: bool = False) -> str:
        """Rewrite each session's open_questions in place per lifecycle status.

        ONE batched lookup for the whole rendered session set. Resolved rows
        are dropped (or labelled "[resolved] " when include_resolved); strings
        with no row stay. Returns QUESTION_STATUS_APPLIED, or
        QUESTION_STATUS_UNAVAILABLE when the lookup could not run -- in which
        case every list is left as written so no question is hidden silently.
        Limits and counts stay SESSION counts; this touches only the rendered
        question strings.
        """
        sessions = list(sessions)
        keys = []
        for s in sessions:
            keys.extend(question_keys_for(s.open_questions))
        if not keys:
            return QUESTION_STATUS_APPLIED
        if not self._memory_items_available:
            return QUESTION_STATUS_UNAVAILABLE
        try:
            statuses = question_statuses(self.conn, keys)
        except StatusLookupError as exc:
            logger.warning("open-question status lookup unavailable: %s", exc)
            return QUESTION_STATUS_UNAVAILABLE
        for s in sessions:
            if s.open_questions:
                s.open_questions = filter_open_questions(
                    s.open_questions, s.project, statuses, include_resolved)
        return QUESTION_STATUS_APPLIED

    def apply_decision_status(self, sessions, include_resolved: bool = False) -> str:
        """Rewrite each session's decisions in place per validity (hide/label).

        ONE batched decision_statuses_for call. Superseded/expired decisions
        are dropped, or labelled when include_resolved. Returns
        QUESTION_STATUS_APPLIED or QUESTION_STATUS_UNAVAILABLE (lists untouched).
        """
        sessions = [s for s in sessions if s.decisions]
        if not sessions:
            return QUESTION_STATUS_APPLIED
        if not self._memory_items_available:
            return QUESTION_STATUS_UNAVAILABLE
        try:
            statuses = memory_validity.decision_statuses_for(self.conn, sessions)
        except StatusLookupError as exc:
            logger.warning("decision status lookup unavailable: %s", exc)
            return QUESTION_STATUS_UNAVAILABLE
        for s in sessions:
            s.decisions = memory_validity.render_decisions(
                s.id, s.decisions, statuses, include_resolved)
        return QUESTION_STATUS_APPLIED

    def _backup_database_for_backfill(self, backup_dir: Optional[Path] = None) -> Path:
        """Consistent SQLite online-backup copy, integrity-checked, 0600.

        Raises RuntimeError if the copy fails PRAGMA integrity_check. Restore
        procedure (also in the fallback script's --help): stop every LoreConvo
        process (MCP, hooks, Hermes); move aside sessions.db, sessions.db-wal,
        sessions.db-shm; copy the backup to sessions.db; restart.
        """
        src = Path(self.config.db_path)
        target_dir = Path(backup_dir) if backup_dir is not None else src.parent
        target_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        backup_path = target_dir / f"{src.name}.pre-oq-backfill-{stamp}"
        if backup_path.exists():
            raise RuntimeError(f"backup target already exists: {backup_path}")
        # The copy holds the same conversation text as the live store: 0600
        # before any page is written, and secure_delete=ON like every
        # writable connection (_open_conn is not used because the online
        # backup needs a plain destination handle, not a WAL-mode store).
        dest = sqlite3.connect(str(backup_path))
        try:
            os.chmod(str(backup_path), 0o600)
            dest.execute("PRAGMA secure_delete=ON")
            with self._write_lock:
                self._ensure_conn_locked().backup(dest)
            verdict = dest.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            dest.close()
        if verdict != "ok":
            raise RuntimeError(
                f"backup at {backup_path} failed integrity_check: {verdict}")
        return backup_path

    def _scan_open_questions_for_backfill(self, project: Optional[str]) -> dict:
        """Distinct (project, external_id) -> (first session_id, question text)
        across every session list, oldest session first. Also returns counts."""
        sql = ("SELECT id, project, open_questions FROM sessions "
               "WHERE open_questions IS NOT NULL AND open_questions != '[]'")
        params: list = []
        if project:
            normalized = project_key(project)
            sql += " AND project = ?"
            params.append(normalized)
        sql += " ORDER BY start_date ASC, id ASC"
        distinct = {}
        sessions_scanned = 0
        questions_seen = 0
        skipped_blank = 0
        for row in self.conn.execute(sql, params):
            sessions_scanned += 1
            bucket = question_project(row["project"])
            for q in self._parse_json_field(row["open_questions"]):
                questions_seen += 1
                ext = question_external_id(q)
                if ext is None:
                    skipped_blank += 1
                    continue
                distinct.setdefault((bucket, ext), (row["id"], str(q)))
        return {
            "distinct": distinct, "sessions_scanned": sessions_scanned,
            "questions_seen": questions_seen, "skipped_blank": skipped_blank,
        }

    def backfill_open_questions(
        self, project: Optional[str] = None, apply: bool = False,
        backup_dir: Optional[Path] = None, batch_size: int = BACKFILL_BATCH_SIZE,
    ) -> dict:
        """Mirror every legacy open question into memory_items.

        Dry-run by default: reports would_create / already_mirrored /
        skipped_blank and writes nothing. With apply=True: takes an
        integrity-checked backup first (refuses to continue if that fails),
        then inserts in batches of `batch_size`, each its own short
        transaction, every insert ON CONFLICT DO NOTHING -- so a crash between
        commit and the progress print can never duplicate or alter a row, and
        re-running continues (second run creates 0). BUSY: any
        BACKFILL_MAX_BUSY_FAILURES failures in total abort with counts. Any
        non-BUSY SQLite error: roll back, drop the connection, abort with
        counts. Nothing in `sessions` is edited or deleted.
        """
        report = {
            "ok": True, "apply": bool(apply), "project": project,
            "sessions_scanned": 0, "questions_seen": 0, "skipped_blank": 0,
            "would_create": 0, "already_mirrored": 0, "created": 0,
            "batches": 0, "busy_failures": 0, "backup_path": None,
            "longest_batch_seconds": 0.0, "run_id": str(uuid.uuid4()),
            "error": None,
        }
        if not self._memory_items_available:
            report["ok"] = False
            report["error"] = "memory_items_unavailable"
            return report

        scan = self._scan_open_questions_for_backfill(project)
        report.update({k: scan[k] for k in ("sessions_scanned", "questions_seen", "skipped_blank")})
        distinct = scan["distinct"]
        keys = [ext[len(OPEN_QUESTION_EXTERNAL_ID_PREFIX):] for (_, ext) in distinct]
        try:
            existing = question_statuses(self.conn, keys)
        except StatusLookupError as exc:
            report["ok"] = False
            report["error"] = f"status lookup failed: {exc}"
            return report
        pending = []
        for (bucket, ext), (session_id, text) in distinct.items():
            if (bucket, ext[len(OPEN_QUESTION_EXTERNAL_ID_PREFIX):]) in existing:
                report["already_mirrored"] += 1
            else:
                pending.append((bucket, session_id, text))
        report["would_create"] = len(pending)
        if not apply:
            return report

        try:
            report["backup_path"] = str(self._backup_database_for_backfill(backup_dir))
        except Exception as exc:
            report["ok"] = False
            report["error"] = f"backup failed, refusing to apply: {exc}"
            return report

        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows = []
        for bucket, session_id, text in pending:
            built, _, _ = _open_question_rows(
                session_id, bucket, [text], "backfill", report["run_id"], now)
            rows.extend(built)
        batch_size = max(1, int(batch_size))
        start = 0
        while start < len(rows):
            batch = rows[start:start + batch_size]
            began = time.monotonic()
            try:
                with self._write_context() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        created = _insert_open_question_rows(conn, batch)
                        conn.execute("COMMIT")
                    except Exception:
                        conn.execute("ROLLBACK")
                        raise
            except sqlite3.Error as exc:
                if _is_sqlite_busy(exc):
                    report["busy_failures"] += 1
                    if report["busy_failures"] >= BACKFILL_MAX_BUSY_FAILURES:
                        report["ok"] = False
                        report["error"] = (
                            f"aborted after {report['busy_failures']} BUSY failures: {exc}")
                        return report
                    continue  # retry the same batch
                report["ok"] = False
                report["error"] = f"aborted on SQLite error: {exc}"
                self.release_idle_connection()
                return report
            elapsed = time.monotonic() - began
            report["created"] += created
            report["batches"] += 1
            report["longest_batch_seconds"] = max(report["longest_batch_seconds"], elapsed)
            start += batch_size
        return report

    def backfill_decisions(
        self, project: Optional[str] = None, apply: bool = False,
        backup_dir: Optional[Path] = None,
    ) -> dict:
        """Mirror every legacy session decision into memory_items (SH-108211).

        Sessions are walked oldest-first (start_date, then id): the epoch rule
        in memory_validity opens epochs by start_date, so an old session must
        be mirrored before any newer one. Dry-run by default: ONE transaction
        runs the mirror over every session and is rolled back, so would_create
        counts exactly what apply would create (later sessions see earlier
        ones). apply=True takes the integrity-checked backup first (refuses on
        failure), then mirrors each session in its own short BEGIN IMMEDIATE.
        Re-running creates 0. Nothing in `sessions` is edited.
        """
        report = {
            "ok": True, "apply": bool(apply), "project": project,
            "sessions_scanned": 0, "decisions_seen": 0, "would_create": 0,
            "created": 0, "backup_path": None, "run_id": str(uuid.uuid4()),
            "error": None,
        }
        if not self._memory_items_available:
            report["ok"] = False
            report["error"] = "memory_items_unavailable"
            return report

        sql = ("SELECT id, decisions FROM sessions "
               "WHERE decisions IS NOT NULL AND decisions != '[]'")
        params: list = []
        if project:
            sql += " AND project = ?"
            params.append(project_key(project))
        sql += " ORDER BY start_date ASC, id ASC"
        session_ids = []
        for row in self.conn.execute(sql, params).fetchall():
            session_ids.append(row["id"])
            report["decisions_seen"] += len(self._parse_json_field(row["decisions"]))
        report["sessions_scanned"] = len(session_ids)

        if not apply:
            now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            try:
                with self._write_context() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        for sid in session_ids:
                            report["would_create"] += memory_validity.mirror_session_decisions(
                                conn, sid, now)
                    finally:
                        conn.execute("ROLLBACK")
            except Exception as exc:
                report["ok"] = False
                report["error"] = f"dry run failed: {exc}"
            return report

        try:
            report["backup_path"] = str(self._backup_database_for_backfill(backup_dir))
        except Exception as exc:
            report["ok"] = False
            report["error"] = f"backup failed, refusing to apply: {exc}"
            return report

        for sid in session_ids:
            try:
                result = self.mirror_decisions(sid)
            except Exception as exc:
                report["ok"] = False
                report["error"] = f"aborted on session {sid}: {exc}"
                return report
            report["created"] += result["created"]
        return report

    def suggest_resolved_open_questions(
        self, project: Optional[str] = None, limit: int = 50,
    ) -> dict:
        """Suggest-only assist: open mirrored questions whose normalized text
        is contained in a LATER session's decisions in the same project.

        Exact containment on normalized text; no embedding, no LLM, never
        auto-closes. Each hit is labelled "candidate" with the matching
        session id so a human or agent can call transition_memory_item.
        """
        if not self._memory_items_available:
            return {"ok": False, "code": "memory_items_unavailable",
                    "message": "Structured memory items are unavailable on this installation."}
        limit = max(1, min(int(limit), 200))
        sql = ("SELECT m.id, m.project, m.title, m.created_at, m.session_id, "
               "s.start_date AS origin_start FROM memory_items m "
               "LEFT JOIN sessions s ON s.id = m.session_id "
               "WHERE m.item_type = ? AND m.status = 'open' AND m.external_id LIKE ?")
        params: list = [OPEN_QUESTION_ITEM_TYPE, OPEN_QUESTION_EXTERNAL_ID_PREFIX + "%"]
        if project:
            sql += " AND m.project = ?"
            params.append(question_project(project_key(project)))
        sql += " ORDER BY m.created_at ASC"
        open_rows = self.conn.execute(sql, params).fetchall()

        decisions_by_project: dict = {}
        candidates = []
        for item in open_rows:
            bucket = item["project"]
            if bucket not in decisions_by_project:
                # A NULL/empty session project mirrors into the 'unspecified'
                # bucket (question_project), so match both spellings there.
                drows = self.conn.execute(
                    "SELECT id, title, start_date, decisions FROM sessions "
                    "WHERE (project = ? OR (? = ? AND (project IS NULL OR project = ''))) "
                    "AND decisions IS NOT NULL AND decisions != '[]'",
                    (bucket, bucket, question_project(None)),
                ).fetchall()
                decisions_by_project[bucket] = [
                    (d["id"], d["title"], d["start_date"] or "",
                     [(dec, normalize_question(dec)) for dec in self._parse_json_field(d["decisions"])])
                    for d in drows
                ]
            needle = normalize_question(item["title"])
            if not needle:
                continue
            origin = item["origin_start"] or item["created_at"] or ""
            for sid, stitle, sdate, decs in decisions_by_project[bucket]:
                if sid == item["session_id"] or sdate <= origin:
                    continue
                hit = next((dec for dec, norm in decs if needle in norm), None)
                if hit is not None:
                    candidates.append({
                        "label": "candidate",
                        "item_id": item["id"],
                        "project": bucket,
                        "question": item["title"],
                        "candidate_session_id": sid,
                        "candidate_session_title": stitle,
                        "candidate_session_date": sdate,
                        "matched_decision": hit,
                    })
                    break
            if len(candidates) >= limit:
                break
        return {"ok": True, "candidates": candidates, "count": len(candidates),
                "open_questions_checked": len(open_rows)}

    def verify_memory_items_fts_integrity(self) -> dict:
        """Check memory_items_fts consistency via the FTS5 built-in integrity-check.

        Uses the FTS5 built-in mechanism rather than a custom rowid NOT IN
        scan (O(n^2)). [r4 ops-cost HIGH #13]
        """
        if not self._memory_items_fts_available:
            return {"ok": True, "error": None, "note": "memory_items FTS is not enabled on this installation."}
        try:
            self.conn.execute(
                "INSERT INTO memory_items_fts(memory_items_fts) VALUES('integrity-check')"
            )
            return {"ok": True, "error": None}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _check_memory_items_fts_rebuild_disk_space(self) -> None:
        """Raise RuntimeError if free disk space is under 2x the DB file size.

        The 2x estimate is conservative: FTS5 rebuild rewrites the index file,
        which temporarily needs space for both the old and new copies. [r4
        ops-cost HIGH #13]
        """
        db_path = Path(self.config.db_path)
        if not db_path.exists():
            return
        db_size = db_path.stat().st_size
        available = shutil.disk_usage(db_path.parent).free
        if available < db_size * 2:
            raise RuntimeError(
                "Insufficient disk space for FTS rebuild: need ~{}MB free, have {}MB.".format(
                    db_size * 2 // (1024 * 1024), available // (1024 * 1024)
                )
            )

    def rebuild_memory_items_fts_index(self) -> dict:
        """Verify memory_items_fts integrity, check disk space, then rebuild if needed.

        Circuit-breaker: if verify still fails post-rebuild (e.g. the
        application bug causing corruption is still present), this returns
        an error instead of looping. [r4 ops-cost HIGH: "FTS rebuild loop
        when application bug causes corruption"]
        """
        if not self._memory_items_fts_available:
            return {"ok": False, "code": "fts_unavailable", "message": "memory_items FTS is not enabled on this installation."}
        integrity = self.verify_memory_items_fts_integrity()
        if integrity["ok"]:
            return {"ok": True, "message": "memory_items FTS index is consistent; no rebuild needed."}
        try:
            self._check_memory_items_fts_rebuild_disk_space()
        except RuntimeError as exc:
            return {"ok": False, "code": "insufficient_disk", "message": str(exc)}
        try:
            self.conn.execute("INSERT INTO memory_items_fts(memory_items_fts) VALUES('rebuild')")
        except Exception as exc:
            return {"ok": False, "code": "rebuild_failed", "message": str(exc)}
        post = self.verify_memory_items_fts_integrity()
        if not post["ok"]:
            return {
                "ok": False, "code": "post_rebuild_inconsistent",
                "message": "FTS index still inconsistent after rebuild: " + (post["error"] or ""),
            }
        return {"ok": True, "message": "memory_items FTS index rebuilt successfully."}
