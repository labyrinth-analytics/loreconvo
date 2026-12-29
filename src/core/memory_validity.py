"""Decision validity: epoch-based decision identity and supersede (SH-108208).

Proposal SH-107294 (trust layer), Part 1 "decision mirror and decision identity
(epochs)". One module owns every rule; the database writer and the recall hook
import these functions and never re-implement them.

Identity is per (project, normalized text, EPOCH). An epoch is one continuous
period in which a decision was in force. A decision string from session S joins
the LATEST epoch row of its hash when that row is open or S.start_date <=
end(latest); otherwise it opens epoch latest+1. That is what lets
A -> B -> A be recorded without a cycle (A1 -> B -> A2).
"""
import hashlib
import json
import logging
import re
import sqlite3
import unicodedata
import uuid
from datetime import datetime, timezone
from typing import Optional

from .secret_redaction import redact_secrets
from .storage_core import StatusLookupError, question_project
from .timeutil import parse_iso_utc

logger = logging.getLogger(__name__)

DECISION_PREFIX = "dec:"
DECISION_ITEM_TYPE = "decision"
SUPERSEDE_CHAIN_DEPTH_CAP = 20
DECISION_VALIDITY_UNAVAILABLE_LINE = "[decision validity unavailable]"
_WS = re.compile(r"\s+")


# -- pure rules ---------------------------------------------------------------

def normalize_decision(text) -> Optional[str]:
    """NFKC + whitespace collapse + strip; case is PRESERVED. None if blank."""
    if text is None:
        return None
    out = _WS.sub(" ", unicodedata.normalize("NFKC", str(text))).strip()
    return out or None


def decision_hash(text) -> Optional[str]:
    """FULL 64-hex sha256 of the normalized text, or None for a blank."""
    norm = normalize_decision(text)
    if norm is None:
        return None
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def decision_external_id(text, epoch: int) -> Optional[str]:
    """The ONLY derivation of a mirrored decision's external_id."""
    if not isinstance(epoch, int) or isinstance(epoch, bool) or epoch < 1:
        raise ValueError("epoch must be a positive integer")
    h = decision_hash(text)
    if h is None:
        return None
    return "%s%s:%d" % (DECISION_PREFIX, h, epoch)


