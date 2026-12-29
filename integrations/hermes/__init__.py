"""
LoreConvo memory provider for Hermes Agent.

Wraps LoreConvo's SessionDatabase directly — no MCP, no stdio.
Same schema and tools as LoreConvo elsewhere. By default each Hermes profile
gets its own store at <hermes_home>/loreconvo/sessions.db. Set
LORECONVO_HERMES_SHARED_STORE=1 to share ~/.loreconvo/sessions.db with Claude
Code and other LoreConvo clients. LORECONVO_DB, when set, always wins.
The Pro key is read through Hermes's secret scope when available.

Activate with: hermes memory setup  (select "loreconvo")
Or:             memory.provider: loreconvo  in config.yaml
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

logger = logging.getLogger(__name__)

# Fixed upper limit (seconds) shutdown() waits for in-flight saves in total.
_SHUTDOWN_SAVE_TIMEOUT_S = 5.0

# Tool names where the generic DB-dispatch fallback would miss because the
# Hermes tool name differs from the SessionDatabase method name. Each target
# method is a pure pass-through used by the matching MCP tool in server.py
# (SH-104903/SH-104905).
TOOL_NAME_ALIASES: Dict[str, str] = {
    "consolidate_memories": "consolidate_memories_payload",
    "graph_session_map": "build_graph_map_payload",
    "vault_suggest": "get_suggestions",
    "import_sessions": "import_export_file",
    "rebuild_index": "rebuild_lance_index",
    "get_related_sessions": "related_sessions_payload",
    "get_context": "get_context_for",  # SH-105360
    "save_memory": "save_memory_item",  # SH-105360
    # SH-109543: the method each MCP tool returns directly. Dispatch reaches
    # only methods named here, so a tool with the same name is listed too.
    "update_session": "update_session_payload",
    "configure_agent_context": "configure_agent_context_payload",
    "link_sessions": "link_sessions_payload",
    "create_project": "create_project_payload",
    "get_skill_history": "skill_history_payload",
    "get_retrieval_health": "retrieval_health_payload",
    "rebuild_index_status": "rebuild_index_status",
    "get_anti_patterns": "get_anti_patterns",
    "query_memory_items": "query_memory_items",
    "transition_memory_item": "transition_memory_item",
    "update_memory_item": "update_memory_item",
}

# Tools with no Hermes-native dispatch path. Disclosed, not silent: the
# business logic lives only in server.py (async config writes, multi-branch
# fan-out search with trust-framing) and duplicating it here would be a
# single-source-of-truth violation. Available via MCP/CLI. (SH-104903)
# The correcting-dream tools live in core/correcting_dream.py, not on
# SessionDatabase, so dispatch cannot reach them yet (SH-109542).
# delete_session is refused on purpose: it is permanent, and the dispatch
# hardening (SH-105349) names it as unsafe to reach from the model.
MCP_ONLY_TOOLS = {
    "inject_agent_context", "configure_tools", "delete_session",
    "run_correcting_dream", "list_dream_proposals", "resolve_dream_proposal",
}

# Options Hermes does not offer (SH-109548), by tool. get_tool_schemas() removes
# them and handle_tool_call() refuses them, so none is ever dropped silently.
# - output_path: the provider does not write files the model names; data is inline.
# - summarize: sends text out with the process-wide summarizer key, but one
#   Hermes process can serve several profiles.
# - external_*: reads another tool's transcripts from the user's home, which is
#   not limited to the active profile.
# - lore_session_id(s): alias for a Claude Desktop bridge that drops session_id.
#   Hermes needs no alias: its memory manager passes a tool's session_id through
#   unchanged and gives its own session id to initialize() (checked on v1.1.1).
_ALIAS = {"lore_session_id"}
HIDDEN_PARAMS: Dict[str, set] = {
    "export_sessions": {"output_path"},
    "export_for_anthropic": {"output_path", "lore_session_ids"},
    "save_session": {"summarize", "external_session_id", "external_surface"} | _ALIAS,
    **{tool: _ALIAS for tool in (
        "get_session", "tag_session", "get_related_sessions", "graph_session_map",
        "inspect_sessions", "set_session_expiry", "get_docs_for_session",
        "session_link_doc", "tag_as_anti_pattern", "untag_anti_pattern",
        "pin_session", "save_memory_item", "update_session", "create_project")},
}


def _hide_params(schema: Dict[str, Any]) -> Dict[str, Any]:
    """Copy *schema* without its HIDDEN_PARAMS, in both parameters and description."""
    hidden = HIDDEN_PARAMS.get(schema.get("name", ""), set())
    if not hidden:
        return schema
    names = "|".join(sorted(hidden))
    prose, args_header, args_doc = schema["description"].partition("\nArgs:\n")
    # Drop whole sentences that mention a hidden option, then its Args entry
    # (the "    name: ..." line plus its deeper-indented continuation lines).
    prose = re.sub(r"(?:(?<=\. )|(?<=\.\n)|(?<=\n\n))[^.]*\b(?:%s)\b[^.]*\.\s?" % names, "", prose)
    args_doc = re.sub(r"(?m)^    (?:%s):.*\n?(?:^ {5,}.*\n?)*" % names, "", args_doc)
    args_doc = re.sub(r"(?m)^.*\b(?:%s)\b.*\n?" % names, "", args_doc)
    params = dict(schema["parameters"])
    params["properties"] = {k: v for k, v in params["properties"].items() if k not in hidden}
    return {**schema, "description": prose + args_header + args_doc, "parameters": params}


# SH-105363: Hermes-native tools share one flat namespace with Hermes core
# and every other installed plugin. Memory-manager injection silently drops
# any tool whose name already exists in the agent's tool surface
# (memory_manager_tools.py:inject_memory_provider_tools, line 101). Generic
# names like get_stats / get_tier / get_project risk silent collisions. Every
# Hermes-exposed tool name is therefore prefixed with loreconvo_ at exposure
# time (get_tool_schemas) and stripped before dispatch (handle_tool_call).
# MCP tool names in server.py are unchanged -- the prefix is Hermes-only.
TOOL_NAME_PREFIX = "loreconvo_"

# -- LoreConvo imports (pip-installed package or source-tree fallback) --------

def _import_loreconvo(module: str):
    """Import a loreconvo core submodule from the installed package."""
    import importlib
    return importlib.import_module(f"loreconvo.core.{module}")

def _python_type(spec: Dict[str, Any]) -> Any:
    """The Python type of a JSON schema entry, as the MCP server declares it."""
    if "anyOf" in spec:
        return Union[tuple(_python_type(branch) for branch in spec["anyOf"])]
    if spec.get("type") == "array":
        return List[_python_type(spec.get("items", {}))]
    return {"string": str, "boolean": bool, "integer": int, "null": None,
            "object": Dict[str, Any]}.get(spec.get("type"), Any)


def _convert_args(schema: Dict[str, Any], args: Dict[str, Any]) -> Optional[str]:
    """Read each option as the type its schema declares, or return error text.

    Models send lists, numbers and booleans as text. The MCP server parses and
    checks them before a tool runs; Hermes passes them through, so a text list
    was stored one character at a time and "0" counted as true (SH-109543).
    JSON text is parsed first, then pydantic checks it, as in MCP. Edits *args* in place:
    the release gate watches that object to see which options a tool reads,
    and a copy would hide them.
    """
    from pydantic import TypeAdapter, ValidationError

    missing = [n for n in schema["parameters"].get("required", []) if n not in args]
    if missing:
        return f"Missing required option: {', '.join(missing)}. Nothing was changed."
    converted = {}
    for name, value in args.items():
        spec = schema["parameters"]["properties"][name]
        kinds = [b.get("type") for b in [spec, *spec.get("anyOf", [])]]
        if isinstance(value, str) and "string" in kinds:
            # Text stays as sent, except the word null on an optional option.
            if "null" in kinds and value.strip() == "null":
                value = None
        elif isinstance(value, str):
            try:
                parsed = json.loads(value)
            except (ValueError, RecursionError):
                parsed = value
            if parsed is None or isinstance(parsed, (list, dict)):
                value = parsed
        try:
            converted[name] = TypeAdapter(_python_type(spec)).validate_python(value)
        except ValidationError as exc:
            return f"{name}: {exc.errors()[0]['msg']}. Nothing was changed."
    for name, value in converted.items():
        args[name] = value
    return None


# What Hermes's sanitize_context() removes from recalled text. Removing it can
# join the text on both sides into a working tag that ends Hermes's memory
# block, so prefetch() leaves nothing for it to remove.
def _defuse_host_fence(text: str) -> str:
    """Rewrite Hermes's own memory-block markup inside recalled text."""
    text = re.sub(r"memory-context", "memory context", text, flags=re.IGNORECASE)
    return re.sub(r"\[(?=System note:)", "(", text, flags=re.IGNORECASE)


