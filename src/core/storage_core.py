"""LoreConvo storage core -- stdlib-only module for database connections.

Imports only stdlib modules so hooks can import it without pulling in
config, hybrid_search, or models. Every database connection path must
go through _open_conn() so WAL, busy_timeout, foreign_keys=ON, and
file permissions stay consistent.

This module is the single source of truth for DDL constants, schema
revision, connection opening, schema initialization, session upsert,
and FTS5 query sanitization. database.py imports from here and
re-exports _open_conn so no existing caller changes.
"""

import hashlib
import json
import logging
import os
import re
import sqlite3
import stat
import tempfile
import unicodedata
from pathlib import Path

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Secret redaction for non-SessionDatabase writers (SH-105853)
# ---------------------------------------------------------------------------
# Hooks load this module by file path (no package), so a relative import is
# not always available; fall back to loading the sibling generated module by
# path. secret_redaction.py is stdlib-only, like this module.

def _load_secret_redaction():
    try:
        from . import secret_redaction  # package context
        return secret_redaction
    except ImportError:
        import importlib.util
        path = Path(__file__).with_name("secret_redaction.py")
        spec = importlib.util.spec_from_file_location(
            "_loreconvo_secret_redaction", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module


_secret_redaction = _load_secret_redaction()


def redact_text(text):
    """Return text with secret shapes replaced by the redaction marker."""
    return _secret_redaction.redact_secrets(text)[0]


_HOME_PATH_RE = re.compile(
    r"(?i)(/Users/|/home/|[A-Z]:\\Users\\)[^/\\\s\"'`:;,)\]]+")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")


def redact_for_remote(text):
    """redact_text plus home-directory user names and email addresses.

    SH-108034: redact_text is secrets-only on purpose -- it also guards every
    DB write, where rewriting paths/emails would damage local recall. Text
    leaving the machine for a remote summarizer gets this stricter scrub.
    """
    text = redact_text(text)
    marker = _secret_redaction.REDACTION_MARKER
    text = _HOME_PATH_RE.sub(lambda m: m.group(1) + marker, text)
    return _EMAIL_RE.sub(marker, text)


def redact_json_text(text):
    """Redact string values inside a JSON-encoded field.

    Decodes first so a secret inside a JSON string (whose quotes are
    escaped) is still matched; re-encodes only when something changed.
    Non-JSON text is redacted as plain text.
    """
    if not text:
        return text
    try:
        decoded = json.loads(text)
    except (TypeError, ValueError):
        return redact_text(text)
    redacted, count = _secret_redaction.redact_value(decoded)
    return json.dumps(redacted) if count else text


def redact_parsed_session(parsed):
    """Copy of a hook-parsed session dict with free-text fields redacted."""
    out = dict(parsed)
    for key in ("title", "summary", "decisions", "artifacts", "open_questions"):
        if key in out:
            out[key] = _secret_redaction.redact_value(out[key])[0]
    return out

# Schema revision -- increment on any DDL change.
# Used as PRAGMA user_version for cross-environment compatibility gating.
SCHEMA_REVISION = 4

# Canonical surface vocabulary (SH-107153). server.py validates every write
# against this set; the one-shot migrate_surfaces.py script and any other
# stdlib-only caller import it from here rather than importing the FastMCP
# server module or restating the list.
ALLOWED_SURFACES = ("code", "chat", "cowork")

# ---------------------------------------------------------------------------
# DDL constants
# ---------------------------------------------------------------------------

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sessions (
    id              TEXT PRIMARY KEY NOT NULL,
    title           TEXT NOT NULL,
    surface         TEXT NOT NULL,
    project         TEXT,
    start_date      TEXT NOT NULL,
    end_date        TEXT,
    summary         TEXT,
    decisions       TEXT,
    artifacts       TEXT,
    open_questions  TEXT,
    tags            TEXT,
    created_at      TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    source          TEXT DEFAULT 'session',
    external_tool_session INTEGER DEFAULT 0,
    shared_by       TEXT,
    origin_machine  TEXT,
    content_hash    TEXT,
    reasoning_notes TEXT,
    previous_summary TEXT,
    expires_at      TEXT,
    staleness_hint  TEXT,
    keep_forever    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS session_skills (
    session_id       TEXT NOT NULL REFERENCES sessions(id),
    skill_name       TEXT NOT NULL,
    skill_source     TEXT,
    invocation_count INTEGER DEFAULT 1,
    position         INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (session_id, skill_name)
);

CREATE TABLE IF NOT EXISTS projects (
    name            TEXT PRIMARY KEY,
    description     TEXT,
    expected_skills TEXT,
    default_persona TEXT,
    instructions    TEXT,
    created_at      TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS persona_sessions (
    persona_name    TEXT NOT NULL,
    session_id      TEXT NOT NULL REFERENCES sessions(id),
    relevance_note  TEXT,
    PRIMARY KEY (persona_name, session_id)
);

CREATE TABLE IF NOT EXISTS session_links (
    from_session_id TEXT NOT NULL REFERENCES sessions(id),
    to_session_id   TEXT NOT NULL REFERENCES sessions(id),
    link_type       TEXT DEFAULT 'continues',
    PRIMARY KEY (from_session_id, to_session_id)
);

CREATE INDEX IF NOT EXISTS idx_sessions_start_date ON sessions(start_date);
CREATE INDEX IF NOT EXISTS idx_sessions_project ON sessions(project);
CREATE INDEX IF NOT EXISTS idx_persona_sessions_name ON persona_sessions(persona_name);

CREATE TABLE IF NOT EXISTS session_cooccurrences (
    term       TEXT NOT NULL,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    frequency  INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (term, session_id)
);

CREATE INDEX IF NOT EXISTS idx_cooccurrences_session ON session_cooccurrences(session_id);
CREATE INDEX IF NOT EXISTS idx_cooccurrences_term ON session_cooccurrences(term);

CREATE TABLE IF NOT EXISTS project_instruction_audit (
    id              TEXT PRIMARY KEY DEFAULT (lower(hex(randomblob(16)))),
    project_name    TEXT NOT NULL REFERENCES projects(name),
    session_id      TEXT,
    changed_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    old_value       TEXT,
    new_value       TEXT
);

CREATE INDEX IF NOT EXISTS idx_project_instruction_audit_project ON project_instruction_audit(project_name);
CREATE INDEX IF NOT EXISTS idx_project_instruction_audit_date ON project_instruction_audit(changed_at);
"""

DREAMING_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS memory_digests (
    id              TEXT PRIMARY KEY DEFAULT (lower(hex(randomblob(16)))),
    project         TEXT NOT NULL,
    surface         TEXT,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    source_count    INTEGER DEFAULT 0,
    oldest_session_date TEXT,
    newest_session_date TEXT,
    decisions       TEXT,
    open_questions  TEXT,
    known_stack     TEXT,
    stale_facts     TEXT,
    digest_markdown TEXT,
    mode            TEXT DEFAULT 'heuristic',
    tier            TEXT DEFAULT 'free',
    disabled        INTEGER DEFAULT 0,
    api_key_found   INTEGER DEFAULT 1,
    source_session_ids TEXT,
    safety_invalidated INTEGER DEFAULT 0,
    UNIQUE(project, surface)
);
"""

FTS_SQL = """
CREATE VIRTUAL TABLE IF NOT EXISTS sessions_fts USING fts5(
    title, summary, decisions, tags, open_questions, reasoning_notes,
    content=sessions, content_rowid=rowid
);
"""

FTS_TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS sessions_ai AFTER INSERT ON sessions BEGIN
    INSERT INTO sessions_fts(rowid, title, summary, decisions, tags, open_questions, reasoning_notes)
    VALUES (new.rowid, new.title, new.summary, new.decisions, new.tags, new.open_questions, new.reasoning_notes);
END;

-- sessions_fts is an EXTERNAL-CONTENT table (content=sessions). Rows must be
-- removed with the special 'delete' command carrying the OLD column values --
-- a plain UPDATE/DELETE corrupts the index (SH-13438). Do not "simplify" these
-- back to ordinary DML.
CREATE TRIGGER IF NOT EXISTS sessions_au AFTER UPDATE ON sessions BEGIN
    INSERT INTO sessions_fts(sessions_fts, rowid, title, summary, decisions,
        tags, open_questions, reasoning_notes)
    VALUES ('delete', old.rowid, old.title, old.summary, old.decisions,
        old.tags, old.open_questions, old.reasoning_notes);
    INSERT INTO sessions_fts(rowid, title, summary, decisions, tags,
        open_questions, reasoning_notes)
    VALUES (new.rowid, new.title, new.summary, new.decisions, new.tags,
        new.open_questions, new.reasoning_notes);
END;

CREATE TRIGGER IF NOT EXISTS sessions_ad AFTER DELETE ON sessions BEGIN
    INSERT INTO sessions_fts(sessions_fts, rowid, title, summary, decisions,
        tags, open_questions, reasoning_notes)
    VALUES ('delete', old.rowid, old.title, old.summary, old.decisions,
        old.tags, old.open_questions, old.reasoning_notes);
END;
"""

# Verbatim recall (SH-106224). session_chunks_fts is an EXTERNAL-CONTENT
# table like sessions_fts: rows are removed with the special 'delete'
# command carrying the OLD values. Do not replace with plain DML (SH-13438).
VERBATIM_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS session_chunks (
    id          INTEGER PRIMARY KEY,
    session_id  TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    seq         INTEGER NOT NULL CHECK (seq >= 0),
    exchange    INTEGER NOT NULL CHECK (exchange >= 0),
    kind        TEXT NOT NULL DEFAULT 'text',
    text        TEXT NOT NULL,
    char_count  INTEGER NOT NULL,
    source      TEXT NOT NULL,
    created_at  TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE (session_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_session_chunks_session
    ON session_chunks(session_id, exchange);

CREATE TABLE IF NOT EXISTS session_sources (
    session_id          TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    surface             TEXT NOT NULL,
    external_session_id TEXT,
    id_source           TEXT,
    transcript_path     TEXT,
    captured_exchange   INTEGER NOT NULL DEFAULT -1,
    updated_at          TEXT,
    PRIMARY KEY (session_id, surface)
);
CREATE INDEX IF NOT EXISTS idx_session_sources_external
    ON session_sources(surface, external_session_id);

-- Deleted-text watermark (SH-106804). Holds no text: only the highest
-- exchange index whose text the user deleted, so a later hook or backfill
-- never stores that text again.
CREATE TABLE IF NOT EXISTS session_text_purges (
    session_id     TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
    purged_through INTEGER NOT NULL,
    purged_at      TEXT
);

CREATE VIRTUAL TABLE IF NOT EXISTS session_chunks_fts USING fts5(
    text, content=session_chunks, content_rowid=id
);

CREATE TRIGGER IF NOT EXISTS session_chunks_ai AFTER INSERT ON session_chunks BEGIN
    INSERT INTO session_chunks_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS session_chunks_ad AFTER DELETE ON session_chunks BEGIN
    INSERT INTO session_chunks_fts(session_chunks_fts, rowid, text)
    VALUES ('delete', old.id, old.text);
END;
CREATE TRIGGER IF NOT EXISTS session_chunks_au AFTER UPDATE ON session_chunks BEGIN
    INSERT INTO session_chunks_fts(session_chunks_fts, rowid, text)
    VALUES ('delete', old.id, old.text);
    INSERT INTO session_chunks_fts(rowid, text) VALUES (new.id, new.text);
END;
"""


def readonly_uri(db_path) -> str:
    """SQLite URI for a read-only open that creates no files (SH-107000).

    mode=ro on an idle WAL store still creates empty -wal/-shm files. When
    neither exists no connection has the store open, so immutable=1 is safe
    and creates nothing. If either exists a writer may be live: stay on plain
    mode=ro so its commits stay visible.
    """
    p = str(db_path)
    idle = not (os.path.exists(p + "-wal") or os.path.exists(p + "-shm"))
    return f"file:{p}?" + ("mode=ro&immutable=1" if idle else "mode=ro")


def ensure_verbatim_schema(conn: sqlite3.Connection) -> None:
    """Create the verbatim recall tables, index and triggers. Idempotent.

    For pre-existing databases where session_chunks was created without
    CHECK constraints (SH-106607), rebuild the table to add them. SQLite
    has no ALTER TABLE ADD CONSTRAINT, so we use the standard table
    rebuild: create new table, copy data, drop old, rename.
    """
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name IN ('session_chunks', 'session_chunks_new')")}
    if "session_chunks_new" in tables and "session_chunks" not in tables:
        # An earlier rebuild stopped between DROP and RENAME: finish it
        # rather than create an empty table beside the copied rows.
        conn.execute("ALTER TABLE session_chunks_new RENAME TO session_chunks")
    row = conn.execute(
        "SELECT sql FROM sqlite_master "
        "WHERE type='table' AND name='session_chunks'"
    ).fetchone()
    if row and "CHECK (seq >= 0)" not in (row[0] or ""):
        # One transaction, so a crash leaves either the old table or the
        # new one, never a half-built pair (SH-106804).
        conn.executescript("""
            BEGIN IMMEDIATE;
            DROP TABLE IF EXISTS session_chunks_new;
            CREATE TABLE session_chunks_new (
                id          INTEGER PRIMARY KEY,
                session_id  TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                seq         INTEGER NOT NULL CHECK (seq >= 0),
                exchange    INTEGER NOT NULL CHECK (exchange >= 0),
                kind        TEXT NOT NULL DEFAULT 'text',
                text        TEXT NOT NULL,
                char_count  INTEGER NOT NULL,
                source      TEXT NOT NULL,
                created_at  TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
                UNIQUE (session_id, seq)
            );
            INSERT INTO session_chunks_new
                SELECT * FROM session_chunks;
            DROP TABLE session_chunks;
            ALTER TABLE session_chunks_new RENAME TO session_chunks;
            COMMIT;
        """)
        # Rebuild the FTS5 index to re-sync with the recreated content table.
        try:
            conn.execute(
                "INSERT INTO session_chunks_fts(session_chunks_fts) VALUES('rebuild')"
            )
        except sqlite3.OperationalError:
            pass  # FTS5 table may not exist yet; VERBATIM_SCHEMA_SQL creates it.
    conn.executescript(VERBATIM_SCHEMA_SQL)


ANTI_PATTERN_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS anti_pattern_sessions (
    session_id TEXT NOT NULL,
    tagged_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    source     TEXT NOT NULL DEFAULT 'unknown',
    PRIMARY KEY (session_id),
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_anti_pattern_tagged_at
    ON anti_pattern_sessions (tagged_at DESC);

CREATE TABLE IF NOT EXISTS anti_pattern_audit_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT NOT NULL,
    action      TEXT NOT NULL CHECK(action IN ('tag', 'untag')),
    source      TEXT NOT NULL DEFAULT 'unknown',
    reason      TEXT,
    occurred_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_ap_audit_session
    ON anti_pattern_audit_log (session_id, occurred_at DESC);

CREATE TABLE IF NOT EXISTS anti_pattern_rate_state (
    operation    TEXT NOT NULL PRIMARY KEY,
    window_start TEXT NOT NULL,
    call_count   INTEGER NOT NULL DEFAULT 0
);
"""

# ---------------------------------------------------------------------------
# Connection management
# ---------------------------------------------------------------------------

def _is_in_memory_db(db_path) -> bool:
    """True for in-memory SQLite databases.

    In-memory databases cannot use WAL -- ``PRAGMA journal_mode=WAL`` always
    returns "memory" -- and there is no file for a second client to lock into a
    conflicting mode, so the WAL mixing guard does not apply to them. Used by
    tests (db_path=":memory:") and any in-memory URI form.
    """
    p = str(db_path)
    if p == ":memory:":
        return True
    if p.startswith("file:"):
        return ":memory:" in p or "mode=memory" in p
    return False


def discover_loreconvo_db(
    custom_path: str | None = None, require_existing: bool = False
) -> Path:
    """Discover the LoreConvo sessions.db using unified logic.

    Priority order:
    1. custom_path (--db-path flag argument)
    2. LORECONVO_DB environment variable
    3. Cowork VM mount paths (/sessions/*/mnt/.loreconvo/sessions.db)
    4. Default ~/.loreconvo/sessions.db

    require_existing=True makes a set-but-missing LORECONVO_DB (and an
    absent default path) raise FileNotFoundError -- the fallback script's
    hard-fail contract, never a silent fall-through to a different corpus.
    Default False preserves the server's create-on-first-use contract:
    Config() returns the env-named path even when the file does not exist
    yet and SessionDatabase creates it on first write.

    Returns Path object (may not exist; caller is responsible for creation).
    """
    custom_path_arg = custom_path
    if custom_path_arg:
        return Path(custom_path_arg).expanduser().resolve()
    if os.environ.get("LORECONVO_DB"):
        env_path = Path(os.environ["LORECONVO_DB"]).expanduser().resolve()
        if not env_path.exists() and require_existing:
            raise FileNotFoundError(
                f"ERROR: LORECONVO_DB is set but database does not exist at "
                f"{env_path}.\nFix the path, unset LORECONVO_DB, or pass --db-path."
            )
        return env_path
    try:
        sessions_dir = Path("/sessions")
        if sessions_dir.exists():
            for mount_db in sessions_dir.glob("*/mnt/.loreconvo/sessions.db"):
                if mount_db.exists():
                    return mount_db
    except (OSError, PermissionError):
        pass
    default_path = Path.home() / ".loreconvo" / "sessions.db"
    if not default_path.exists() and require_existing:
        raise FileNotFoundError(
            f"ERROR: no LoreConvo database found at {default_path} and no "
            f"LORECONVO_DB override is set."
        )
    return default_path


def _open_conn(db_path, busy_timeout_ms=10000) -> sqlite3.Connection:
    """Open a SQLite connection with all required pragmas for LoreConvo.

    Sets isolation_level=None (autocommit), row_factory=Row, WAL mode (with
    warning on filesystems that do not support WAL), busy_timeout (default
    10000ms for core, 2000ms for hooks), and foreign_keys=ON. All connection
    open paths must use this helper so FK enforcement is guaranteed on every
    connection.
    """
    if not _is_in_memory_db(db_path):
        # Never bare-open/close an inode already owned by SQLite: a close can
        # release this process's POSIX locks. Publish new files only after the
        # private creation descriptor is closed, including concurrent creators.
        try:
            metadata = os.stat(db_path)
        except FileNotFoundError:
            fd, staged_path = tempfile.mkstemp(
                prefix=".loreconvo-db-", dir=Path(db_path).parent)
            try:
                try:
                    if hasattr(os, "fchmod"):
                        os.fchmod(fd, 0o600)
                finally:
                    os.close(fd)
                if not hasattr(os, "fchmod"):
                    # Windows before Python 3.13 has no fchmod (SH-106812).
                    os.chmod(staged_path, 0o600)
                try:
                    os.link(staged_path, db_path)
                except FileExistsError:
                    pass  # Another creator published first; never replace it.
            finally:
                os.unlink(staged_path)
            metadata = os.stat(db_path)
        if stat.S_ISDIR(metadata.st_mode):
            raise IsADirectoryError(str(db_path))
        if not stat.S_ISREG(metadata.st_mode):
            raise sqlite3.OperationalError("Database path must be a regular file")
        os.chmod(db_path, 0o600)
        for sidecar in (str(db_path) + '-shm', str(db_path) + '-wal'):
            if os.path.exists(sidecar):
                os.chmod(sidecar, 0o600)
    conn = sqlite3.connect(str(db_path), isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
    row = conn.execute("PRAGMA journal_mode=WAL").fetchone()
    actual_mode = row[0] if row else "unknown"
    if actual_mode != "wal" and not _is_in_memory_db(db_path):
        logger.warning(
            "Database at '%s' is in '%s' journal mode; WAL is unavailable "
            "on this filesystem (common with network mounts, FUSE, or "
            "filesystems without POSIX shared-memory). Falling back to "
            "'%s' mode. This process's own connection locking prevents "
            "intra-process conflicts, but if other processes open the "
            "same file with a different journal mode, corruption is "
            "possible.",
            db_path,
            actual_mode,
            actual_mode,
        )
    conn.execute("PRAGMA foreign_keys=ON")
    # SH-106224-F09: secure_delete zero-fills freed pages/cells so deleted
    # conversation text does not linger in the raw database file. Every
    # writable connection opens through _open_conn, so this covers the
    # capture hooks, backfill, and the session-delete cascade.
    conn.execute("PRAGMA secure_delete=ON")
    # SH-106568: verify secure_delete actually took effect. Some SQLite builds
    # silently ignore the pragma; a 0 return means deleted conversation text
    # would linger in the raw DB file. Fail closed.
    sd = conn.execute("PRAGMA secure_delete").fetchone()
    if not sd or sd[0] != 1:
        raise RuntimeError(
            "secure_delete=ON was not accepted by SQLite at %s" % db_path)
    return conn


# ---------------------------------------------------------------------------
# Schema initialization
# ---------------------------------------------------------------------------

def ensure_schema(conn: sqlite3.Connection) -> None:
    """Run CREATE TABLE IF NOT EXISTS and stamp user_version.

    Idempotent -- safe to call on every connection open. Stamps
    PRAGMA user_version = SCHEMA_REVISION when the current value is
    lower (never downgrades).
    """
    conn.executescript(SCHEMA_SQL)
    ensure_verbatim_schema(conn)
    session_cols = {
        row[1] for row in conn.execute("PRAGMA table_info(sessions)").fetchall()
    }
    missing_columns = {
        "shared_by": "TEXT",
        "origin_machine": "TEXT",
        "content_hash": "TEXT",
        "reasoning_notes": "TEXT",
        "previous_summary": "TEXT",
        "expires_at": "TEXT",
        "staleness_hint": "TEXT",
        "keep_forever": "INTEGER NOT NULL DEFAULT 0",
    }
    for name, column_type in missing_columns.items():
        if name not in session_cols:
            conn.execute(
                f"ALTER TABLE sessions ADD COLUMN {name} {column_type}"
            )
    # session_skills gained a `position` column (SH-103920) to preserve the
    # order skills were used in. The hook path opens DBs via ensure_schema,
    # which has no table-recreation migration, so add the column here too.
    skill_cols = {
        row[1] for row in conn.execute("PRAGMA table_info(session_skills)").fetchall()
    }
    if "position" not in skill_cols:
        conn.execute(
            "ALTER TABLE session_skills ADD COLUMN position INTEGER NOT NULL DEFAULT 0"
        )
    row = conn.execute("PRAGMA user_version").fetchone()
    current = row[0] if row else 0
    if current < SCHEMA_REVISION:
        conn.execute(f"PRAGMA user_version = {SCHEMA_REVISION}")


# ---------------------------------------------------------------------------
# Session upsert -- single definition for all callers
# ---------------------------------------------------------------------------

def upsert_session(conn: sqlite3.Connection, session_id: str, title: str,
                   surface: str, project: str = None, start_date: str = None,
                   end_date: str = None, summary: str = None,
                   decisions: str = None, artifacts: str = None,
                   open_questions: str = None, tags: str = None,
                   source: str = "session",
                   external_tool_session: int = 0) -> None:
    """Insert or update a session row.

    Uses an UPSERT with the canonical column set. All callers
    (hooks, core, fallback script, summarizer) use this single definition
    so FK cascades, column defaults, and conflict resolution are uniform.
    """
    title = redact_text(title)
    summary = redact_text(summary)
    decisions = redact_json_text(decisions)
    artifacts = redact_json_text(artifacts)
    open_questions = redact_json_text(open_questions)
    project = normalize_project_name(project)
    existing = conn.execute(
        "SELECT summary, project, surface, source, external_tool_session "
        "FROM sessions WHERE id=?",
        (session_id,),
    ).fetchone()
    conn.execute(
        """INSERT INTO sessions
           (id, title, surface, project, start_date, end_date,
            summary, decisions, artifacts, open_questions, tags,
            source, external_tool_session)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(id) DO UPDATE SET
           title=excluded.title,
           surface=excluded.surface,
           project=excluded.project,
           start_date=excluded.start_date,
           end_date=excluded.end_date,
           previous_summary=CASE
               WHEN sessions.summary IS NOT excluded.summary THEN sessions.summary
               ELSE sessions.previous_summary
           END,
           summary=excluded.summary,
           decisions=excluded.decisions,
           artifacts=excluded.artifacts,
           open_questions=excluded.open_questions,
           tags=excluded.tags,
           source=excluded.source,
           external_tool_session=excluded.external_tool_session""",
        (session_id, title, surface, project, start_date, end_date,
         summary, decisions, artifacts, open_questions, tags,
         source, external_tool_session),
    )
    if existing and any((
        existing["summary"] != summary,
        existing["project"] != project,
        existing["surface"] != surface,
        existing["source"] != source,
        bool(existing["external_tool_session"]) != bool(external_tool_session),
    )):
        try:
            for digest_project, digest_surface in (
                (existing["project"], existing["surface"]),
                (project, surface),
            ):
                conn.execute(
                    "UPDATE memory_digests SET safety_invalidated=1 "
                    "WHERE project=? AND (surface IS NULL OR surface IS ?)",
                    (digest_project or "", digest_surface),
                )
        except sqlite3.OperationalError:
            pass


# ---------------------------------------------------------------------------
# FTS5 query sanitization
#
# Single source of truth. database.py (SessionDatabase) and the fallback
# script in scripts/ both import these -- neither re-implements them.
# Raw user input must never reach a MATCH clause: FTS5 parses bare
# hyphens and colons as query syntax, so "SH-100406" raises
# OperationalError: no such column: 100406.
# ---------------------------------------------------------------------------

def expand_compound_token(token: str):
    """Split a compound token (camelCase, PascalCase) into parts.

    Returns the original token plus its constituent parts for camelCase/PascalCase
    so FTS5 matches both the compound form and individual words.

    Snake_case tokens are NOT expanded -- they are returned as-is.
    This avoids false matches from common subwords (e.g., "social" in "social_pipeline").

    Only expands tokens that are purely alphanumeric (plus underscores).
    Tokens with hyphens, colons, or other special chars are left as-is
    since those are not compound identifiers.

    Examples:
        "autoSave"      -> ["autoSave", "auto", "Save"]
        "PreCompact"    -> ["PreCompact", "Pre", "Compact"]
        "snake_case"    -> ["snake_case"]
        "simple"        -> ["simple"]
        "agent:ron"     -> ["agent:ron"]  (colon = not a compound)
        "K-1"           -> ["K-1"]        (hyphen = not a compound)
    """
    # Only attempt expansion on tokens that look like identifiers
    # (alphanumeric + underscores only)
    if not re.match(r'^[A-Za-z0-9_]+$', token):
        return [token]

    # snake_case / SCREAMING_SNAKE: don't expand, return as-is
    # (e.g., "social_pipeline" -> ["social_pipeline"], not ["social_pipeline", "social", "pipeline"])
    if '_' in token:
        return [token]

    parts = []
    # camelCase / PascalCase: split on case transitions
    # "autoSave" -> ["auto", "Save"], "HTMLParser" -> ["HTML", "Parser"]
    camel_parts = re.findall(r'[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+', token)
    if len(camel_parts) > 1:
        parts = camel_parts

    if not parts:
        return [token]
    # Return original token first (for exact match), then expanded parts
    return [token] + parts


_PRECISE_LOOKUP_TOKEN_RE = re.compile(r'^[A-Za-z]{1,8}-\d+$')


def has_precise_lookup_token(query: str) -> bool:
    """True if any whitespace-separated token looks like a ticket ref
    (e.g. "SH-100406").

    Used to suppress the SH-106145 AND-empty-to-OR fallback for this
    query shape: a ref + keyword search is a precision lookup, and the
    2026-08-11 fix (test_absent_term_still_excludes) deliberately pins
    AND-exclusion for it -- a ref that doesn't match any session must
    return nothing, not an unrelated session that happens to share the
    other word. The OR fallback is for vaguer, multi-content-word recall
    queries (no ref-shaped token), not targeted ref lookups.
    """
    return any(
        _PRECISE_LOOKUP_TOKEN_RE.match(tok.strip('"'))
        for tok in query.split()
    )


def sanitize_fts_query(query: str, match_any: bool = False) -> str:
    """Sanitize and preprocess user input for FTS5 MATCH.

    Processing steps:
    1. Split on whitespace into raw tokens.
    2. Handle explicit trailing `*` by stripping it before processing.
    3. Expand compound tokens (camelCase/PascalCase) into parts.
    4. Apply prefix matching (trailing *) for short alpha tokens (<=10 chars)
       so partial terms like "consolid" match "consolidation".
    5. Quote each token to escape FTS5 operators (hyphens, colons).
    6. Implicit AND across all tokens (FTS5 default), or explicit OR across
       all tokens when match_any=True (SH-106145: the Free-tier empty-
       retrieval fallback -- a multi-word query where not every word
       appears in the same session summary should still surface the
       best BM25-ranked partial match instead of nothing).

    Examples:
        "stripe billing"     -> '"stripe" "billing"'
        "autoSave"           -> '"autoSave" OR "auto" OR "Save"'
        "snake_case"         -> '"snake_case"'
        "consolid"           -> '"consolid"*'
        "word*"              -> '"word"*'
        "fts-migration"      -> '"fts-migration"'
        "agent:ron"          -> '"agent:ron"'
        "K-1 parser waiting" -> '"K-1" "parser" "waiting"'
        "stripe billing", match_any=True -> '"stripe" OR "billing"'
    """
    safe = query.strip()
    if not safe:
        return '""'

    raw_tokens = safe.split()
    fts_groups = []
    has_or_group = False

    for token in raw_tokens:
        clean = token.replace('"', '')
        if not clean:
            continue

        # Strip explicit trailing `*` to check conditions on the base token
        has_trailing_wildcard = clean.endswith('*')
        base_token = clean.rstrip('*') if has_trailing_wildcard else clean

        expanded = expand_compound_token(base_token)

        if len(expanded) > 1:
            # Compound token: OR the original with its parts
            parts = ['"' + p + '"' for p in expanded]
            fts_groups.append('(' + ' OR '.join(parts) + ')')
            has_or_group = True
        else:
            # Single token: apply prefix matching for short terms
            # Tokens <= 10 chars that are purely alphabetic are treated as
            # likely abbreviations or partial words (e.g., "consolid" -> consolidation)
            t = expanded[0]
            if len(t) <= 10 and t.isalpha():
                # Short alphabetic token -- prefix match
                fts_groups.append('"' + t + '"*')
            else:
                # Longer or non-alphabetic token -- no prefix match
                # But preserve explicit trailing `*` if user provided it
                if has_trailing_wildcard:
                    fts_groups.append('"' + t + '"*')
                else:
                    fts_groups.append('"' + t + '"')

    if not fts_groups:
        return '""'

    # FTS5 requires explicit AND when combining parenthesized OR-groups
    # with other terms. Implicit AND only works between simple tokens.
    if match_any:
        joiner = ' OR '
    else:
        joiner = ' AND ' if has_or_group else ' '
    return joiner.join(fts_groups)


# ---------------------------------------------------------------------------
# Capture-time field caps -- one derivation shared by the SessionEnd hook
# path (auto_save.py) and the direct-write MCP path (database.py).
# ---------------------------------------------------------------------------

# Ratified capture-time caps (SH-13531). The hook path enforces them in
# auto_save.py; SH-101425 extended them to the direct-write save_session
# path; SH-101877 makes both paths share this one truncation derivation so
# a cut always carries a visible [TRUNCATED] marker.
#
# SH-101938 (ratified divergence): the direct-write path now deliberately
# allows MORE than the hook path. The hook caps defend against unbounded
# machine-generated transcript text with no human in the loop; the direct
# path holds deliberate, bounded, authored content. Do NOT re-unify these
# two pairs, and do NOT change the hook pair without a new ratification.
_MAX_SESSION_SUMMARY_LENGTH = 8000        # hook path (auto_save.py)
_MAX_SESSION_LIST_ITEM_LENGTH = 500       # hook path (auto_save.py)
_MAX_DIRECT_SUMMARY_LENGTH = 15000        # direct save_session path
_MAX_DIRECT_LIST_ITEM_LENGTH = 2000       # direct save_session path


def has_explicit_save_signature(tags_json: str | None) -> bool:
    """True if the stored tags indicate an explicit agent_session_end.py save.

    Explicit saves always carry role:<team> (agent_session_end.py adds it from
    AGENT_SESSION_ROLE). auto_save's own tags -- ['auto-captured'] plus optional
    agent:/run: copied from the launcher environment -- never include a role:
    tag, so role: is the reliable discriminator between a rich explicit save
    and a shallow hook parse (SH-100589).
    """
    if not tags_json:
        return False
    try:
        tags = json.loads(tags_json)
    except Exception:
        return False
    if not isinstance(tags, list):
        return False
    return any(str(t).startswith("role:") for t in tags)


def _truncate_if_needed(value, max_length, field_name):
    """Truncate value to max_length chars, adding a [TRUNCATED] marker.

    The marker is reserved INSIDE the cap (the content slice is shortened
    by len(marker)) so the result never exceeds max_length including the
    marker. Appending the marker after the slice was the SH-13718 overshoot
    bug on the hook path -- do not reintroduce it. Returns the value
    unchanged when it fits or is falsy.

    The cut trims back to the last space (word boundary) so words are never
    split mid-character (SH-101907). A single-word value longer than the
    cap falls back to the raw slice (no space to anchor on).

    If max_length is smaller than the marker itself, reserving space for
    the marker would leave a negative content length and the marker would
    overshoot max_length on its own (SH-102442). In that case skip the
    marker entirely and return a plain slice, which always respects the cap.
    """
    if not value or len(value) <= max_length:
        return value
    marker = f" [TRUNCATED: {field_name} exceeds {max_length} chars]"
    if len(marker) > max_length:
        return value[:max_length]
    max_content_length = max_length - len(marker)
    # Trim to last word boundary so the cut never splits a word.
    space = value.rfind(" ", 0, max_content_length)
    if space > 0:
        max_content_length = space
    return value[:max_content_length] + marker


# ---------------------------------------------------------------------------
# Permission remediation (no SQLite connection -- os.stat + os.chmod only)
# ---------------------------------------------------------------------------

def remediate_permissions(data_dir: str) -> None:
    """Fix permissions on LoreConvo's own data directory.

    Stats the data directory, sessions.db, any -wal/-shm sidecars, and the
    logs. Chmods to 0700 (directory) or 0600 (files) when the current mode is
    wider. Does nothing for a folder LoreConvo did not name: LORECONVO_DB may
    point into a folder that also holds the user's other files.

    Opens no SQLite connection, takes no database lock, and is safe to
    run concurrently with anything including an active writer.
    """
    data_path = Path(data_dir)
    if data_path.name not in (".loreconvo", "loreconvo"):
        return
    files_to_check = [data_path]
    files_to_check += [p for pattern in ("*.log", "*.log.*")
                       for p in data_path.glob(pattern) if not p.is_symlink()]
    db_path = data_path / "sessions.db"
    if db_path.exists():
        files_to_check.append(db_path)
        for sidecar in (str(db_path) + '-shm', str(db_path) + '-wal'):
            sp = Path(sidecar)
            if sp.exists():
                files_to_check.append(sp)

    for path in files_to_check:
        try:
            st = path.stat()
            current_mode = st.st_mode & 0o777
            if path.is_dir():
                target_mode = 0o700
            else:
                target_mode = 0o600
            if current_mode & ~target_mode:
                os.chmod(path, target_mode)
                logger.info(
                    "remediate_permissions: corrected %s from 0%o to 0%o",
                    path, current_mode, target_mode,
                )
        except OSError:
            pass  # best-effort; log at debug if needed


# ---------------------------------------------------------------------------
# Project name normalization (SH-103918)
# ---------------------------------------------------------------------------

# Known non-canonical project names mapped to their canonical form.
# When new variants are discovered, add them here and re-run the migration.
PROJECT_ALIASES: dict[str, str] = {
    "labyrinthanalytics_website": "labyrinth_analytics_website",
}


def normalize_project_name(project: str | None) -> str | None:
    """Normalize a project name to its canonical form.

    Steps: strip -> lowercase -> resolve alias -> collapse runs of
    underscores -> strip leading/trailing underscores.

    Returns None for a None or empty-string input (the (none) bucket),
    since an empty string is semantically the same as None for project
    filtering but creates a separate bucket in GROUP BY queries.
    """
    if project is None:
        return None
    stripped = project.strip()
    if not stripped:
        return None
    lowered = stripped.lower()
    # Resolve known aliases before underscore normalization so the
    # canonical form is always the one stored.
    canonical = PROJECT_ALIASES.get(lowered, lowered)
    # Collapse runs of underscores and strip leading/trailing
    collapsed = re.sub(r'_+', '_', canonical).strip('_')
    return collapsed if collapsed else None


def project_key(project: str | None) -> str | None:
    """The stored form of a project given as a filter or a column value.

    None stays None (no filter). A blank name becomes "", which matches only
    rows without a project: it must never turn a filter off.
    """
    if project is None:
        return None
    return normalize_project_name(project) or ""


def project_from_cwd(cwd: str | None) -> str | None:
    """The project of a working folder, as sessions are stored."""
    return normalize_project_name(os.path.basename(cwd.rstrip("/"))) if cwd else None


def purge_verbatim(conn: sqlite3.Connection, scope_type: str, scope_value=None) -> int:
    """Forensic delete of verbatim text with VACUUM, checkpoint, FTS rebuild.

    Implements SH-106224-F09 purge semantics: for every scope (session, project,
    all), delete chunks + source rows in one BEGIN IMMEDIATE transaction, then
    FTS5 rebuild, wal_checkpoint(TRUNCATE), VACUUM (even for session scope), and
    final wal_checkpoint(TRUNCATE). After a successful purge, deleted text is not
    returned by any LoreConvo query and does not appear as a byte string in the
    live database file or its -wal file.

    Args:
        conn: writable database connection
        scope_type: 'session', 'project', or 'all'
        scope_value: session_id (for 'session'), project name (for 'project'),
                     ignored for 'all'

    Returns:
        Number of chunks deleted

    Raises:
        ValueError: if scope_type or scope_value invalid
        sqlite3.OperationalError: on SQLITE_BUSY (non-zero exit with message)
    """
    # Build WHERE clause for the scope
    if scope_type == 'session':
        if not scope_value:
            raise ValueError("scope_value required for session scope")
        where_chunk = "WHERE session_id = ?"
        where_source = "WHERE session_id = ?"
        params = [scope_value]
    elif scope_type == 'project':
        if not scope_value:
            raise ValueError("scope_value required for project scope")
        where_chunk = "WHERE session_id IN (SELECT id FROM sessions WHERE project = ?)"
        where_source = "WHERE session_id IN (SELECT id FROM sessions WHERE project = ?)"
        params = [scope_value]
    elif scope_type == 'all':
        where_chunk = ""
        where_source = ""
        params = []
    else:
        raise ValueError(f"Invalid scope_type: {scope_type}")

    count_query = f"SELECT count(*) FROM session_chunks {where_chunk}"
    n = conn.execute(count_query, params).fetchone()[0]

    delete_committed = False
    try:
        conn.execute("BEGIN IMMEDIATE")

        # Remember how far the deleted text went before deleting it, so the
        # next hook re-reading the same transcript cannot store it again.
        conn.execute(
            "INSERT INTO session_text_purges (session_id, purged_through, purged_at) "
            "SELECT session_id, MAX(x), strftime('%Y-%m-%dT%H:%M:%SZ', 'now') FROM ("
            f"SELECT session_id, captured_exchange AS x FROM session_sources {where_source} "
            f"UNION ALL SELECT session_id, exchange AS x FROM session_chunks {where_chunk}"
            ") WHERE 1 GROUP BY session_id HAVING MAX(x) >= 0 "
            "ON CONFLICT(session_id) DO UPDATE SET "
            "purged_through = MAX(session_text_purges.purged_through, excluded.purged_through), "
            "purged_at = excluded.purged_at",
            params + params)
        conn.execute(f"DELETE FROM session_chunks {where_chunk}", params)
        conn.execute(f"DELETE FROM session_sources {where_source}", params)

        conn.execute("INSERT INTO session_chunks_fts(session_chunks_fts) VALUES('rebuild')")

        conn.execute("COMMIT")
        delete_committed = True

        result = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if result[0] != 0:
            raise sqlite3.OperationalError("text removed from index; database file not yet compacted, close other LoreConvo clients and re-run the same command")

        conn.execute("VACUUM")

        result = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if result[0] != 0:
            raise sqlite3.OperationalError("text removed from index; database file not yet compacted, close other LoreConvo clients and re-run the same command")

        return n

    except sqlite3.OperationalError as e:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        if "busy" in str(e).lower() or "locked" in str(e).lower():
            if not delete_committed:
                raise sqlite3.OperationalError(
                    "verbatim purge not completed; stored text unchanged, "
                    "close other LoreConvo clients and re-run the same command"
                ) from None
            raise sqlite3.OperationalError("text removed from index; database file not yet compacted, close other LoreConvo clients and re-run the same command") from None
        raise


def session_visibility_clause(
    alias: str = "",
    include_external: bool = False,
    include_expired: bool = False,
) -> str:
    """Return the ' AND ...' SQL fragment that hides non-recallable sessions.

    The default-visibility rule the MCP read tools apply (SH-105345):
      - external-tool sessions are hidden unless include_external is True or
        LORECONVO_EXTERNAL_TOOL_EXCLUSION=0 disables the exclusion globally;
      - sessions whose expires_at is in the past are hidden unless
        include_expired is True.

    alias is the table alias prefix (e.g. "s.") for joined queries. Returns
    "" when nothing is filtered. The fragment takes no bind parameters.
    """
    clause = ""
    exclusion_enabled = (
        os.environ.get("LORECONVO_EXTERNAL_TOOL_EXCLUSION", "1") != "0"
    )
    if exclusion_enabled and not include_external:
        clause += (
            f" AND ({alias}external_tool_session IS NULL "
            f"OR {alias}external_tool_session = 0)"
        )
    if not include_expired:
        clause += (
            f" AND ({alias}expires_at IS NULL "
            f"OR julianday({alias}expires_at) > julianday('now'))"
        )
    return clause


# ---------------------------------------------------------------------------
# Open-question lifecycle bridge (SH-106986 / proposal SH-106030)
# ---------------------------------------------------------------------------
#
# The legacy per-session free-text list (sessions.open_questions) is bridged
# to the memory_items lifecycle rows by a stable identity: external_id =
# "oq:" + sha256(normalize(text)). These helpers are the ONE derivation of
# that identity and of "which of these strings is resolved". They live here,
# not in database.py, because the SessionStart hook (auto_load.py) resolves
# only storage_core and must render the same status every other surface does.

OPEN_QUESTION_EXTERNAL_ID_PREFIX = "oq:"
OPEN_QUESTION_ITEM_TYPE = "open_question"
RESOLVED_QUESTION_STATUSES = ("answered", "wont-answer")
RESOLVED_QUESTION_LABEL = "[resolved] "
QUESTION_STATUS_APPLIED = "applied"
QUESTION_STATUS_UNAVAILABLE = "unavailable"
QUESTION_STATUS_UNAVAILABLE_LINE = "[question status unavailable]"
# memory_items.project is NOT NULL DEFAULT 'unspecified'; a session with no
# project mirrors under the same bucket so the lookup key round-trips.
UNSPECIFIED_PROJECT = "unspecified"
_ZERO_WIDTH_RE = re.compile("[​‌‍⁠﻿]")
_WHITESPACE_RUN_RE = re.compile(r"\s+")
# Keys per IN(...) batch. Well under SQLite's historical 999 bind limit.
QUESTION_STATUS_BATCH = 500


class StatusLookupError(Exception):
    """The memory_items status lookup itself failed (missing table, I/O,
    locked database). Distinct from an empty result on purpose: a renderer
    that cannot look status up must show the full list and SAY so, never
    quietly treat every question as open."""


def normalize_question(text) -> str:
    """Canonical form of a question string for identity purposes.

    NFKC -> strip zero-width characters -> trim -> collapse whitespace ->
    casefold. Nothing else: punctuation and wording changes are deliberately
    DIFFERENT questions (no semantic dedup is claimed).
    """
    if text is None:
        return ""
    value = unicodedata.normalize("NFKC", str(text))
    value = _ZERO_WIDTH_RE.sub("", value)
    value = _WHITESPACE_RUN_RE.sub(" ", value.strip())
    return value.casefold()


def question_key(text):
    """Full 64-hex sha256 of the normalized text, or None when the question
    is empty after normalization (whitespace-only strings get no identity)."""
    normalized = normalize_question(text)
    if not normalized:
        return None
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def question_external_id(text):
    """memory_items.external_id for a question string, or None for a blank."""
    key = question_key(text)
    if key is None:
        return None
    return OPEN_QUESTION_EXTERNAL_ID_PREFIX + key


def question_project(project):
    """The memory_items.project bucket a session's questions mirror into."""
    return project if project else UNSPECIFIED_PROJECT


def question_statuses(conn, keys) -> dict:
    """Batched status lookup: {(project, key): status} for every oq: row
    whose key is in `keys`. Keys with no row are absent from the result.

    Only "oq:"-prefixed external ids are read. Any sqlite error (missing
    memory_items table on a pre-0.8 store, locked database, I/O) is raised
    as StatusLookupError so callers can distinguish "no rows" from "could
    not look".
    """
    unique = sorted({k for k in keys if k})
    found = {}
    if not unique:
        return found
    try:
        for start in range(0, len(unique), QUESTION_STATUS_BATCH):
            chunk = unique[start:start + QUESTION_STATUS_BATCH]
            placeholders = ",".join("?" for _ in chunk)
            rows = conn.execute(
                "SELECT project, external_id, status FROM memory_items "
                "WHERE item_type = ? AND external_id IN (" + placeholders + ")",
                (OPEN_QUESTION_ITEM_TYPE,
                 *[OPEN_QUESTION_EXTERNAL_ID_PREFIX + k for k in chunk]),
            ).fetchall()
            for row in rows:
                ext = row["external_id"] if isinstance(row, sqlite3.Row) else row[1]
                project = row["project"] if isinstance(row, sqlite3.Row) else row[0]
                status = row["status"] if isinstance(row, sqlite3.Row) else row[2]
                found[(project, ext[len(OPEN_QUESTION_EXTERNAL_ID_PREFIX):])] = status
    except sqlite3.Error as exc:
        raise StatusLookupError(str(exc)) from exc
    return found


def question_keys_for(questions) -> list:
    """Keys for a list of question strings, blanks dropped."""
    out = []
    for q in questions or []:
        key = question_key(q)
        if key is not None:
            out.append(key)
    return out


def filter_open_questions(questions, project, statuses, include_resolved=False) -> list:
    """Apply lifecycle status to a session's legacy question list.

    Resolved rows (answered / wont-answer) are omitted; with
    include_resolved they are kept with the "[resolved] " label. A string
    with no row (or no key, i.e. blank) is treated as open and shown
    unchanged -- fail-visible, never hides an unknown question.
    """
    bucket = question_project(project)
    out = []
    for q in questions or []:
        key = question_key(q)
        status = statuses.get((bucket, key)) if key is not None else None
        if status in RESOLVED_QUESTION_STATUSES:
            if include_resolved:
                out.append(RESOLVED_QUESTION_LABEL + q)
            continue
        out.append(q)
    return out
