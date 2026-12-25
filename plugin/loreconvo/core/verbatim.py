"""Verbatim conversation capture for LoreConvo (SH-106224).

Stdlib only, and no imports from the loreconvo package: hooks load this
module by file path (hooks/scripts/_bootstrap.py::resolve_verbatim).
Callers pass in the redaction function. The tables are created by
storage_core.ensure_verbatim_schema; there is no DDL in this file.
"""

import inspect
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import time
import urllib.parse
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

CONFIG_KEY = "verbatim_capture"
ENV_VAR = "LORECONVO_VERBATIM_CAPTURE"
_ENV_TRUE = {"1", "true", "on", "yes"}


def verbatim_capture_enabled(db_dir, environ=None):
    """Return True when verbatim text may be stored.

    Order: the environment variable wins when set to a non-empty value
    (only 1/true/on/yes mean on; anything else is off). Otherwise the
    `verbatim_capture` key in config.json next to the database. Default on.
    A config file that cannot be read as a JSON object, or a key that is not
    a JSON boolean, resolves to off, so a broken file never stores more than
    the user chose.
    """
    env = os.environ if environ is None else environ
    raw = env.get(ENV_VAR)
    if raw is not None and raw.strip() != "":
        return raw.strip().lower() in _ENV_TRUE
    path = Path(db_dir) / "config.json"
    if not path.exists():
        return True
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(cfg, dict):
        return False
    if CONFIG_KEY not in cfg:
        return True
    return cfg[CONFIG_KEY] is True


MAX_CHUNK_CHARS = 2000
# seq = exchange * SEQ_STRIDE + piece, so one exchange holds at most
# SEQ_STRIDE - 1 pieces.
SEQ_STRIDE = 1000
_REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.DOTALL)
# User-role records the harness writes on the user's behalf: slash-command
# echoes and their output, shell-mode input/output, background-task
# notifications and persisted tool output. They are tool output, not the
# user's words, and are never stored (SH-106804).
_MACHINE_USER_PREFIXES = (
    "<command-name>", "<command-message>", "<command-args>",
    "<local-command-stdout>", "<local-command-stderr>", "<local-command-caveat>",
    "<bash-input>", "<bash-stdout>", "<bash-stderr>",
    "<task-notification>", "<persisted-output>",
)