def _framed(value: Any) -> Any:
    """Wrap recalled text in the same untrusted-data boundary as the MCP tools."""
    return _import_loreconvo("trust_framing").frame_recalled(value)


def _framed_result(tool_name: str, result: Any) -> str:
    """JSON reply for *tool_name* with its stored-text fields framed, as MCP does."""
    result = _import_loreconvo("trust_framing").frame_result(tool_name, result)
    return json.dumps(result, default=str)


def _resolve_db_path(hermes_home: Any = None) -> Optional[Path]:
    """Pick the DB path. None means default discovery (LORECONVO_DB / shared)."""
    if os.environ.get("LORECONVO_DB"):
        return None
    if os.environ.get("LORECONVO_HERMES_SHARED_STORE", "").strip().lower() in ("1", "true"):
        return None
    home = hermes_home or os.environ.get("HERMES_HOME") or (Path.home() / ".hermes")
    return Path(home) / "loreconvo" / "sessions.db"


def _read_pro_key() -> str:
    """Read this profile's Pro key via Hermes secret scope; "" if there is none.

    No os.environ fallback: one process can serve several profiles, and every
    supported Hermes (>=0.21.0) ships agent.secret_scope.
    """
    import importlib
    try:
        scope = importlib.import_module("agent.secret_scope")
        getter = scope.get_secret
    except (ImportError, AttributeError):
        return ""
    try:
        value = getter("LORECONVO_PRO")
    except Exception:
        return ""
    return value if isinstance(value, str) and value else ""


def _make_config(db_path: Optional[Path], key: str) -> Any:
    """Build a Config whose is_pro depends only on this profile's key.

    Validates without persisting. license.is_pro_licensed() is not used: it
    saves the key to the shared ~/.loreconvo/license.json and falls back to
    that file and os.environ, which would unlock Pro for other profiles.
    """
    base = _import_loreconvo("config").Config

    class _HermesConfig(base):  # type: ignore
        @property
        def is_pro(self) -> bool:
            if not key:
                return False
            license_mod = _import_loreconvo("license")
            try:
                license_mod.validate_license_key(key)
            except license_mod.LicenseError:
                return False
            return True

    return _HermesConfig(db_path=str(db_path) if db_path else "")


# -- Hermes imports (only available inside Hermes runtime) -------------------
try:
    from agent.memory_provider import MemoryProvider, RecallStatus
    _HERMES_AVAILABLE = True
except ImportError:
    MemoryProvider = object  # type: ignore
    RecallStatus = None  # type: ignore
    _HERMES_AVAILABLE = False


# -- Provider -----------------------------------------------------------------