def parse_utc(value) -> datetime:
    """Strict ISO-8601 -> aware UTC datetime. Naive values are rejected."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("timestamp must be a non-empty ISO-8601 string")
    dt = parse_iso_utc(value.strip())
    if dt.tzinfo is None:
        raise ValueError("timestamp must carry a timezone (use Z or +00:00)")
    return dt.astimezone(timezone.utc)


def parse_session_start(value) -> datetime:
    """A session's start_date -> aware UTC datetime. No timezone means local.

    save_session accepts any ISO 8601 start_date, including a bare date, so a
    strict parse here would drop that session's decisions from tracking
    (SH-109616). The machine's CURRENT offset is used, as
    SessionDatabase._migrate_normalize_start_date_utc does when it rewrites a
    date with a time on the next open, so that session does not move. A bare
    date stays as stored and is read as midnight in the offset of the moment.
    Dates typed for validity windows stay strict: see parse_utc.
    """
    if not isinstance(value, str) or not value.strip():
        raise ValueError("start_date must be a non-empty ISO-8601 string")
    dt = parse_iso_utc(value.strip())
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return dt.astimezone(timezone.utc)


def validate_validity_window(valid_from, valid_until):
    """Check the ordering invariant valid_from <= valid_until for one memory item.

    THIS is the single writer-side check for the ordering invariant. The DB-level
    CHECK from proposal SH-107294 is infeasible because SQLite ADD COLUMN cannot add
    a cross-column CHECK; the triggers in database.py are a backstop only. Every
    writer of valid_from/valid_until (including the SH-108211 update_memory_item /
    save_memory_item validity params) MUST call this function before writing.

    Each argument may be None or an empty string (treated as None). A non-None value
    is parsed with parse_utc, so format errors raise ValueError. Equality is allowed.
    Returns (valid_from_or_None, valid_until_or_None) unchanged otherwise.
    """
    lo = valid_from if valid_from else None
    hi = valid_until if valid_until else None
    lo_dt = parse_utc(lo) if lo is not None else None
    hi_dt = parse_utc(hi) if hi is not None else None
    if lo_dt is not None and hi_dt is not None and lo_dt > hi_dt:
        raise ValueError("valid_from must be <= valid_until")
    return (lo, hi)


def item_end(status, closed_at, valid_until) -> Optional[datetime]:
    """end(row): the earlier of closed_at (if retired) and valid_until; else None."""
    ends = []
    if status == "retired" and closed_at:
        ends.append(parse_utc(closed_at))
    if valid_until:
        ends.append(parse_utc(valid_until))
    return min(ends) if ends else None


def decision_epoch_for(epochs, start_date) -> Optional[int]:
    """Epoch covering a session: the earliest k with end(k) NULL or S <= end(k).

    `epochs` is an iterable of (epoch, end_datetime_or_None). Returns None when
    no epoch covers the session (it predates nothing and postdates every
    closed epoch -- the writer would open a new epoch for it).
    """
    s = parse_session_start(start_date) if isinstance(start_date, str) else start_date
    for epoch, end in sorted(epochs, key=lambda e: e[0]):
        if end is None or s <= end:
            return epoch
    return None


def is_hidden(status, superseded_by, valid_until, now=None) -> bool:
    """The one hide rule for recall: superseded (retired + link) or expired."""
    if status == "retired" and superseded_by:
        return True
    if valid_until:
        now = now or datetime.now(timezone.utc)
        return parse_utc(valid_until) < now
    return False


# -- storage helpers ----------------------------------------------------------

def _epoch_suffix(external_id: str, h: str) -> Optional[int]:
    suffix = external_id[len(DECISION_PREFIX) + len(h) + 1:]
    if suffix.isascii() and suffix.isdigit() and int(suffix) > 0:
        return int(suffix)
    return None


def epoch_rows(conn, project: str, h: str) -> list:
    """All epoch rows of one hash: [(epoch, row)] ascending. Bad suffixes are
    skipped and logged, never treated as an epoch."""
    lo = "%s%s:" % (DECISION_PREFIX, h)
    hi = "%s%s;" % (DECISION_PREFIX, h)  # ';' is the char after ':'
    rows = conn.execute(
        """SELECT id, external_id, status, closed_at, valid_until, superseded_by
           FROM memory_items
           WHERE project = ? AND external_id >= ? AND external_id < ?""",
        (project, lo, hi),
    ).fetchall()
    out = []
    for row in rows:
        epoch = _epoch_suffix(row["external_id"], h)
        if epoch is None:
            logger.warning("decision row %s has an unparseable epoch suffix; skipped", row["id"])
            continue
        out.append((epoch, row))
    out.sort(key=lambda e: e[0])
    return out


def mirror_session_decisions(conn, session_id: str, now: str) -> int:
    """Mirror a session's decisions into memory_items under epoch identity.

    Caller owns the transaction (BEGIN IMMEDIATE). Returns rows created. The
    session JSON is never edited. Re-saving an OLD session (start_date <=
    end(latest)) never opens a new epoch, so a backfill/import cannot
    resurrect a superseded decision.
    """
    sess = conn.execute(
        "SELECT project, start_date, decisions FROM sessions WHERE id = ?", (session_id,)
    ).fetchone()
    if sess is None:
        return 0
    try:
        decisions = json.loads(sess["decisions"]) if sess["decisions"] else []
    except ValueError:
        return 0
    project = question_project(sess["project"])
    start = parse_session_start(sess["start_date"])
    created = 0
    seen = set()
    for text in decisions or []:
        h = decision_hash(text)
        if h is None or h in seen:
            continue
        seen.add(h)
        existing = epoch_rows(conn, project, h)
        if not existing:
            epoch = 1
        else:
            latest_epoch, latest = existing[-1]
            end = item_end(latest["status"], latest["closed_at"], latest["valid_until"])
            if end is None or start <= end:
                continue
            epoch = latest_epoch + 1
        # Identity hashes the raw normalized text; only the STORED text is redacted.
        norm, _ = redact_secrets(normalize_decision(text))
        conn.execute(
            """INSERT INTO memory_items
               (id, item_type, session_id, project, tags, metadata, title,
                body, status, external_id, created_at, updated_at)
               VALUES (?, 'decision', ?, ?, '[]', ?, ?, ?, 'active', ?, ?, ?)
               ON CONFLICT(project, external_id) DO NOTHING""",
            (str(uuid.uuid4()), session_id, project,
             json.dumps({"origin": "decision-mirror", "epoch": epoch}),
             norm[:200], norm, decision_external_id(text, epoch), now, now),
        )
        created += conn.execute("SELECT changes()").fetchone()[0]
    return created


def validate_supersede(conn, old_id: str, new_id: str) -> Optional[dict]:
    """None if `old_id` may be superseded by `new_id`, else an error dict.

    Call inside the caller's BEGIN IMMEDIATE so no second writer can interleave
    between this acyclicity check and the write.
    """
    err = {"ok": False, "code": "invalid_supersede",
           "message": "The supersede target is missing, in another project, the item itself, or would close a cycle."}
    if old_id == new_id:
        return err
    old = conn.execute("SELECT project FROM memory_items WHERE id = ?", (old_id,)).fetchone()
    new = conn.execute("SELECT project FROM memory_items WHERE id = ?", (new_id,)).fetchone()
    if old is None or new is None or old["project"] != new["project"]:
        return err
    cursor, seen = new_id, set()
    for _ in range(SUPERSEDE_CHAIN_DEPTH_CAP * 50):
        if cursor == old_id:
            return err
        if cursor in seen:
            return None  # pre-existing loop elsewhere; not ours to extend
        seen.add(cursor)
        nxt = conn.execute(
            "SELECT superseded_by FROM memory_items WHERE id = ?", (cursor,)
        ).fetchone()
        if nxt is None or not nxt["superseded_by"]:
            return None
        cursor = nxt["superseded_by"]
    return err  # chain longer than any sane bound: refuse rather than guess


def superseded_head(conn, item_id) -> Optional[str]:
    """Follow superseded_by links from `item_id` to the chain head.

    Returns the head id, or None when the first target row is missing (a
    dangling link is NOT superseded: fail-visible). Depth capped, cycle safe.
    """
    row = conn.execute(
        "SELECT superseded_by FROM memory_items WHERE id = ?", (item_id,)
    ).fetchone()
    if row is None or not row["superseded_by"]:
        return None
    target = row["superseded_by"]
    if conn.execute("SELECT 1 FROM memory_items WHERE id = ?", (target,)).fetchone() is None:
        return None
    seen = {item_id}
    head = target
    for _ in range(SUPERSEDE_CHAIN_DEPTH_CAP):
        if head in seen:
            break
        seen.add(head)
        nxt = conn.execute(
            "SELECT superseded_by FROM memory_items WHERE id = ?", (head,)
        ).fetchone()
        if nxt is None or not nxt["superseded_by"]:
            break
        nxt_id = nxt["superseded_by"]
        if conn.execute("SELECT 1 FROM memory_items WHERE id = ?", (nxt_id,)).fetchone() is None:
            break
        head = nxt_id
    return head


def decision_label(row, now=None) -> Optional[str]:
    """The one label rule: None means visible; a string means hidden + label."""
    head = row.get("superseded_head")
    if row.get("status") == "retired" and head and is_hidden(
            row.get("status"), head, None, now):
        return "[superseded by %s]" % head
    valid_until = row.get("valid_until")
    if valid_until:
        now = now or datetime.now(timezone.utc)
        until = parse_utc(valid_until)
        if until < now:
            return "[expired %s]" % until.strftime("%Y-%m-%d")
    return None


def render_decisions(session_id, decisions, statuses, include_hidden, now=None) -> list:
    """Apply decision_label to each decision string of one session."""
    out = []
    for text in decisions or []:
        row = statuses.get((session_id, text))
        label = decision_label(row, now) if row is not None else None
        if label is None:
            out.append(text)
        elif include_hidden:
            out.append("%s %s" % (label, text))
    return out


def newer_epoch_conflict(conn, row) -> Optional[dict]:
    """Error dict when `row` is a mirrored decision with a newer epoch present."""
    ext = row["external_id"] if row["external_id"] else None
    if not ext or not ext.startswith(DECISION_PREFIX):
        return None
    m = re.fullmatch(r"dec:([0-9a-f]{64}):(\d+)", ext)
    if m is None:
        return None
    h, n = m.group(1), int(m.group(2))
    rows = epoch_rows(conn, row["project"], h)
    if not rows or rows[-1][0] <= n:
        return None
    active = rows[-1][1]["id"]
    return {"ok": False, "code": "newer_epoch_exists",
            "message": "A newer epoch of this decision exists; update that row instead.",
            "active_id": active}


def decision_statuses_for(conn, sessions) -> dict:
    """Batched lookup: {(session_id, decision_text): row} for mirrored decisions.

    Each session decision maps to the epoch row covering the session's
    start_date (decision_epoch_for), so pre-supersede sessions see A1 and
    post-re-decision sessions see A2. A decision with no row is absent (shown,
    as today). Raises StatusLookupError when the lookup cannot run.
    """
    out = {}
    cache = {}
    try:
        for s in sessions:
            if not s.decisions:
                continue
            project = question_project(s.project)
            for text in s.decisions:
                h = decision_hash(text)
                if h is None:
                    continue
                key = (project, h)
                if key not in cache:
                    cache[key] = epoch_rows(conn, project, h)
                rows = cache[key]
                if not rows:
                    continue
                epoch = decision_epoch_for(
                    [(e, item_end(r["status"], r["closed_at"], r["valid_until"])) for e, r in rows],
                    s.start_date)
                if epoch is None:
                    # Session postdates every closed epoch and is not yet mirrored:
                    # absent from `out`, so the decision is shown (fail-open).
                    continue
                chosen = dict(next(r for e, r in rows if e == epoch))
                chosen["superseded_head"] = superseded_head(conn, chosen["id"])
                out[(s.id, text)] = chosen
    except (sqlite3.Error, ValueError) as exc:
        raise StatusLookupError(str(exc)) from exc
    return out