def _text_of(content):
    """Text blocks only. Tool calls, tool results and thinking are dropped."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n\n".join(
            block["text"] for block in content
            if isinstance(block, dict) and block.get("type") == "text"
            and isinstance(block.get("text"), str) and block["text"])
    return ""


def read_claude_code_exchanges(transcript_path, extra_roots=()):
    """Return one string per exchange from a Claude Code JSONL transcript.

    An exchange is a user message and the assistant text that follows it.
    Unreadable files and malformed lines yield nothing rather than raising.
    """
    exchanges = []
    try:
        with open_authorized_transcript(transcript_path, extra_roots=extra_roots) as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(rec, dict):
                    continue
                if (rec.get("isMeta") or rec.get("isSidechain")
                        or rec.get("isCompactSummary")):
                    continue
                rtype = rec.get("type")
                if rtype not in ("user", "assistant"):
                    continue
                msg = rec.get("message")
                if not isinstance(msg, dict):
                    continue
                text = _REMINDER_RE.sub("", _text_of(msg.get("content"))).strip()
                if not text:
                    continue
                if rtype == "user" and text.startswith(_MACHINE_USER_PREFIXES):
                    continue
                if rtype == "user":
                    exchanges.append([text, []])
                elif exchanges:
                    exchanges[-1][1].append(text)
                else:
                    exchanges.append(["", [text]])
    except OSError:
        return []
    return _format_exchanges(exchanges)


def _format_exchanges(pairs):
    """Format [user_text, [reply, ...]] pairs as one string per exchange."""
    out = []
    for user_text, replies in pairs:
        parts = []
        if user_text:
            parts.append("User: " + user_text)
        if replies:
            parts.append("Assistant: " + "\n\n".join(replies))
        out.append("\n\n".join(parts))
    return out


def chunk_exchange(text, max_chars=MAX_CHUNK_CHARS):
    """Split one exchange into pieces of at most max_chars, on paragraphs."""
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]
    pieces = []
    current = ""
    for para in text.split("\n\n"):
        while len(para) > max_chars:
            if current:
                pieces.append(current)
                current = ""
            pieces.append(para[:max_chars])
            para = para[max_chars:]
        candidate = para if not current else current + "\n\n" + para
        if len(candidate) <= max_chars:
            current = candidate
        else:
            pieces.append(current)
            current = para
    if current:
        pieces.append(current)
    limit = SEQ_STRIDE - 1
    if len(pieces) > limit:
        # Keep the seq layout intact, but say what was dropped instead of
        # losing the tail silently (SH-106804).
        kept = pieces[:limit - 1]
        dropped = len(text) - sum(len(p) for p in kept)
        kept.append("[truncated: %d characters not stored]" % dropped)
        return kept
    return pieces


def _jsonl_stem(path):
    """Transcript file stem for a *.jsonl path."""
    return os.path.basename(path)[:-len(".jsonl")]


class FormatDrift(Exception):
    """A vendor container no longer parses (not merely unknown fields)."""

    def __init__(self, reason="format_drift", detail=""):
        super().__init__("%s: %s" % (reason, detail) if detail else reason)
        self.reason = reason


class SnapshotError(Exception):
    """A snapshot could not be taken. reason is one of the closed set:
    path_not_allowed, too_large, snapshot_unstable, snapshot_corrupt, timeout.
    """

    def __init__(self, reason, detail=""):
        super().__init__("%s: %s" % (reason, detail) if detail else reason)
        self.reason = reason


ANTIGRAVITY_MAX_BYTES = 256 * 1024 * 1024
_ANTIGRAVITY_SIDECARS = ("-wal", "-shm")
_ANTIGRAVITY_ORDER_COLUMNS = ("step_index", "step_order", "id")
_ANTIGRAVITY_STEM_RE = re.compile(r"([A-Za-z0-9][A-Za-z0-9_-]*)\.db")
# FIXME(SH-108609 T4): the step_type -> role mapping is EMPTY until the T4
# spike confirms which step_type is user text and which is model text. With
# an empty mapping the reader returns [] and never guesses. Filling
# 'roles' ({step_type: 'user' | 'model'}) is the single switch that turns
# the antigravity reader on (see SURFACES).
ANTIGRAVITY_STEP_ROLES = {"version": 1, "roles": {}}

_PB_MAX_DEPTH = 8
_PB_MAX_FIELDS = 100000
_PB_MAX_VARINT_BYTES = 10
_PB_MAX_TOTAL_BYTES = 64 * 1024 * 1024


class _PbBudget:
    def __init__(self):
        self.fields = 0
        self.total = 0


def _pb_varint(buf, pos):
    result = 0
    shift = 0
    for i in range(_PB_MAX_VARINT_BYTES):
        if pos + i >= len(buf):
            raise FormatDrift("protobuf_framing", "truncated varint")
        byte = buf[pos + i]
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos + i + 1
        shift += 7
    raise FormatDrift("protobuf_framing", "varint longer than 10 bytes")


def _pb_walk(buf, budget, depth):
    if depth > _PB_MAX_DEPTH:
        raise FormatDrift("protobuf_nesting", "nesting deeper than 8")
    budget.total += len(buf)
    if budget.total > _PB_MAX_TOTAL_BYTES:
        raise FormatDrift("protobuf_limit", "decoded bytes cap")
    out = []
    pos = 0
    end = len(buf)
    while pos < end:
        budget.fields += 1
        if budget.fields > _PB_MAX_FIELDS:
            raise FormatDrift("protobuf_limit", "field count cap")
        tag, pos = _pb_varint(buf, pos)
        number, wire = tag >> 3, tag & 7
        if number == 0:
            raise FormatDrift("protobuf_framing", "field number 0")
        if wire == 0:
            value, pos = _pb_varint(buf, pos)
        elif wire == 1 or wire == 5:
            size = 8 if wire == 1 else 4
            if size > end - pos:
                raise FormatDrift("protobuf_framing", "truncated fixed field")
            value = bytes(buf[pos:pos + size])
            pos += size
        elif wire == 2:
            size, pos = _pb_varint(buf, pos)
            if size > end - pos:
                raise FormatDrift("protobuf_framing", "length exceeds remaining bytes")
            value = bytes(buf[pos:pos + size])
            pos += size
        elif wire in (3, 4):
            raise FormatDrift("protobuf_group", "group wire types are not accepted")
        else:
            raise FormatDrift("protobuf_framing", "invalid wire type %d" % wire)
        out.append((number, wire, value))
    return out


def decode_protobuf(buf):
    """Walk one protobuf message: list of (field_number, wire_type, value).

    Length-delimited values stay bytes. Any violation of the bounds (nesting
    8, 100,000 fields, 10-byte varints, declared length within the remaining
    bytes, no group wire types, 64 MB cumulative) raises FormatDrift.
    """
    return _pb_walk(bytes(buf), _PbBudget(), 0)


def _pb_text(value):
    """value decoded as text, or None when it does not look like text."""
    if not value:
        return None
    try:
        text = value.decode("utf-8")
    except UnicodeDecodeError:
        return None
    for ch in text:
        if ord(ch) < 0x20 and ch not in "\n\r\t":
            return None
    return text if text.strip() else None


def _pb_strings(buf, budget, depth):
    """UTF-8 text fields in order, descending into nested messages.

    A length-delimited value that reads as text is text; otherwise it is
    tried as a nested message, and skipped if it does not parse as one.
    Limit violations (nesting, counts, bytes) always propagate.
    """
    strings = []
    for _number, wire, value in _pb_walk(buf, budget, depth):
        if wire != 2:
            continue
        text = _pb_text(value)
        if text is not None:
            strings.append(text)
            continue
        try:
            strings.extend(_pb_strings(value, budget, depth + 1))
        except FormatDrift as exc:
            if exc.reason != "protobuf_framing":
                raise
    return strings


def _antigravity_identity(path):
    st = os.lstat(path)
    return st.st_dev, st.st_ino


def _is_busy(exc):
    code = getattr(exc, "sqlite_errorcode", None)
    if code is not None:
        return (code & 0xFF) in (5, 6)
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


def _is_corrupt(exc):
    code = getattr(exc, "sqlite_errorcode", None)
    if code is not None and (code & 0xFF) in (11, 26):
        return True
    msg = str(exc).lower()
    return "malformed" in msg or "not a database" in msg


@contextmanager
def snapshot_antigravity_db(path, extra_roots=()):
    """Yield a sqlite3 connection on a private, coherent copy of an
    Antigravity conversation database (SH-108609 T5).

    The copy is made by SQLite's own backup (one step, one read lock), never
    by copying .db and -wal as separate files. The temp dir is removed on exit.
    Raises SnapshotError(reason) for every refusal.
    """
    try:
        resolved, _root, authorized = _transcript_target(path, extra_roots)
    except (OSError, RuntimeError, ValueError) as exc:
        raise SnapshotError("path_not_allowed", str(exc))
    expected = (authorized.st_dev, authorized.st_ino)
    total = authorized.st_size
    uid = os.geteuid()
    for suffix in _ANTIGRAVITY_SIDECARS:
        try:
            side = os.lstat(str(resolved) + suffix)
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise SnapshotError("path_not_allowed", str(exc))
        if not stat.S_ISREG(side.st_mode) or side.st_uid != uid:
            raise SnapshotError("path_not_allowed", "sidecar %s is not allowed" % suffix)
        if suffix == "-wal":
            total += side.st_size
    if total > ANTIGRAVITY_MAX_BYTES:
        raise SnapshotError("too_large", "%d bytes" % total)

    tmpdir = tempfile.mkdtemp(prefix="loreconvo_ag_")
    dst = None
    try:
        os.chmod(tmpdir, 0o700)
        dst_path = os.path.join(tmpdir, "snapshot.db")
        quoted = urllib.parse.quote(str(resolved))
        for attempt in (0, 1):
            src = None
            dst = None
            try:
                src = sqlite3.connect(f"file:{quoted}?mode=ro", uri=True, timeout=1)
                try:
                    now = _antigravity_identity(resolved)
                except OSError as exc:
                    raise SnapshotError("path_not_allowed", str(exc))
                if now != expected:
                    raise SnapshotError("path_not_allowed", "identity changed")
                dst = sqlite3.connect(dst_path)
                # The copy holds conversation text: overwrite freed pages.
                dst.execute("PRAGMA secure_delete=ON")
                src.backup(dst, pages=-1)
                break
            except sqlite3.Error as exc:
                if dst is not None:
                    dst.close()
                    dst = None
                if _is_corrupt(exc):
                    raise SnapshotError("snapshot_corrupt", str(exc))
                if _is_busy(exc):
                    if attempt == 0:
                        time.sleep(0.2)
                        continue
                    raise SnapshotError("snapshot_unstable", str(exc))
                raise SnapshotError("snapshot_unstable", str(exc))
            finally:
                if src is not None:
                    src.close()
        yield dst
    finally:
        if dst is not None:
            dst.close()
        shutil.rmtree(tmpdir, ignore_errors=True)


def read_antigravity_exchanges(path, extra_roots=(), deadline=None, step_roles=None):
    """Return one string per exchange from an Antigravity conversation db.

    step_roles maps step_type -> 'user' | 'model'; the default is the
    versioned ANTIGRAVITY_STEP_ROLES['roles']. With no mapping nothing is
    guessed and the result is [] (no_text). deadline is a time.monotonic()
    value; passing it raises SnapshotError('timeout').
    """
    roles = ANTIGRAVITY_STEP_ROLES["roles"] if step_roles is None else step_roles
    if not roles:
        return []
    with snapshot_antigravity_db(path, extra_roots=extra_roots) as conn:
        try:
            cols = {row[1] for row in conn.execute("PRAGMA table_info(steps)")}
            order = next((c for c in _ANTIGRAVITY_ORDER_COLUMNS if c in cols), None)
            if "step_type" not in cols or "payload" not in cols or order is None:
                raise FormatDrift("steps_schema", "steps table or columns missing")
            rows = conn.execute(
                "SELECT step_type, payload FROM steps ORDER BY %s" % order)
            pairs = []
            for step_type, payload in rows:
                if deadline is not None and time.monotonic() > deadline:
                    raise SnapshotError("timeout")
                role = roles.get(step_type)
                if role not in ("user", "model") or not isinstance(payload, (bytes, bytearray)):
                    continue
                text = "\n".join(_pb_strings(bytes(payload), _PbBudget(), 0)).strip()
                if not text:
                    continue
                if role == "user":
                    pairs.append([text, []])
                elif pairs:
                    pairs[-1][1].append(text)
                else:
                    pairs.append(["", [text]])
        except sqlite3.DatabaseError as exc:
            if _is_corrupt(exc):
                raise SnapshotError("snapshot_corrupt", str(exc))
            raise
    return _format_exchanges(pairs)


def _antigravity_stem(path):
    """Conversation id for a <id>.db file, or None when the name is not strict."""
    m = _ANTIGRAVITY_STEM_RE.fullmatch(os.path.basename(path))
    return m.group(1) if m else None


CODEX_MAX_BYTES = 256 * 1024 * 1024
CODEX_MAX_LINE_BYTES = 4 * 1024 * 1024
_CODEX_DRIFT_MIN_LINES = 20
_CODEX_DRIFT_RATIO = 0.9
_CODEX_INJECTED_PREFIXES = (
    "# AGENTS.md instructions", "<environment_context>", "<user_instructions>")
_CODEX_BLOCK_TYPE = {"user": "input_text", "assistant": "output_text"}
_CODEX_STEM_RE = re.compile(
    r"rollout-\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}-(.+)\.jsonl")


class TranscriptTooLarge(FormatDrift):
    """A transcript exceeded the scan cap; nothing is stored."""

    def __init__(self, detail=""):
        super().__init__("too_large", detail)


class IdMismatch(FormatDrift):
    """The id inside a transcript is not the id it was looked up by."""

    def __init__(self, detail=""):
        super().__init__("id_mismatch", detail)


def _codex_stem(path):
    """Thread id of a rollout-<ts>-<id>.jsonl file, or None."""
    m = _CODEX_STEM_RE.fullmatch(os.path.basename(path))
    return m.group(1) if m else None


def _codex_texts(payload):
    """Text of a message payload for its role, or None when not wanted."""
    if payload.get("type") != "message":
        return None, None
    role = payload.get("role")
    block_type = _CODEX_BLOCK_TYPE.get(role)
    content = payload.get("content")
    if block_type is None or not isinstance(content, list):
        return None, None
    text = "\n\n".join(
        b["text"] for b in content
        if isinstance(b, dict) and b.get("type") == block_type
        and isinstance(b.get("text"), str) and b["text"])
    return role, text.strip()


def read_codex_exchanges(path, extra_roots=(), expected_id=None):
    """Return one string per exchange from a Codex rollout JSONL file.

    Streams line by line. The first record must be a session_meta with
    payload.id (and equal to expected_id when given). Raises FormatDrift,
    IdMismatch or TranscriptTooLarge; all carry a closed reason string.
    """
    pairs = []
    scanned = 0
    total = 0
    invalid = 0
    seen_meta = False
    with open_authorized_transcript(path, extra_roots=extra_roots) as fh:
        while True:
            limit = CODEX_MAX_LINE_BYTES
            line = fh.readline(limit + 1)
            if not line:
                break
            scanned += len(line.encode("utf-8", "replace"))
            if scanned > CODEX_MAX_BYTES:
                raise TranscriptTooLarge("%d bytes scanned" % scanned)
            if len(line) > limit and not line.endswith("\n"):
                # Over-long line: drain it without keeping it, then skip.
                while True:
                    rest = fh.readline(limit)
                    if not rest:
                        break
                    scanned += len(rest.encode("utf-8", "replace"))
                    if scanned > CODEX_MAX_BYTES:
                        raise TranscriptTooLarge("%d bytes scanned" % scanned)
                    if rest.endswith("\n"):
                        break
                if not seen_meta:
                    raise FormatDrift("format_drift", "no session_meta first")
                continue
            if not line.endswith("\n"):
                break  # partial final line is ignored
            line = line.strip()
            if not line:
                continue
            total += 1
            try:
                rec = json.loads(line)
            except ValueError:
                rec = None
                invalid += 1
            if not seen_meta:
                payload = rec.get("payload") if isinstance(rec, dict) else None
                if (not isinstance(rec, dict) or rec.get("type") != "session_meta"
                        or not isinstance(payload, dict)
                        or not isinstance(payload.get("id"), str)
                        or not payload["id"]):
                    raise FormatDrift("format_drift", "no session_meta first")
                if expected_id is not None and payload["id"] != expected_id:
                    raise IdMismatch("session_meta id differs from lookup id")
                seen_meta = True
                continue
            if not isinstance(rec, dict) or rec.get("type") != "response_item":
                continue
            payload = rec.get("payload")
            if not isinstance(payload, dict):
                continue
            role, text = _codex_texts(payload)
            if not text:
                continue
            if role == "user":
                if text.startswith(_CODEX_INJECTED_PREFIXES):
                    continue
                pairs.append([text, []])
            elif pairs:
                pairs[-1][1].append(text)
            else:
                pairs.append(["", [text]])
    if not seen_meta:
        raise FormatDrift("format_drift", "no session_meta first")
    if total > _CODEX_DRIFT_MIN_LINES and invalid / total > _CODEX_DRIFT_RATIO:
        raise FormatDrift("format_drift", "mostly invalid JSON")
    return _format_exchanges(pairs)


@dataclass(frozen=True)
class TranscriptSurface:
    """The one description of a tool surface (SH-108609).

    id_env_var: environment variable carrying the tool's own session id.
    root: directory scanned by backfill (None until a reader exists).
    glob: pattern under root for transcript files.
    allowed_root: root authorized for reads when it differs from root.
    id_glob: pattern under root containing '{id}' that names exactly one
        transcript for an external session id (None: no exact lookup).
    reader: callable(path, extra_roots=()) -> list of exchange strings.
    trigger: how text arrives: 'hook' or 'backfill'.
    stem_of: callable(path) -> the id a transcript file is named by.
    """
    name: str
    id_env_var: object
    root: object
    glob: object
    reader: object
    trigger: str
    stem_of: object = _jsonl_stem
    allowed_root: object = None
    id_glob: object = None


# Cowork sessions keep a Claude Code format transcript on the host
# (spec Appendix A), so they share the reader. claude_code is authorized
# under ~/.claude but backfilled from ~/.claude/projects.
SURFACES = MappingProxyType({
    "claude_code": TranscriptSurface(
        "claude_code", None, "~/.claude/projects", "*/*.jsonl",
        read_claude_code_exchanges, "hook", allowed_root="~/.claude"),
    "cowork": TranscriptSurface(
        "cowork", None,
        "~/Library/Application Support/Claude/local-agent-mode-sessions",
        "*/*/local_*/.claude/projects/*/*.jsonl",
        read_claude_code_exchanges, "hook"),
    "codex": TranscriptSurface(
        "codex", "CODEX_THREAD_ID", "~/.codex/sessions",
        "*/*/*/rollout-*.jsonl", read_codex_exchanges, "hook",
        stem_of=_codex_stem, id_glob="*/*/*/rollout-*-{id}.jsonl"),
    "cursor": TranscriptSurface(
        "cursor", "CURSOR_CONVERSATION_ID", None, None, None, "hook"),
    "hermes": TranscriptSurface(
        "hermes", "HERMES_SESSION_ID", None, None, None, "hook"),
    # The reader stays off until ANTIGRAVITY_STEP_ROLES['roles'] is filled in.
    "antigravity": TranscriptSurface(
        "antigravity", None, "~/.gemini/antigravity/conversations", "{id}.db",
        read_antigravity_exchanges if ANTIGRAVITY_STEP_ROLES["roles"] else None,
        "backfill", stem_of=_antigravity_stem),
})


# surface -> reader. A plain dict: tests monkeypatch.setitem on it.
READERS = {s.name: s.reader for s in SURFACES.values() if s.reader is not None}


def _allowed_roots_from_registry():
    roots = []
    for s in SURFACES.values():
        root = s.allowed_root or s.root
        if root is not None and root not in roots:
            roots.append(root)
    return tuple(roots)


# Directories a transcript may be read from. Keep in step with the roots
# auto_save._is_valid_transcript_path accepted before SH-106224; the Cowork
# root is the one addition (spec Appendix A). Tests monkeypatch this global.
ALLOWED_TRANSCRIPT_ROOTS = _allowed_roots_from_registry()


def allowed_roots():
    """Current authorized transcript roots (reads the module global)."""
    return ALLOWED_TRANSCRIPT_ROOTS


def _transcript_target(path, extra_roots=()):
    """Resolve an allowed regular file and remember the authorized identity."""
    if not path:
        raise PermissionError("transcript path is not allowed")
    resolved = Path(path).resolve(strict=True)
    for root in tuple(ALLOWED_TRANSCRIPT_ROOTS) + tuple(extra_roots):
        try:
            root = Path(os.path.expanduser(root)).resolve(strict=True)
            resolved.relative_to(root)
        except (ValueError, OSError, RuntimeError):
            continue
        identity = resolved.stat(follow_symlinks=False)
        if stat.S_ISREG(identity.st_mode):
            return resolved, root, identity
        break
    raise PermissionError("transcript path is not an allowed regular file")


def is_allowed_transcript_path(path, extra_roots=()):
    """True for an existing regular file inside an approved transcript root.

    This predicate is only a dispatch hint. Content readers must use
    open_authorized_transcript to retain the validated identity through open.
    """
    try:
        _transcript_target(path, extra_roots)
        return True
    except (OSError, RuntimeError, ValueError):
        return False


def _has_descriptor_walk():
    """True where the no-follow directory-descriptor walk is available.

    Windows has no O_DIRECTORY, O_NOFOLLOW or dir_fd support (SH-106812).
    """
    return (hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW")
            and hasattr(os, "O_NONBLOCK") and os.open in os.supports_dir_fd)


@contextmanager
def _open_transcript_without_dir_fd(path, resolved, expected, encoding, errors):
    """Fallback for platforms without the descriptor walk (Windows).

    Opens the authorized path read-only, then requires the opened file to be
    the same regular file that was authorized and the caller's path to still
    resolve to it. A path swapped between authorization and open is refused.
    Weaker than the POSIX walk only in that the check follows the open rather
    than preventing it.
    """
    fd = os.open(resolved, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    try:
        opened = os.fstat(fd)
        if (not stat.S_ISREG(opened.st_mode)
                or (opened.st_dev, opened.st_ino) != (expected.st_dev, expected.st_ino)
                or Path(path).resolve(strict=True) != resolved):
            raise PermissionError("transcript identity changed")
        stream = os.fdopen(fd, "r", encoding=encoding, errors=errors)
    except BaseException:
        os.close(fd)
        raise
    with stream:
        yield stream


@contextmanager
def open_authorized_transcript(path, extra_roots=(), encoding="utf-8", errors="replace"):
    """Open an authorized regular transcript read-only, without a path reopen.

    Directory descriptors anchor the walk beneath the approved root. No-follow
    opens reject replacement symlinks, and stat/fstat equality rejects replaced
    files before a text stream can read any bytes.
    """
    resolved, root, expected = _transcript_target(path, extra_roots)
    parts = resolved.relative_to(root).parts
    if not _has_descriptor_walk():
        with _open_transcript_without_dir_fd(
                path, resolved, expected, encoding, errors) as stream:
            yield stream
        return
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        root_identity = root.stat(follow_symlinks=False)
        parent_fd = os.open(root, directory_flags)
        stack.callback(os.close, parent_fd)
        opened_root = os.fstat(parent_fd)
        if (opened_root.st_dev, opened_root.st_ino) != (root_identity.st_dev, root_identity.st_ino):
            raise PermissionError("transcript root changed")
        for part in parts[:-1]:
            parent_fd = os.open(part, directory_flags, dir_fd=parent_fd)
            stack.callback(os.close, parent_fd)
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
        stack.callback(os.close, fd)
        opened = os.fstat(fd)
        if (not stat.S_ISREG(opened.st_mode)
                or (opened.st_dev, opened.st_ino) != (expected.st_dev, expected.st_ino)
                or Path(path).resolve(strict=True) != resolved):
            raise PermissionError("transcript identity changed")
        current = resolved.stat(follow_symlinks=False)
        if (current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino):
            raise PermissionError("transcript identity changed")
        stream = stack.enter_context(os.fdopen(
            fd, "r", encoding=encoding, errors=errors, closefd=False))
        yield stream


def record_source(conn, session_id, surface, external_session_id=None,
                  id_source=None, transcript_path=None):
    """Create or update the link between a session and its origin.

    A value already recorded is kept when the new call passes None.
    """
    conn.execute(
        """INSERT INTO session_sources
               (session_id, surface, external_session_id, id_source,
                transcript_path, updated_at)
           VALUES (?, ?, ?, ?, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
           ON CONFLICT(session_id, surface) DO UPDATE SET
               external_session_id = COALESCE(excluded.external_session_id,
                                              session_sources.external_session_id),
               id_source = COALESCE(excluded.id_source, session_sources.id_source),
               transcript_path = COALESCE(excluded.transcript_path,
                                          session_sources.transcript_path),
               updated_at = excluded.updated_at""",
        (session_id, surface, external_session_id, id_source, transcript_path))


def store_exchanges(conn, session_id, surface, exchanges, redact, source="hook"):
    """Store exchanges as chunks. Safe to call repeatedly for one session.

    The last exchange captured earlier is replaced, because a hook can fire
    while the assistant is still replying; newer exchanges are appended. A
    transcript shorter than what is stored changes nothing. Returns the
    number of chunks written. The source record must already exist.
    """
    row = conn.execute(
        "SELECT captured_exchange FROM session_sources "
        "WHERE session_id = ? AND surface = ?", (session_id, surface)).fetchone()
    captured = row[0] if row else -1
    purged = conn.execute(
        "SELECT purged_through FROM session_text_purges WHERE session_id = ?",
        (session_id,)).fetchone()
    # Exchanges the user deleted are never stored again (SH-106804).
    floor = purged[0] + 1 if purged else 0
    last = len(exchanges) - 1
    start = max(captured, floor, 0)
    if last < 0 or last < captured or last < start:
        return 0
    rows = []
    for idx in range(start, len(exchanges)):
        # Redact the WHOLE exchange before chunking, so a secret that spans a
        # chunk boundary is still one string when the patterns run (SH-106224-F30).
        # Fail closed: an exception or non-string return propagates before the
        # write transaction opens, so nothing is stored and captured_exchange
        # does not advance.
        clean_exchange = redact(exchanges[idx])
        if not isinstance(clean_exchange, str):
            raise TypeError("redaction returned a non-string")
        for piece_no, piece in enumerate(chunk_exchange(clean_exchange)):
            rows.append((session_id, idx * SEQ_STRIDE + piece_no, idx,
                         piece, len(piece), source))
    conn.execute("SAVEPOINT verbatim_store")
    try:
        conn.execute(
            "DELETE FROM session_chunks WHERE session_id = ? AND exchange >= ?",
            (session_id, start))
        conn.executemany(
            "INSERT INTO session_chunks "
            "(session_id, seq, exchange, text, char_count, source) "
            "VALUES (?, ?, ?, ?, ?, ?)", rows)
        conn.execute(
            "UPDATE session_sources SET captured_exchange = ?, "
            "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') "
            "WHERE session_id = ? AND surface = ?", (last, session_id, surface))
        conn.execute("RELEASE verbatim_store")
    except Exception:
        conn.execute("ROLLBACK TO verbatim_store")
        conn.execute("RELEASE verbatim_store")
        raise
    return len(rows)


def capture_transcript(conn, session_id, transcript_path, redact, db_dir,
                       surface="claude_code", external_session_id=None,
                       id_source=None, source="hook", environ=None,
                       extra_roots=()):
    """Record a session's source and, when allowed, store its text.

    The source record is written even when capture is off: it holds no
    conversation text and is what makes a later backfill possible.
    """
    record_source(conn, session_id, surface,
                  external_session_id=external_session_id,
                  id_source=id_source, transcript_path=transcript_path)
    if not verbatim_capture_enabled(db_dir, environ=environ):
        return {"stored": 0, "reason": "disabled"}
    reader = READERS.get(surface)
    if reader is None:
        return {"stored": 0, "reason": "no_reader"}
    if not is_allowed_transcript_path(transcript_path, extra_roots=extra_roots):
        return {"stored": 0, "reason": "path_not_allowed"}
    try:
        exchanges = reader(transcript_path, extra_roots=extra_roots)
    except (FormatDrift, SnapshotError) as exc:
        return {"stored": 0, "reason": exc.reason}
    if not exchanges:
        return {"stored": 0, "reason": "no_text"}
    stored = store_exchanges(conn, session_id, surface, exchanges, redact,
                             source=source)
    return {"stored": stored, "reason": "ok"}


REJECT_LOG_NAME = "verbatim_rejects.jsonl"
REJECT_LOG_MAX_BYTES = 1024 * 1024
_EXTERNAL_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,256}")


def write_reject(db_dir, surface, session_id, reason, records_seen=None,
                 vendor_version=None):
    """Append one reject line. Metadata only, never conversation text.

    Rotates at 1 MB to <name>.1 (one prior file kept). Every failure is
    swallowed: a log problem must never affect a save.
    """
    try:
        path = Path(db_dir) / REJECT_LOG_NAME
        try:
            if path.stat().st_size >= REJECT_LOG_MAX_BYTES:
                os.replace(path, str(path) + ".1")
        except OSError:
            pass
        line = json.dumps({
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "surface": surface, "session_id": session_id, "reason": reason,
            "records_seen": records_seen, "vendor_version": vendor_version,
        }, sort_keys=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


def capture_for_external(conn, session_id, surface, external_session_id, redact,
                         db_dir, surfaces=None, budget_s=5.0):
    """Store a tool's transcript text for a session saved with an external id.

    Finds the transcript by exact id only (TranscriptSurface.id_glob).
    Returns {"stored": int, "reason": str | None}; reason is None on success.
    Never raises. Every refusal except 'disabled' writes one reject-log line.
    """
    reason = "error"
    try:
        if not verbatim_capture_enabled(db_dir):
            return {"stored": 0, "reason": "disabled"}
        outcome = _capture_for_external(
            conn, session_id, surface, external_session_id, redact, db_dir,
            SURFACES if surfaces is None else surfaces, budget_s)
        if isinstance(outcome, int):
            return {"stored": outcome, "reason": None}
        reason = outcome
    except (FormatDrift, SnapshotError) as exc:
        reason = exc.reason
    except Exception:
        reason = "error"
    write_reject(db_dir, surface, session_id, reason)
    return {"stored": 0, "reason": reason}


def _capture_for_external(conn, session_id, surface, external_session_id,
                          redact, db_dir, surfaces, budget_s):
    """Return the stored count (int) or a reason string."""
    import glob as _glob
    deadline = time.monotonic() + budget_s
    if (not isinstance(external_session_id, str)
            or not _EXTERNAL_ID_RE.fullmatch(external_session_id)):
        return "bad_id"
    entry = surfaces.get(surface)
    if (entry is None or entry.reader is None or not entry.id_glob
            or entry.root is None or "{id}" not in entry.id_glob):
        return "no_reader"
    root = os.path.expanduser(entry.root)
    pattern = os.path.join(root, entry.id_glob.replace("{id}", external_session_id))
    matches = sorted(set(_glob.glob(pattern)))
    if not matches:
        return "not_found"
    if len(matches) > 1:
        return "ambiguous_id"
    path = matches[0]
    try:
        _transcript_target(path, extra_roots=(root,))
        if hasattr(os, "geteuid") and os.stat(path).st_uid != os.geteuid():
            return "path_not_allowed"
    except (OSError, RuntimeError, ValueError):
        return "path_not_allowed"
    if "expected_id" in inspect.signature(entry.reader).parameters:
        exchanges = entry.reader(path, extra_roots=(root,),
                                 expected_id=external_session_id)
    else:
        exchanges = entry.reader(path, extra_roots=(root,))
    if time.monotonic() > deadline:
        return "timeout"
    if not exchanges:
        return "no_text"
    return store_exchanges(conn, session_id, surface, exchanges, redact,
                           source="save")


_SNIPPET_MATCH_START = "\x01"
_SNIPPET_MATCH_END = "\x02"
_FTS_SNIPPET_MAX_TOKENS = 64


def search_chunks(conn, fts_query, limit, passages_per_session=3,
                  session_filter_sql="", session_filter_params=(),
                  snippet_tokens=48, max_chars=300):
    """Keyword search over stored text, grouped by session, best first.

    fts_query is an already-sanitized FTS5 MATCH expression. Each result is
    {"session_id", "rank", "passages"}; rank is the session's best BM25
    score (more negative is better) and passages are snippets around the
    match, at most passages_per_session each. Passages are windows of
    snippet_tokens tokens (default 48) trimmed to max_chars characters
    (default 300) around the match. FTS5 snippet() accepts at most 64
    tokens, so a larger snippet_tokens selects the full chunk text and
    builds the window in Python (_window_passage). All three size
    parameters must be positive ints (ValueError otherwise). Passages are
    trimmed around the match, identical adjacent passages are
    de-duplicated, and rows are ordered by FTS rank with seq as the
    tie-break (SH-106569).

    session_filter_sql is an optional ' AND ...' fragment over the sessions
    table aliased s. It is applied inside the query, before the row limit,
    so filtered-out sessions cannot crowd out matching ones (SH-106804).
    """
    for name, value in (("passages_per_session", passages_per_session),
                        ("snippet_tokens", snippet_tokens),
                        ("max_chars", max_chars)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError("%s must be a positive int" % name)
    if snippet_tokens <= _FTS_SNIPPET_MAX_TOKENS:
        passage_sql = ("snippet(session_chunks_fts, 0, ?, ?, ' ... ', %d)"
                       % snippet_tokens)
    else:
        passage_sql = "highlight(session_chunks_fts, 0, ?, ?)"
    filter_clause = ""
    if session_filter_sql:
        filter_clause = (" AND c.session_id IN (SELECT s.id FROM sessions s "
                         "WHERE 1=1" + session_filter_sql + ")")
    rows = conn.execute(
        """SELECT c.session_id AS session_id,
                  bm25(session_chunks_fts) AS rank,
                  c.seq AS seq,
                  """ + passage_sql + """ AS passage
           FROM session_chunks_fts
           JOIN session_chunks c ON c.id = session_chunks_fts.rowid
           WHERE session_chunks_fts MATCH ?""" + filter_clause + """
           ORDER BY rank, c.seq
           LIMIT ?""", (_SNIPPET_MATCH_START, _SNIPPET_MATCH_END, fts_query,
                        *session_filter_params,
                        max(int(limit), 1) * 10)).fetchall()
    grouped = {}
    order = []
    for row in rows:
        sid = row["session_id"]
        if sid not in grouped:
            grouped[sid] = {"session_id": sid, "rank": row["rank"], "passages": []}
            order.append(sid)
        if len(grouped[sid]["passages"]) < passages_per_session:
            text = row["passage"]
            if snippet_tokens > _FTS_SNIPPET_MAX_TOKENS:
                text = _window_passage(text, snippet_tokens)
            passage = _trim_passage(text, max_chars)
            # De-duplicate adjacent identical passages (SH-106569).
            existing = grouped[sid]["passages"]
            if not existing or existing[-1] != passage:
                existing.append(passage)
    return [grouped[sid] for sid in order[:limit]]


def _window_passage(text, tokens):
    """Window of `tokens` whitespace tokens around the first marked match.

    The match is roughly centred and the window is clipped to the chunk
    ends; ' ... ' is added on a side that was cut. Markers are kept.
    """
    words = text.split()
    if len(words) <= tokens:
        return text
    hit = 0
    for i, word in enumerate(words):
        if _SNIPPET_MATCH_START in word:
            hit = i
            break
    start = max(0, min(hit - tokens // 2, len(words) - tokens))
    end = start + tokens
    out = " ".join(words[start:end])
    if start > 0:
        out = "... " + out
    if end < len(words):
        out = out + " ..."
    return out


def _trim_passage(passage, max_chars=300):
    """Trim around the first FTS-owned match and remove its internal markers."""
    match_start = passage.find(_SNIPPET_MATCH_START)
    marker_length = len(_SNIPPET_MATCH_START)
    match_end = passage.find(_SNIPPET_MATCH_END, match_start + marker_length)
    clean = passage.replace(_SNIPPET_MATCH_START, "").replace(_SNIPPET_MATCH_END, "")
    if len(clean) <= max_chars:
        return clean
    start = 0
    if match_start >= 0 and match_end > match_start:
        # The start marker is not part of the visible matched span.
        center = (match_start + match_end - marker_length) // 2
        start = max(0, min(center - max_chars // 2, len(clean) - max_chars))
    return clean[start:start + max_chars]


# Environment variables through which a harness exposes its own session id
# to commands the agent runs (tested 2026-11-14, spec Appendix A). First
# match wins. Codex also sets CODEX_SESSION_ID, the root conversation; the
# thread id is recorded because it names the transcript of whoever saved.
_EXTERNAL_ID_VARS = tuple(
    (s.name, s.id_env_var) for s in SURFACES.values() if s.id_env_var)


# Surfaces an external session id may belong to: every registry surface.
EXTERNAL_SURFACES = tuple(sorted(SURFACES))
MAX_EXTERNAL_ID_CHARS = 256


def describe_surfaces():
    """Surface-list text for the save_session docstring, from SURFACES."""
    env = ", ".join("%s (%s)" % (s.id_env_var, s.name.capitalize())
                    for s in SURFACES.values() if s.id_env_var)
    names = sorted(SURFACES)
    quoted = ", ".join("'%s'" % n for n in names[:-1]) + " or '%s'" % names[-1]
    return ("Read it from your environment when present: %s. "
            "Omit it if none is set.\n"
            "Valid external_surface values: %s." % (env, quoted))


def detect_external_session(environ=None):
    """Return (surface, external_session_id, id_source) or None."""
    env = os.environ if environ is None else environ
    for surface, name in _EXTERNAL_ID_VARS:
        value = (env.get(name) or "").strip()
        if value:
            return surface, value, "env:" + name
    return None


# Printed after every delete, on every surface (SH-106804).
DELETE_NOTE = ("Deleted text is not stored again by later captures. "
               "Run 'verbatim backfill --apply' to restore it from a "
               "surviving transcript.")


def format_status(status):
    return [
        "Verbatim capture: %s" % ("on" if status["enabled"] else "off"),
        "Sessions with stored text: %d" % status["sessions_with_text"],
        "Chunks: %d (%d characters)" % (status["chunks"], status["chars"]),
    ]


def format_backfill(report):
    lines = [
        "Sessions: %d" % report["sessions_total"],
        "  already have text: %d" % report["already_filled"],
        "  can be filled: %d (about %d KB of text)"
        % (report["fillable"], report["estimated_chars"] // 1024),
        "  no transcript known: %d" % report["no_source"],
        "  transcript no longer on disk: %d" % report["no_transcript"],
        "  from a tool with no reader yet: %d" % report["no_reader"],
    ]
    if report["applied"]:
        lines.append("[OK] Filled %d session(s), %d chunk(s)."
                     % (report["filled"], report["chunks_written"]))
    else:
        lines.append("Dry run. Nothing was written. Re-run with --apply to store the text.")
    return lines


def delete_chunks(conn, session_id=None, project=None):
    """Delete verbatim chunks from the database via forensic purge.

    Implements SH-106224-F09 purge semantics: for every scope (session, project,
    all), deletes chunks + source rows in one BEGIN IMMEDIATE transaction, then
    FTS5 rebuild, wal_checkpoint(TRUNCATE), VACUUM, and final wal_checkpoint.

    Args:
        conn: writable database connection
        session_id: optional session ID to delete chunks for (scope='session')
        project: optional project name to delete chunks for (scope='project')

    If neither session_id nor project is provided, all chunks are deleted
    (scope='all').

    Returns:
        Number of chunks deleted
    """
    from . import storage_core

    if session_id is not None:
        return storage_core.purge_verbatim(conn, 'session', session_id)
    elif project is not None:
        return storage_core.purge_verbatim(conn, 'project', project)
    else:
        return storage_core.purge_verbatim(conn, 'all', None)