class LoreConvoMemoryProvider(MemoryProvider):  # type: ignore
    """Hermes memory provider backed by LoreConvo's SQLite session store."""

    name = "loreconvo"

    def __init__(self) -> None:
        self._session_id: str = ""
        self._project: str = ""
        self._db: Any = None
        self._last_prefetch_count: int = 0
        self._initialized: bool = False
        self._is_primary: bool = True
        self._pending_saves: List[threading.Thread] = []
        self._pending_lock = threading.Lock()

    # -- Core lifecycle -------------------------------------------------------

    def is_available(self) -> bool:
        """True if the loreconvo package is installed and the DB directory is writable."""
        if not _HERMES_AVAILABLE:
            return False
        try:
            import loreconvo  # noqa: F401
        except ImportError:
            logger.warning("is_available: loreconvo import failed")
            return False
        try:
            db_dir = Path.home() / ".loreconvo"
            if db_dir.exists():
                return os.access(db_dir, os.W_OK)
            return os.access(db_dir.parent, os.W_OK)
        except Exception:
            logger.warning("is_available: path check failed", exc_info=True)
            return False

    def unavailable_reason(self) -> str:
        if not _HERMES_AVAILABLE:
            return "Not running inside Hermes Agent"
        try:
            import loreconvo  # noqa: F401
        except ImportError:
            return "loreconvo package not installed (pip install loreconvo)"
        return ""

    def initialize(self, session_id: str, **kwargs: Any) -> None:
        """Open the LoreConvo database and set up session tracking."""
        SessionDatabase = _import_loreconvo("database").SessionDatabase

        self._session_id = session_id
        self._project = os.environ.get("LORECONVO_HERMES_PROJECT", "hermes")
        agent_context = kwargs.get("agent_context", "primary")
        self._is_primary = agent_context not in ("cron", "flush", "subagent")
        try:
            db_path = _resolve_db_path(kwargs.get("hermes_home"))
            config = _make_config(db_path, _read_pro_key())
            self._db = SessionDatabase(config=config)
            logger.info("LoreConvo store: %s", config.db_path)
            self._initialized = True
            logger.info(
                "LoreConvo memory provider initialized (session=%s, project=%s, primary=%s)",
                session_id[:8] if session_id else "?", self._project, self._is_primary,
            )
        except Exception as exc:
            logger.warning("LoreConvo DB open failed: %s — provider will be inert", exc)
            self._initialized = False

    def shutdown(self) -> None:
        """Wait (bounded) for in-flight saves, then close the database connection."""
        with self._pending_lock:
            pending = list(self._pending_saves)
            self._pending_saves.clear()
        deadline = time.monotonic() + _SHUTDOWN_SAVE_TIMEOUT_S
        for t in pending:
            t.join(max(0.0, deadline - time.monotonic()))
        if any(t.is_alive() for t in pending):
            logger.warning(
                "LoreConvo save did not finish within %.1fs at shutdown and may be lost",
                _SHUTDOWN_SAVE_TIMEOUT_S,
            )
        if self._db is not None:
            try:
                self._db.close()
            except Exception:
                pass
            self._db = None
        self._initialized = False

    # -- System prompt --------------------------------------------------------

    def system_prompt_block(self) -> str:
        note = _import_loreconvo("trust_framing").RECALLED_TEXT_NOTE
        if not self._is_primary:
            return note  # cron and subagent sessions are offered the tools too
        return (
            "LoreConvo session memory is active. Past sessions across Claude surfaces "
            "(Code, Cowork, Chat) are searchable. Use loreconvo_search_sessions to find "
            "prior work, loreconvo_get_context_for to recall project context, and "
            "loreconvo_save_memory_item to persist decisions, questions, or artifacts. "
            + note
        )

    # -- Recall / prefetch ----------------------------------------------------

    def prefetch(self, query: str, *, session_id: str = "") -> str:
        """Return formatted context from past LoreConvo sessions relevant to the query."""
        if not self._initialized or not self._db or not self._is_primary:
            return ""
        if not query.strip():
            return ""

        try:
            results = self._db.get_context_for(
                topic=query,
                max_results=3,
                include_passages=False,
            )
            # get_context_for returns List[SearchResult]
            if not results:
                self._last_prefetch_count = 0
                return ""
            # SH-106986: resolved questions are hidden in the recall block.
            self._db.apply_question_status([sr.session for sr in results])
            # SH-108211: superseded/expired decisions are hidden from recall.
            self._db.apply_decision_status([sr.session for sr in results], include_resolved=False)

            # Build a compact recall block from SearchResult objects
            lines: List[str] = []
            session_count = 0
            decisions_seen: set = set()

            for sr in results:
                session = sr.session
                session_count += 1
                title = getattr(session, "title", "")
                summary = (getattr(session, "summary", "") or "")[:300]
                decisions = getattr(session, "decisions", []) or []
                questions = getattr(session, "open_questions", []) or []

                if summary:
                    lines.append(f"- {title}: {summary}")

                for d in decisions:
                    if d not in decisions_seen and len(decisions_seen) < 8:
                        decisions_seen.add(d)
                        lines.append(f"  [decision] {d}")

                for q in questions[:3]:
                    lines.append(f"  [open question] {q}")

            self._last_prefetch_count = session_count
            if not lines:
                return ""
            recalled = _defuse_host_fence("\n".join(lines[:19]))  # with the heading, 20
            return "[LoreConvo recall]\n" + _framed(recalled)
        except Exception as exc:
            logger.debug("LoreConvo prefetch failed: %s", exc)
            self._last_prefetch_count = 0
            return ""

    def recall_status(self) -> Optional[RecallStatus]:
        if not RecallStatus:
            return None
        if self._last_prefetch_count > 0:
            return RecallStatus(
                provider_label="loreconvo",
                count=self._last_prefetch_count,
                glyph="\U0001f4be",
            )
        return None

    # -- Turn persistence -----------------------------------------------------

    def sync_turn(
        self,
        user_content: str,
        assistant_content: str,
        *,
        session_id: str = "",
        messages: Optional[List[Dict[str, Any]]] = None,
        turn_author: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Per-turn sync disabled — LoreConvo saves once at session end to avoid noise.
        Override to re-enable incremental saves."""
        pass

    def on_session_end(self, messages: List[Dict[str, Any]]) -> None:
        """End-of-session save: persist the full conversation (primary sessions only)."""
        if not self._initialized or not self._db or not self._is_primary:
            return

        def _save() -> None:
            try:
                Session = _import_loreconvo("models").Session
                redact_text = _import_loreconvo("storage_core").redact_text

                now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

                lines: List[str] = []
                for m in messages[:200]:  # Cap message count
                    role = m.get("role", "?")
                    content = m.get("content", "") or ""
                    if isinstance(content, list):
                        text_parts = [
                            p.get("text", "")
                            for p in content
                            if isinstance(p, dict) and p.get("type") == "text"
                        ]
                        content = " ".join(text_parts)
                    content = redact_text(str(content))[:500]  # before the cut
                    lines.append(f"[{role}] {content}")

                transcript = "\n".join(lines)
                title = f"Hermes session {self._session_id[:8]}"

                session = Session(
                    title=title,
                    surface="code",
                    project=self._project,
                    start_date=now,
                    end_date=now,
                    summary=f"Hermes agent session.\n\n{transcript[:3000]}",
                    tags=["hermes", "session-end"],
                    source="hermes",
                    external_tool_session=False,
                )
                saved_id = self._db.save_session(session)
                if self._session_id:
                    try:
                        self._db.record_session_source(
                            saved_id, "hermes",
                            external_session_id=self._session_id,
                            id_source="hermes:initialize")
                    except Exception as exc:
                        logger.warning("LoreConvo: could not record Hermes source: %s", exc)
                logger.info(
                    "LoreConvo on_session_end saved: %s (%d messages)",
                    title, len(messages),
                )
            except Exception as exc:
                logger.warning("LoreConvo on_session_end failed: %s", exc)

        t = threading.Thread(target=_save, daemon=True)
        with self._pending_lock:
            self._pending_saves.append(t)
        t.start()

    def on_memory_write(
        self,
        action: str,
        target: str,
        content: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Mirror built-in memory writes to LoreConvo (primary sessions only)."""
        if not self._initialized or not self._db or not self._is_primary:
            return

        def _save() -> None:
            try:
                item_type = "decision" if target == "memory" else "open_question"
                redact_text = _import_loreconvo("storage_core").redact_text
                title = f"[hermes] memory {action}: {redact_text(content)[:80]}"

                self._db.save_memory_item(
                    item_type=item_type,
                    title=title,
                    body=content,
                    project=self._project,
                    tags=["hermes", f"action:{action}", f"target:{target}"],
                )
            except Exception as exc:
                logger.warning("LoreConvo on_memory_write failed: %s", exc)

        t = threading.Thread(target=_save, daemon=True)
        with self._pending_lock:
            self._pending_saves.append(t)
        t.start()

    # -- License ---------------------------------------------------------------

    def _resolve_license(self) -> bool:
        """True if this profile's own key is a valid Pro key (see _make_config)."""
        return bool(self._db is not None and self._db.config.is_pro)

    # -- Tools ----------------------------------------------------------------

    def get_tool_schemas(self) -> List[Dict[str, Any]]:
        """Return Hermes-format tool schemas derived from the MCP server registry.

        Loads from the build-time-generated hermes_tool_schemas.json, filtered
        by the shared tool-group config.  Schemas are derived, not hand-written.

        Tools that dispatch would refuse are excluded (SH-105362, SH-109542):
        advertising them wastes the model's tool budget on tools that can only
        error.  The filter is _is_dispatchable(), the rule dispatch itself uses.

        Every exposed tool name is prefixed with TOOL_NAME_PREFIX (SH-105363)
        to avoid collisions in Hermes's flat tool namespace.  The prefix is
        stripped in handle_tool_call() before dispatch; MCP tool names in
        server.py are unchanged.
        """
        enabled_groups = self._resolve_enabled_groups()

        try:
            from loreconvo.core.hermes_tool_loader import load_schemas_for_groups
            schemas = load_schemas_for_groups(enabled_groups)
            filtered = [s for s in schemas if self._is_dispatchable(s.get("name", ""))]
            return [
                {**_hide_params(s), "name": f"{TOOL_NAME_PREFIX}{s['name']}"}
                for s in filtered
            ]
        except ImportError:
            logger.warning("hermes_tool_loader not available -- falling back to empty schema list")
            return []

    def _resolve_enabled_groups(self) -> set:
        """Resolve enabled tool groups the same way the MCP server does.

        Cached once at first call (matching the existing pattern where
        Hermes holds a long-lived SessionDatabase handle).
        """
        if hasattr(self, "_cached_enabled_groups"):
            return self._cached_enabled_groups

        try:
            tool_groups_mod = _import_loreconvo("tool_groups")
            import loreconvo.core.config
            config_path = loreconvo.core.config.Config().config_path
            groups = tool_groups_mod.resolve_enabled_groups(config_path)
        except Exception:
            groups = {"core"}

        self._cached_enabled_groups = groups
        return groups

    def _handlers(self) -> Dict[str, Any]:
        """Hand-coded handlers by bare tool name."""
        return {
            "search_sessions": self._handle_search,
            "get_context_for": self._handle_context,
            "save_memory_item": self._handle_save_memory,
            "save_session": self._handle_save_session,
            "get_recent_sessions": self._handle_recent_sessions,
            "get_session": self._handle_get_session,
            "get_project": self._handle_get_project,
            "list_projects": self._handle_list_projects,
            "get_stats": self._handle_stats,
            "get_tier": self._handle_tier,
            "get_server_info": self._handle_server_info,
            "get_memory_digest": self._handle_memory_digest,
            "pin_session": self._handle_pin_session,
            "set_session_expiry": self._handle_set_expiry,
            "tag_session": self._handle_tag_session,
            "inspect_sessions": self._handle_inspect_sessions,
            "get_dream_log": self._handle_dream_log,
            "loreconvo_onboard": self._handle_onboard,
            "vault_set_tier": self._handle_set_tier,
            "export_sessions": self._handle_export_sessions,
            "export_for_anthropic": self._handle_export_for_anthropic,
            "get_docs_for_session": self._handle_get_docs_for_session,
            "session_link_doc": self._handle_session_link_doc,
            "tag_as_anti_pattern": self._handle_tag_anti_pattern,
            "untag_anti_pattern": self._handle_untag_anti_pattern,
        }

    def _is_dispatchable(self, tool_name: str) -> bool:
        """True if handle_tool_call() can run *tool_name* (bare name).

        The one rule for both advertising a tool and dispatching it, so the
        model is never offered a tool that can only be refused.
        """
        if tool_name in MCP_ONLY_TOOLS:
            return False
        # By tool name only. The method names on the right of TOOL_NAME_ALIASES
        # would skip the Pro check, the option check and the stored-text marker.
        return tool_name in self._handlers() or tool_name in TOOL_NAME_ALIASES

    def _offered_schema(self, tool_name: str) -> Optional[Dict[str, Any]]:
        """The schema Hermes offers for *tool_name* (bare name), or None."""
        if not hasattr(self, "_offered_schemas"):
            try:
                from loreconvo.core.hermes_tool_loader import load_all_schemas
                self._offered_schemas = {s["name"]: _hide_params(s) for s in load_all_schemas()}
            except ImportError:
                self._offered_schemas = {}
        return self._offered_schemas.get(tool_name)

    def _refused_args(self, tool_name: str, args: Dict[str, Any]) -> Optional[str]:
        """Error text if *args* has an option this tool does not offer, else None."""
        schema = self._offered_schema(tool_name)
        offered = None if schema is None else sorted(schema["parameters"]["properties"])
        unknown = [] if offered is None else sorted(set(args) - set(offered))
        if not unknown:
            return None
        return (f"{tool_name} does not support {', '.join(unknown)} in Hermes. "
                f"It accepts: {', '.join(offered) or 'no arguments'}. Nothing was changed.")

    def handle_tool_call(self, tool_name: str, args: Dict[str, Any], **kwargs: Any) -> str:
        if not self._initialized or not self._db:
            return json.dumps({"error": "LoreConvo is not available"})

        # SH-105363: strip the loreconvo_ prefix that get_tool_schemas() added
        # so the bare MCP name is used for dispatch, Pro gating, and
        # MCP_ONLY_TOOLS checks.
        if tool_name.startswith(TOOL_NAME_PREFIX):
            tool_name = tool_name[len(TOOL_NAME_PREFIX):]
        # An old name (get_context, save_memory) is the same tool as the new one.
        if TOOL_NAME_ALIASES.get(tool_name) in self._handlers():
            tool_name = TOOL_NAME_ALIASES[tool_name]

        # Pro gating (matches MCP server behavior).
        try:
            from loreconvo.core.hermes_tool_loader import is_pro_tool, upgrade_message
        except ImportError:
            # Fail closed: block Pro tools when the loader is unavailable
            # rather than silently running them unlicensed.
            is_pro_tool = lambda n: True  # type: ignore
            upgrade_message = lambda: json.dumps({"error": "Pro check unavailable"})  # type: ignore

        if is_pro_tool(tool_name) and not self._resolve_license():
            return upgrade_message()

        if tool_name in MCP_ONLY_TOOLS:
            return json.dumps({
                "error": f"Tool '{tool_name}' is not implemented in Hermes-native dispatch.",
                "note": "Available via the LoreConvo MCP server or CLI. Scope documented in SH-104903/SH-104905.",
            })

        refused = self._refused_args(tool_name, args)
        if refused:
            return json.dumps({"error": refused})
        schema = self._offered_schema(tool_name)
        if schema is not None:
            refused = _convert_args(schema, args)
            if refused:
                return json.dumps({"error": refused})

        handlers = self._handlers()
        handler = handlers.get(tool_name)
        if handler is not None:
            try:
                return handler(args)
            except Exception as exc:
                logger.debug("LoreConvo tool %s failed: %s", tool_name, exc)
                return json.dumps({"error": str(exc)})

        # Generic DB-dispatch fallback: tool name matches a SessionDatabase
        # method, resolving through TOOL_NAME_ALIASES when the Hermes tool
        # name differs from the method name. Restricted by _is_dispatchable()
        # so safety does not depend on the host's _tool_to_provider routing alone.
        db_method_name = TOOL_NAME_ALIASES.get(tool_name, tool_name)
        if not self._is_dispatchable(tool_name):
            return json.dumps({
                "error": f"Hermes dispatch: {tool_name} is not in the allowlist.",
                "note": "This tool is available via MCP. Hermes parity build is in progress (SH-103849).",
            })
        try:
            db_method = getattr(self._db, db_method_name, None)
            if callable(db_method):
                return _framed_result(tool_name, db_method(**args))
        except Exception as exc:
            logger.debug("LoreConvo tool %s dispatch failed: %s", tool_name, exc)
            return json.dumps({"error": str(exc)})

        return json.dumps({
            "error": f"Hermes-native handler not yet implemented for {tool_name}.",
            "note": "This tool is available via MCP. Hermes parity build is in progress (SH-103849).",
        })

    def _handle_search(self, args: Dict[str, Any]) -> str:
        query = args.get("query", "")
        project = args.get("project") or self._project
        limit = args.get("limit", 10)
        after, before = args.get("after"), args.get("before")
        error = _import_loreconvo("timeutil").validate_date_range(after, before)
        if error:
            return json.dumps({"error": error})

        # search_sessions returns List[SearchResult]
        results = self._db.search_sessions(
            query=query,
            persona=args.get("persona"),
            tags=args.get("tags"),
            skills=args.get("skills"),
            project=project,
            limit=limit,
            include_external=bool(args.get("include_external", False)),
            semantic=bool(args.get("semantic", False)),
            include_expired=bool(args.get("include_expired", False)),
            after=after,
            before=before,
            include_passages=bool(args.get("include_passages", True)),
        )
        # SH-108211: superseded/expired decisions are hidden from search results.
        self._db.apply_decision_status([sr.session for sr in results], include_resolved=False)

        sessions = []
        for sr in results:
            s = sr.session
            sessions.append({
                "id": getattr(s, "id", ""),
                "title": getattr(s, "title", ""),
                "date": getattr(s, "start_date", ""),
                "surface": getattr(s, "surface", ""),
                "summary": _framed((getattr(s, "summary", "") or "")[:300]),
                "decisions": _framed(getattr(s, "decisions", [])),
                "tags": getattr(s, "tags", []),
                "match_score": getattr(sr, "match_score", 0.0),
                "passages": _framed(sr.passages),
            })

        return json.dumps({
            "query": query,
            "project": project,
            "count": len(sessions),
            "sessions": sessions,
        })

    def _handle_context(self, args: Dict[str, Any]) -> str:
        topic = args.get("topic", "")
        max_results = args.get("max_results", 5)
        include_resolved = bool(args.get("include_resolved", False))

        # get_context_for returns List[SearchResult]
        results = self._db.get_context_for(
            topic=topic,
            max_results=max_results,
            include_external=bool(args.get("include_external", False)),
            semantic=bool(args.get("semantic", False)),
            include_passages=bool(args.get("include_passages", True)),
        )

        if not results:
            return json.dumps({
                "topic": topic,
                "found": False,
                "message": "No relevant sessions found.",
            })

        # SH-106986: same status-aware rendering as the MCP tool.
        question_status = self._db.apply_question_status(
            [sr.session for sr in results], include_resolved=include_resolved)
        # SH-108211: superseded/expired decisions are hidden unless asked for.
        self._db.apply_decision_status(
            [sr.session for sr in results], include_resolved=include_resolved)

        sessions = []
        decisions: List[str] = []
        questions: List[str] = []

        for sr in results:
            s = sr.session
            sessions.append({
                "id": getattr(s, "id", ""),
                "title": getattr(s, "title", ""),
                "date": getattr(s, "start_date", ""),
                "summary": _framed((getattr(s, "summary", "") or "")[:200]),
                "match_score": getattr(sr, "match_score", 0.0),
                "passages": _framed(sr.passages),
            })
            for d in (getattr(s, "decisions", []) or [])[:3]:
                if d not in decisions:
                    decisions.append(d)
            for q in (getattr(s, "open_questions", []) or [])[:3]:
                if q not in questions:
                    questions.append(q)

        return json.dumps({
            "topic": topic,
            "found": True,
            "session_count": len(sessions),
            "sessions": sessions,
            "decisions": _framed(decisions[:10]),
            "open_questions": _framed(questions[:5]),
            "question_status": question_status,
        })

    def _handle_save_memory(self, args: Dict[str, Any]) -> str:
        title = args.get("title", "")
        item_type = args.get("item_type", "open_question")
        tags = args.get("tags") or []

        result = self._db.save_memory_item(
            item_type=item_type,
            title=title,
            body=args.get("body"),
            session_id=args.get("session_id"),
            project=args.get("project") or self._project,
            tags=["hermes"] + tags,
            metadata=args.get("metadata"),
            external_id=args.get("external_id"),
            artifact_type=args.get("artifact_type"),
            valid_from=args.get("valid_from"),
            valid_until=args.get("valid_until"),
            supersedes=args.get("supersedes"),
        )

        if not result.get("ok"):
            return json.dumps({"saved": False, "error": result.get("message") or result.get("code")})

        return json.dumps({
            "saved": result.get("ok", False),
            "id": result.get("id", ""),
            "title": title,
            "item_type": item_type,
        })

    # -- Additional Hermes tool handlers ---------------------------------------

    def _handle_save_session(self, args: Dict[str, Any]) -> str:
        """Handle save_session tool call."""
        surface = args.get("surface", "code")
        allowed = _import_loreconvo("storage_core").ALLOWED_SURFACES
        if surface not in allowed:
            return json.dumps({"error": f"Invalid surface '{surface}'. Must be one of: {', '.join(allowed)}"})
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        session, truncated = self._db.compose_session(
            title=args.get("title", ""), surface=surface, summary=args.get("summary", ""),
            decisions=args.get("decisions"), artifacts=args.get("artifacts"),
            open_questions=args.get("open_questions"),
            tags=(args.get("tags") or []) + ["hermes"],
            skills_used=args.get("skills_used"),
            project=args.get("project") or self._project,
            start_date=args.get("start_date"), end_date=args.get("end_date") or now,
            session_id=args.get("session_id"),
            external_tool_session=bool(args.get("external_tool_session", False)),
            reasoning_notes=args.get("reasoning_notes"),
        )
        session.source = "hermes"
        session_id = self._db.save_session(session)
        reply = {"saved": True, "session_id": session_id, "title": session.title}
        if truncated:
            reply["truncated"] = True
        return json.dumps(reply)

    def _handle_recent_sessions(self, args: Dict[str, Any]) -> str:
        project = args.get("project") or self._project
        limit = args.get("limit", 10)
        include_resolved = bool(args.get("include_resolved", False))
        results = self._db.get_recent_sessions(
            project=project, limit=limit, days_back=int(args.get("days_back", 30)),
            skill=args.get("skill"))
        # SH-106986: same status-aware rendering as the MCP tool.
        question_status = self._db.apply_question_status(
            results, include_resolved=include_resolved)
        sessions = []
        for s in results:
            sessions.append({
                "id": getattr(s, "id", ""),
                "title": getattr(s, "title", ""),
                "date": getattr(s, "start_date", ""),
                "surface": getattr(s, "surface", ""),
                "summary": _framed((getattr(s, "summary", "") or "")[:300]),
                "tags": getattr(s, "tags", []),
                # Same untrusted-data boundary as MCP get_recent_sessions.
                "open_questions": _framed(getattr(s, "open_questions", [])),
            })
        return json.dumps({
            "project": project, "count": len(sessions), "sessions": sessions,
            "question_status": question_status,
        })

    def _handle_get_session(self, args: Dict[str, Any]) -> str:
        session_id = args.get("session_id", "")
        if not session_id:
            return json.dumps({"error": "session_id is required"})
        s = self._db.get_session(session_id)
        if s is None:
            return json.dumps({"found": False, "session_id": session_id})
        # SH-108211: superseded/expired decisions are hidden from the session payload.
        self._db.apply_decision_status([s], include_resolved=False)
        return json.dumps({
            "found": True,
            "id": getattr(s, "id", ""),
            "title": getattr(s, "title", ""),
            "date": getattr(s, "start_date", ""),
            "surface": getattr(s, "surface", ""),
            "summary": _framed((getattr(s, "summary", "") or "")[:500]),
            "decisions": _framed(getattr(s, "decisions", [])),
            "tags": getattr(s, "tags", []),
            "project": getattr(s, "project", ""),
            "end_date": s.end_date,
            "artifacts": s.artifacts,
            "skills_used": s.skills_used,
            "open_questions": _framed(s.open_questions),
            "reasoning_notes": _framed(s.reasoning_notes),
        })

    def _handle_get_project(self, args: Dict[str, Any]) -> str:
        project = args.get("project_name") or self._project
        result = self._db.get_project(project)
        if not result:
            return json.dumps({"error": f"Project '{project}' not found"})
        return json.dumps(result, default=str)

    def _handle_list_projects(self, args: Dict[str, Any]) -> str:
        result = self._db.list_projects()
        return json.dumps(result, default=str)

    def _handle_stats(self, args: Dict[str, Any]) -> str:
        try:
            status = self._db.usage_stats_with_hook_status()
            return json.dumps(status, default=str)
        except Exception as exc:
            return json.dumps({"error": str(exc)})

    def _handle_tier(self, args: Dict[str, Any]) -> str:
        is_pro = self._resolve_license()
        return json.dumps({
            "product": "loreconvo",
            "tier": "pro" if is_pro else "free",
            "is_pro": is_pro,
        })

    def _handle_server_info(self, args: Dict[str, Any]) -> str:
        import importlib.metadata
        try:
            version = importlib.metadata.version("loreconvo")
        except Exception:
            version = "unknown"
        return json.dumps({
            "product": "loreconvo",
            "version": version,
            "protocol": "mcp",
            "hermes_mode": True,
        })

    def _handle_memory_digest(self, args: Dict[str, Any]) -> str:
        project = args.get("project") or self._project
        try:
            digest = self._db.memory_digest_payload(
                project=project, surface=args.get("surface"), disable=args.get("disable"),
                max_tokens=int(args.get("max_tokens", 2000)))
            return _framed_result("get_memory_digest", digest)
        except Exception as exc:
            return json.dumps({"error": str(exc)})

    def _handle_pin_session(self, args: Dict[str, Any]) -> str:
        session_id = args.get("session_id", "")
        if not session_id:
            return json.dumps({"error": "session_id is required"})
        result = self._db.pin_session_payload(session_id, args.get("keep_forever", True))
        if not result["ok"]:
            missing = result["code"] in ("session_not_found", "invalid_session_id")
            return json.dumps({"error": "session not found" if missing else result["code"],
                               "message": result["message"], "session_id": session_id})
        return json.dumps({"pinned": result["keep_forever"], "session_id": session_id})

    def _handle_set_expiry(self, args: Dict[str, Any]) -> str:
        session_id = args.get("session_id", "")
        expires_at = args.get("expires_at")
        if not session_id:
            return json.dumps({"error": "session_id is required"})
        try:
            result = self._db.set_session_expiry(session_id, expires_at)
            if not result.get("ok"):
                return json.dumps({"error": result.get("message") or result.get("code"),
                                   "session_id": session_id})
            return json.dumps({"ok": True, "session_id": session_id, "expires_at": expires_at})
        except Exception as exc:
            return json.dumps({"error": str(exc)})

    def _handle_tag_session(self, args: Dict[str, Any]) -> str:
        session_id = args.get("session_id", "")
        persona = args.get("persona_name", "")
        if not session_id or not persona:
            return json.dumps({"error": "session_id and persona_name are required"})
        self._db.tag_session(session_id, persona, args.get("relevance_note"))
        return json.dumps({"status": "tagged", "session_id": session_id, "persona": persona})

    def _handle_inspect_sessions(self, args: Dict[str, Any]) -> str:
        try:
            return _framed_result("inspect_sessions", self._db.inspect_sessions_payload(**args))
        except Exception as exc:
            return json.dumps({"error": str(exc)})

    def _handle_dream_log(self, args: Dict[str, Any]) -> str:
        project = args.get("project")
        surface = args.get("surface")
        limit = int(args.get("limit", 10))
        entries, digest = self._db.get_dream_log_entries(
            project=project, surface=surface, limit=limit
        )
        return json.dumps({
            "status": "ok", "project": project, "surface": surface,
            "entries": entries, "digest_status": digest,
        }, default=str)

    def _handle_onboard(self, args: Dict[str, Any]) -> str:
        tag_style = args.get("tag_style", "simple")
        if tag_style not in ("simple", "detailed"):
            return json.dumps({"error": "tag_style must be 'simple' or 'detailed'"})
        run_onboard = _import_loreconvo("onboard_tool").run_onboard
        result = run_onboard(
            self._db, name=args.get("name"), projects=args.get("projects"),
            agents=args.get("agents"), tag_style=tag_style,
        )
        return json.dumps(result, default=str)

    def _handle_set_tier(self, args: Dict[str, Any]) -> str:
        params = args.get("params") or {}
        tier = params.get("tier", "")
        if tier not in ("free", "pro"):
            return json.dumps({"error": "tier must be 'free' or 'pro'"})
        if tier == "pro" and not self._resolve_license():
            return json.dumps({
                "error": "No valid Pro license key found. Set LORECONVO_PRO=<key> and restart.",
            })
        set_tier = _import_loreconvo("config").set_tier
        db_dir = Path(self._db.config.db_path).parent
        try:
            set_tier(db_dir, tier)
        except ValueError as exc:
            return json.dumps({"error": str(exc)})
        return json.dumps({"status": "ok", "tier": tier})

    def _handle_export_sessions(self, args: Dict[str, Any]) -> str:
        payload = self._db.export_payload(
            project=args.get("project"), tags=args.get("tags"),
            days_back=args.get("days_back"), limit=int(args.get("limit", 1000)),
            fmt=args.get("format", "json"),
        )
        return json.dumps({
            "status": "exported", "session_count": payload["session_count"],
            "format": args.get("format", "json"), "data": payload["data"],
        })

    def _handle_export_for_anthropic(self, args: Dict[str, Any]) -> str:
        payload = self._db.anthropic_export_payload(
            project=args.get("project"), session_ids=args.get("session_ids"),
            days_back=args.get("days_back"),
        )
        if "error" in payload:
            return json.dumps({"error": payload["error"]})
        return json.dumps({
            "status": "exported", "format": "anthropic-memory-v1",
            "entry_count": payload["entry_count"], "data": payload["data"],
        })

    def _handle_get_docs_for_session(self, args: Dict[str, Any]) -> str:
        bridge = _import_loreconvo("loredocs_bridge")
        try:
            ld_db = bridge.discover_loredocs_db()
        except bridge.LoreDocsAccessError as exc:
            return json.dumps({
                "schema_version": 0, "cross_product_available": False,
                "reason": f"LoreDocs installed but unreachable: {exc}", "links": [],
            })
        if ld_db is None:
            return json.dumps({
                "schema_version": 0, "cross_product_available": False,
                "reason": "LoreDocs not installed", "links": [],
            })
        try:
            result = bridge.get_cross_product_links(
                ld_db, source_product="loreconvo", source_id=args.get("session_id", ""),
                current_embedding_model=bridge.CROSS_LINK_EMBEDDING_MODEL,
                limit=int(args.get("limit", 5)), is_pro=self._resolve_license(),
            )
            return json.dumps(result, default=str)
        except bridge.LoreDocsSchemaError as exc:
            return json.dumps({
                "schema_version": 0, "cross_product_available": False,
                "reason": f"LoreDocs schema too old: {exc}", "links": [],
            })

    def _handle_session_link_doc(self, args: Dict[str, Any]) -> str:
        bridge = _import_loreconvo("loredocs_bridge")
        try:
            ld_db = bridge.discover_loredocs_db()
        except bridge.LoreDocsAccessError as exc:
            return json.dumps({"ok": False, "reason": f"LoreDocs installed but unreachable: {exc}"})
        if ld_db is None:
            return json.dumps({"ok": False, "reason": "LoreDocs not installed"})
        try:
            result = bridge.link_session_to_doc(
                ld_db, session_id=args.get("session_id", ""), doc_id=args.get("doc_id", ""),
                vault_id=args.get("vault_id", ""), link_type="manual", is_pro=self._resolve_license(),
            )
            return json.dumps(result, default=str)
        except bridge.LoreDocsSchemaError as exc:
            return json.dumps({"ok": False, "reason": f"LoreDocs schema too old: {exc}"})

    def _handle_tag_anti_pattern(self, args: Dict[str, Any]) -> str:
        session_id = args.get("session_id", "")
        try:
            result = self._db.mark_anti_pattern(
                session_id, source=args.get("source", "unknown"), reason=args.get("reason", "")
            )
            return json.dumps({"status": result, "session_id": session_id})
        except (ValueError, LookupError) as exc:
            return json.dumps({"status": "error", "error": str(exc)})
        except RuntimeError as exc:
            return json.dumps({"status": "error", "error": str(exc), "error_code": "rate_limit_exceeded"})

    def _handle_untag_anti_pattern(self, args: Dict[str, Any]) -> str:
        session_id = args.get("session_id", "")
        try:
            result = self._db.remove_anti_pattern(
                session_id, source=args.get("source", "unknown"), reason=args.get("reason", "")
            )
            return json.dumps({"status": result, "session_id": session_id})
        except ValueError as exc:
            return json.dumps({"status": "error", "error": str(exc)})

    # -- Helpers --------------------------------------------------------------

    @staticmethod
    def _make_title(user_message: str) -> str:
        """Derive a short session title from the user's message."""
        cleaned = user_message.strip().replace("\n", " ")
        if len(cleaned) <= 80:
            return cleaned
        return cleaned[:77] + "..."


# -- Plugin registration ------------------------------------------------------

def register(ctx: Any) -> None:
    """Register this memory provider with the Hermes plugin system."""
    provider = LoreConvoMemoryProvider()
    ctx.register_memory_provider(provider)
    logger.info("LoreConvo memory provider registered")
