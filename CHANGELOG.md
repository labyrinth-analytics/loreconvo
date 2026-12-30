# LoreConvo Changelog

## v0.13.2 (2026-12-29)

### Fixed

- SH-109648: a project folder whose name has capital letters lost its automatic context.
  Hooks saved and looked up the raw folder name while the server stored the normalized
  one, so session start loaded nothing. `project_key()` and `project_from_cwd()` in
  `storage_core.py` are now the only two rules, used by every hook save (`upsert_session`),
  session start, digests, consolidation, memory items, dream proposals, projects, exports,
  imports, the graph and agent context. Opening the store renames older rows in
  `projects`, `memory_items`, `dream_proposals` and `agent_context_configs`; two spellings
  of one project are merged. No session, item or project text is dropped. If only one
  of an agent's two configs is in use, that one is kept and the other is removed;
  otherwise their topics are joined, up to ten.
- SH-109648: opt-in consolidation found no sessions for a project folder with
  capital letters, because the store keeps project names in lower case. The runner now
  uses the stored form.
- SH-109648: the text Hermes adds to a conversation by itself (`prefetch`) carries the same
  untrusted-data marker as the Hermes tools, and can no longer end the memory block that
  Hermes puts around it.
- SH-109648: secrets are redacted in project descriptions and instructions, persona notes,
  anti-pattern reasons and agent context topics. Text that is too long is redacted before
  it is cut, so the start of a key is not left behind.
- SH-109648: hooks create `~/.loreconvo` and its logs readable by the owner only, and opening
  the store corrects older logs.
- SH-109618: background session summaries now start from the generated `plugin/`
  folder. The hooks looked for `session_summarizer.py` and
  `proactive_consolidate.py` only in `src/`, which that folder does not have, and
  skipped them without a word. A missing program now writes a line to `hook.log`.
  Installs from the full repo already started summaries.
- SH-109618: opt-in proactive consolidation (`LORECONVO_PROACTIVE_MIN_SIGNALS`,
  Pro, off by default) works. Its runner crashed on start in every install.
  When background summaries are also on, the summary now finishes first, because
  it retires any digest built from the old text.
- SH-109618: sessions saved without a project can be consolidated. They share one
  digest, stored under an empty project name.
- SH-109618: the Claude plugin now registers the periodic snapshot hook. It stays
  off until you set `LORECONVO_CAPTURE_INTERVAL` to a number of tool calls.
- SH-109618: saving a resumed session again asks for a new LLM summary. Before, the
  basic text replaced the LLM one and stayed. An unchanged session is not
  summarized again, and reaching the daily cap no longer uses up a retry.
- SH-109303: the generated `plugin/` package refuses a half-filled key setting and ignores
  `LORECONVO_SUMMARIZER_BACKEND` from the shell.
- SH-109618: summarizer messages in the generated `plugin/` package name the plugin setting to
  change instead of an environment variable the plugin ignores.
- SH-109616: a session saved with a start date that has no timezone
  (`2026-12-28`) now has its decisions tracked; the date is read as local time. Before,
  the save succeeded but its decisions never reached `memory_items`, the status
  lookup in recall failed for that session set, and one such session stopped
  `--backfill-decisions`. To add decisions from sessions saved earlier, run
  `save_to_loreconvo.py --backfill-decisions --apply`.
- SH-109542: the Hermes provider checks the Pro key of the active Hermes
  profile only. It no longer saves that key to the shared
  `~/.loreconvo/license.json`, and no longer falls back to that file or to the
  process environment. UPGRADE NOTE: if Hermes was using a key saved by another
  LoreConvo client, set `LORECONVO_PRO` in that Hermes profile's `.env`.
- SH-109542: the Hermes provider lists only tools it can run. The three
  correcting-dream tools and `delete_session`, which always returned an error in
  Hermes, are no longer offered to the model. They remain available through the
  MCP server.
- SH-109543: eleven tools that Hermes had refused since 0.10.20 work again and
  reply exactly as the MCP tools do: `update_session`,
  `configure_agent_context`, `link_sessions`, `rebuild_index_status`,
  `create_project`, `get_skill_history`, `get_retrieval_health`,
  `get_anti_patterns`, `query_memory_items`, `transition_memory_item` and
  `update_memory_item`. `rebuild_index_status` no longer asks for Pro in Hermes.
- SH-109604: `vault_suggest` no longer asks for Pro in Hermes. It is free, as on
  MCP.
- SH-109606: `session_link_doc` now needs LoreConvo Pro on MCP and in the
  fallback script (`--session-link-doc`), as the README says and Hermes already
  did. UPGRADE NOTE: without a license it now replies "Cross-product linking
  requires Pro tier." and links nothing. Links already made are kept.
- SH-109543: Hermes tools now read lists, objects, booleans and numbers sent as
  text the way the MCP server does, and refuse a missing required option or a
  value of the wrong type without changing anything. Before this, a list sent as text to `save_session` was
  stored one character at a time.
- SH-109543: Hermes no longer cuts `search_sessions` and `get_recent_sessions` to
  25 results or `get_context_for` to 15, and `save_memory_item` refuses an
  unknown `item_type` instead of saving an open question.
- SH-109543: Hermes runs only the tools it offers. Internal method names sent as
  a tool name are refused. Scheduled and subagent Hermes sessions now also get
  the explanation of the stored-text marker.
- SH-109551: Hermes tools now mark recalled summaries, decisions and open
  questions as past data rather than instructions, as the MCP tools do.
- SH-109553: eight more tools now mark stored text the same way, on MCP and in
  Hermes: `inspect_sessions`, `query_memory_items`, `get_anti_patterns`,
  `vault_suggest`, `get_related_sessions`, `get_memory_digest`,
  `consolidate_memories` and `list_dream_proposals` (MCP only). UPGRADE NOTE:
  the text in these fields now has a marker before and after it, so a client
  that compares it with stored text must allow for that. Exports, the fallback
  script and the CLI are unchanged.
- SH-109588: the marker around stored text is now one short line before and one
  after (about 140 characters, down from about 690). The full explanation moved
  to the MCP server instructions and the Hermes system prompt. A client that
  does not show server instructions to its model sees only the short label.
- SH-109548: Hermes tools now honor every option they offer. Before this,
  `save_memory_item` replied "saved" but stored an empty body under the current
  project; `save_session` dropped decisions, artifacts, open questions, skills,
  dates and notes, and returned no session id; `search_sessions`,
  `get_context_for` and `get_recent_sessions` ignored most filters;
  `tag_session`, `get_project` and `get_memory_digest` did not work; and
  `set_session_expiry` reported success when it was refused. Text lost this way
  cannot be recovered. MCP clients were not affected.
- SH-109548: a Hermes tool call with an option the tool does not offer now
  returns an error instead of ignoring the option. Hermes no longer offers
  `output_path` (exports are returned inline), `summarize`,
  `external_session_id`, `external_surface` or the `lore_session_id` alias.
- SH-109542: `get_related_sessions` and `export_for_anthropic` use the store's
  own license setting instead of re-reading the environment.

### Changed

- SH-109288: the generated `plugin/` package (not the marketplace install, which
  reads environment variables) gains three non-secret settings
  (`summarizer_api_type`, `summarizer_model`, `summarizer_base_url`) beside
  `summarizer_api_key`, feeding the explicit provider+model summarizer config.
  The key setting now feeds only `LORECONVO_SUMMARIZER_API_KEY`, never the
  legacy Anthropic variable. UPGRADE NOTE: plugin users who set only the API
  key get no summaries until they choose a provider and model
  (`summarizer.log` names the fix). See INSTALL.md.

## v0.13.1 (2026-12-21)

### Changed

- SH-107740 (PR #161035): the Hermes catalog provider now defaults to a
  per-profile store at `<hermes_home>/loreconvo/sessions.db`. Set
  `LORECONVO_HERMES_SHARED_STORE=1` to keep using the shared
  `~/.loreconvo/sessions.db`; an explicit `LORECONVO_DB` still overrides both.
  The Pro key is read through Hermes's secret scope
  (`agent.secret_scope.get_secret('LORECONVO_PRO')`), with the `LORECONVO_PRO`
  environment variable as fallback on older Hermes hosts. Migration steps:
  see "Migrating from the shared store" in `ron_skills/loreconvo/INSTALL.md`.
- SH-108210: summarizer provider and model are now an explicit user choice.
  New settings `LORECONVO_SUMMARIZER_API_TYPE` (`anthropic`, `openai`,
  `openrouter`, `ollama`, `openai-compatible`), `LORECONVO_SUMMARIZER_MODEL`,
  `LORECONVO_SUMMARIZER_API_KEY` and (openai-compatible only)
  `LORECONVO_SUMMARIZER_BASE_URL`, mirrored in `config.json`
  `summarizer.{api_type,model,base_url}` (never the key). Both type and model
  are required; a partial or conflicting setting fails closed and sends
  nothing. `python -m loreconvo.core.summarizer_backends --check` prints
  `source:`. DEPRECATION: setting only `LORECONVO_ANTHROPIC_API_KEY` still
  summarizes with the implicit default `anthropic` / `claude-haiku-4-5-20251001`,
  now with a `DEPRECATED` line in `summarizer.log` on every run and in
  `--check`. That default ends in a later release, no earlier than 90 days
  after this one (no earlier than 2027-03-21).
  `summarizer` is now a reserved backend id.

- SH-108040: `ollama-local` built-in default model `llama3.1` -> `gemma4`
  (tested in WG-34 run 5); README/INSTALL name it and the override.
- SH-108437: incremental Lance rebuild. Vectors are reused by content hash;
  phase timings recorded; embedding uses all cores. New `rebuild_timing` tool.
- SH-107711: `LORE_REVOCATION_REFRESH` opt-out removed from the licence
  revocation refresh (canonical module and generated copies); the refresh
  always runs, fail-open.
- SH-108962: shipped text and `_bootstrap.py` remedies use version-pinned
  install commands; mutation-tested shipped-text check added.
- SH-108517: `src/core/database.py` split into `db_graph.py`,
  `db_memory_items.py`, `db_portability.py`, `db_semantic.py` and
  `storage_core.py` (re-exported) for the 256 KB directory limit.
- SH-108964: transitive `filelock` bumped in `uv.lock` (pip-audit).

### Added

- SH-108299 / SH-108896: correcting-dream pass (`core/correcting_dream.py`):
  MCP `run_correcting_dream`, `list_dream_proposals`,
  `resolve_dream_proposal`; matching CLI and fallback-script commands. Dry run
  default; real run capped at 10 requests / 120 s.
- SH-108896: fallback-script parity: `update_session` in place, delete,
  LoreDocs doc cross-linking (`core/loredocs_bridge.py`), correcting dream;
  shared core with the MCP tools. `FALLBACK_CONTRACT.md` updated.
- SH-108609: verbatim surface registry (`core/verbatim.SURFACES`,
  `describe_surfaces()`); Codex streaming reader; Antigravity WAL snapshot
  reader (shipped OFF: `ANTIGRAVITY_STEP_ROLES` is empty until the SH-108609 T4
  step-role spike, so no Antigravity text is captured in 0.13.1); `capture_for_external` (reject log, FormatDrift, exact-id binding)
  wired into MCP `save_session`, CLI save, fallback script and SessionEnd hook.
  `save_session` docstring and MCP instructions generated from the registry.
- SH-108211: trust-layer recall plumbing after epoch identity (SH-108208) in
  hooks and the Hermes integration.
- SH-107901: Antigravity plugin bundle (`antigravity/`), version stamped by
  `sync_version_surfaces`.
- SH-108123: startup update check. `src/update_check.py` makes one GET to the
  PyPI JSON API (`urllib`, User-Agent `loreconvo-update-check`, no query params
  or identifiers) on a daemon thread, caches the result in-process, and writes
  one stderr line when a newer X.Y.Z exists. Failures and timeouts return
  `reason: unavailable` and never raise. `LORECONVO_DISABLE_UPDATE_CHECK=1|true`
  disables it with no network call. `get_server_info` gains an `update_check`
  key. Wired in `server.main()` after the revocation refresh.

### Fixed

- SH-108124: summarizer overlay `extra_body` accepts validated `think` and
  `options.num_ctx`.
- SH-108245: briefing-only agent saves no longer overwrite a stored summary
  (shared `has_explicit_save_signature` predicate in the summarizer guard and
  the save path).
- SH-108129: secret redaction matches `ASIA`-prefixed AWS STS key IDs.
- SH-108220: `decision_statuses_for` maps a session that postdates every
  closed epoch to the retired latest row instead of showing the decision.
- SH-108221: the `valid_from <= valid_until` invariant is enforced by
  `memory_validity.validate_validity_window` (SQLite cannot add the
  cross-column CHECK to migrated tables).
- SH-108039: the built-in `ollama-local` summarizer no longer times out on long
  transcripts. Its timeout is now 600 s (was 120 s), and it sends
  `reasoning_effort: none`, `think: false` and `num_ctx: 32768` so the model
  does not spend the budget thinking and Ollama does not truncate the input.
  Overlay backends on a loopback `http://` URL now default `timeout_s` to 600
  and accept up to 900; other backends keep default 60 and a 300 maximum.
- SH-107800: summarizer output truncation. The built-in `anthropic-haiku` and
  `ollama-local` backends now default `max_output_tokens` to 4096 (was 1024),
  so a reasoning model's hidden reasoning tokens no longer exhaust the budget
  (measured 27% failures at 1024, about 0% at 4096). The JSON summary path now
  checks the provider's stop signal first (`stop_reason` `max_tokens` for
  anthropic-messages, `finish_reason` `length` for openai-chat) via the new
  `is_truncated()` helper and raises `truncated_max_tokens`, which takes
  precedence over `reasoning_exhausted_output`, `no_text_content` and
  `invalid_json`. A truncated reply is logged as
  `api_error:BackendResponseError:truncated_max_tokens` and never stored as a
  summary.
- SH-107910: the plain-text summarizer path (summary compression in
  `save_session` and post-turn capture) now rejects provider-truncated replies
  as `truncated_max_tokens` and keeps the raw text instead of storing a cut-off
  summary. The debug log names the failure reason code.

## v0.13.0 (2026-11-27)

### Added

- SH-107043: provider-swappable background summarizer (Pro). The async session
  summarizer now resolves its LLM backend from a registry
  (`core/summarizer_backends.py`): built-in `anthropic-haiku` (default,
  unchanged request) and `ollama-local`, plus your own OpenAI-compatible
  Chat Completions endpoint defined under `summarizer.backends` in
  `~/.loreconvo/config.json`. Select with `LORECONVO_SUMMARIZER_BACKEND` or
  `summarizer.backend`. A custom backend reads only its derived
  `LORECONVO_<ID>_API_KEY`; keys are never stored in config. Invalid or
  unknown configuration fails closed (no request, logged reason, no retry
  unit consumed); there is no fallback to another provider. HTTP redirects
  are refused, `http://` is accepted only for loopback hosts, response bodies
  are capped at 1 MiB and parsed by shape (a leading thinking block no longer
  breaks parsing). `python -m loreconvo.core.summarizer_backends --check`
  validates the configuration without a request. `save_session(summarize=True)`
  and post-turn capture keep calling Anthropic with
  `LORECONVO_ANTHROPIC_API_KEY` only, and the hooks that dispatch the
  summarizer now gate on the configured backend instead of that one key.
  See INSTALL.md, "Choosing a summarizer provider".

- SH-106986: open-question lifecycle bridge. Every question in a session's
  `open_questions` list is now mirrored on save into a `memory_items`
  `open_question` row (identity `oq:<sha256 of the normalized text>`, idempotent,
  at most 50 per save), so it can be resolved with `transition_memory_item`
  (`answer` / `wont-answer`). Recall is status-aware: `get_context_for`,
  `get_recent_sessions`, the SessionStart auto-load hook, the Hermes provider and
  the fallback script (`--context-for`, `--read`) hide resolved questions by
  default; `include_resolved` (`--include-resolved`) shows them labelled
  `[resolved]`. A question with no row is always shown; if the status lookup
  cannot run the full list is shown with `[question status unavailable]` and
  MCP results carry `question_status: "unavailable"` (normal path: `"applied"`).
  `get_recent_sessions` now returns `open_questions` and `question_status`.
  `query_memory_items` gains `older_than_days` for the stale-open-questions view.
  Existing stores: `save_to_loreconvo.py --backfill-open-questions [--project P]
  [--apply]` (dry-run by default; `--apply` takes an integrity-checked backup
  first, writes in batches of 200, re-run creates 0) and `--suggest-resolved`
  (suggest-only: open questions whose text appears in a later session's
  decisions; never auto-closes). No schema change. Free tier.
- SH-106987: `get_retrieval_health` MCP tool and `save_to_loreconvo.py --health`
  (read-only, local, no LLM). Reports index sync and a known-item self-retrieval
  probe (recall@3 on 3 terms from a saved session's own summary) per search arm.
  Free: keyword arm. Pro: semantic arm, opt-in via `include_semantic`. Bounded by
  a 60 s deadline, single-flight, never writes. `--save-history PATH` (script
  only) appends a one-line JSON summary. Not an answer-quality measure.

- SH-107316 / SH-107481: Pro license key revocation. `core/license_revocation.py`
  (generated from `scripts/lib/license_revocation.py`) checks the key against a
  signed revocation list during validation; `LicenseRevoked` subclasses
  `LicenseError`, so a revoked key is treated as an invalid key. A bundled
  `core/revocations.lrl` ships with the package; at MCP server startup a
  background thread refreshes it from
  `https://labyrinthanalyticsconsulting.com/revocations.lrl` at most once per
  24 h (plain GET, no key, email or machine identifier sent; failures ignored).
  `LORE_REVOCATION_REFRESH=0` disables the refresh. Fail-open if the module is
  absent. SH-107481 fixed the refresh opener to use `build_opener` so the HTTPS
  handler exists.
- SH-107094: `scripts/migrate_surfaces.py`, a one-shot migration that rewrites
  session `surface` values outside `storage_core.ALLOWED_SURFACES` to `code`.
  Dry run by default; `--apply --backup-dir DIR` takes a verified backup first
  and refuses to write without it. Idempotent; not run automatically on open.

### Fixed

- SH-106864: documentation correction. The v0.12.0 entry for SH-106311 says
  `LORECONVO_ENABLE_IDLE_BACKSTOP` is enabled by `1` or `true`
  "(case-insensitive)". That is wrong: `server._resolve_backstop_env` is a
  case-sensitive match on exactly `1` or `true`; `TRUE` and `True` leave the
  backstop off. Behavior is unchanged; the published entry is left as written.
- SH-107003: secret redaction now recognises Lore's own Pro license keys. The
  bare key shape (`LAB-{payload}.{signature}`) and the `LORECONVO_PRO` /
  `LOREDOCS_PRO` / `license_key` assignments were not in the pattern set, so a
  key pasted or printed into a session (for example while inspecting
  `.mcp.json` during an upgrade) was stored unredacted; the key payload carries
  the customer email and expiry. Patterns live in the canonical
  `scripts/lib/secret_redaction.py`; `core/secret_redaction.py` is the
  regenerated copy. Backfill for existing databases: run
  `loreconvo-scan-secrets` (dry-run by default) to find and redact keys already
  stored before this release.

- SH-107212: `export_for_anthropic` format `anthropic-memory-v1` now emits
  `path` + `content` entries matching the Managed Agents memory create API
  (`POST /v1/memory_stores/{id}/memories`, beta `agent-memory-2026-07-22`).
  SH-107226 regenerated the Hermes tool schema for parity.
- SH-107219: all three summarizer paths (`call_text`, `compress`, the capture
  worker) now go through the backend registry; a `reasoning_exhausted_output`
  diagnostic reports a reasoning model that spent its budget without text.
  SH-107231 fixed that check misfiring on list-form content.
- SH-107302: the capture worker redacts the excerpt before the summarizer call.
- SH-107303: `call_text` strips C0/C1 control (except newline and tab) and
  format characters (for example U+202E, U+200B, U+FEFF) from model output.
- SH-107124: `consolidate_memories(mode="llm")` returns `mode_unavailable`
  instead of silently running the heuristic mode.
- SH-107000: `get_retrieval_health` opens an idle WAL store read-only without
  creating `-wal`/`-shm` files.
- SH-107156: md5/sha1 ID hashes pass `usedforsecurity=False` (IDs unchanged;
  stability tests added).

### Changed

- SH-106842: `surface` parameter is now validated on `save_session` and
  `update_session`. Only valid values (`code`, `chat`, `cowork`) are accepted;
  invalid values return an error immediately. This aligns vendor/client metadata
  (`external_surface`) with the core session surface vocabulary.

## v0.12.1 (2026-11-20)

### Fixed

- `storage_core._open_conn`: `os.fchmod` does not exist on Windows before
  Python 3.13, so creating a new `sessions.db` raised AttributeError and the
  MCP server exited at startup (0.12.0 cross-platform-smoke failed on
  windows-latest py3.11/3.12). Falls back to `os.chmod` on the staged file;
  POSIX behaviour unchanged.
- `verbatim.open_authorized_transcript`: Windows has no `O_DIRECTORY`,
  `O_NOFOLLOW`, `O_NONBLOCK` or `dir_fd`. Where the descriptor walk is
  unavailable, the authorized path is opened read-only and the opened file
  must be the authorized regular file with the path still resolving to it;
  a swapped path is refused. Hook capture, backfill and summary transcript
  reads previously failed silently on Windows.

## v0.12.0 (2026-11-19)

### Added

- SH-106224 / SH-106540: verbatim conversation text recall.
  `SessionDatabase` now stores the text of your conversations (your messages
  and the assistant's text replies) in two new tables, `session_chunks` and
  `session_sources`, with a chunk FTS index (`session_chunks_fts`); schema
  revision 4. Capture is on by default and is governed by a
  `verbatim_capture` key in `~/.loreconvo/config.json` with an
  `LORECONVO_VERBATIM_CAPTURE` env override (malformed config = off). Only
  user and assistant text is captured. Tool calls, tool results,
  shell/slash-command output, the assistant's thinking and system reminders
  are excluded. Known secret
  formats (API keys, tokens, private key blocks) are replaced with
  `[REDACTED]` before storage, using the same redactor as the save path.
  Roughly 50 to 70 KB per session. Team export, import and the Anthropic
  export do not include the stored text.
- `search_sessions` and `get_context_for` gained an `include_passages`
  argument (default True); matching passages from stored text are surfaced
  alongside summary hits and merged via reciprocal rank fusion.
- MCP `save_session` accepts explicit `external_session_id` and
  `external_surface` arguments; the surface is required when an external ID
  is supplied. The bundled fallback save script and separate pre-production
  CLI save path can auto-detect CODEX_THREAD_ID, CURSOR_CONVERSATION_ID and
  HERMES_SESSION_ID when present. The MCP function does not auto-detect them.
- New `verbatim` commands -- status, on, off, delete, backfill -- on two
  surfaces: the bypass CLI (`python -m loreconvo.cli verbatim ...`) and the
  fallback script (`save_to_loreconvo.py --verbatim ...`,
  `--verbatim-delete`, `--verbatim-backfill [--apply]`). No MCP tool for the
  switch, delete or backfill.
- `backfill_verbatim` stores text for past sessions whose transcript
  survives on disk; dry run by default, resumable, and skips sessions already
  holding text. Capture-off blocks applying a backfill; a dry run can still
  inspect and report without storing text.

- SH-106024: `lore_session_id` alias parameter on 15 tools that accept
  `session_id` (or `session_ids`). The remote-devices bridge (Claude Cowork)
  strips arguments named `session_id` in transit; the alias
  `lore_session_id` (or `lore_session_ids` for `export_for_anthropic`)
  provides a workaround. Both primary and alias are accepted; if both are
  supplied they must match. The primary name remains primary -- no breaking
  change to any existing caller. Resolver lives in
  `src/core/session_id_resolver.py` (`resolve_session_id`,
  `resolve_session_ids`). Tools updated: `save_session`, `get_session`,
  `tag_session`, `get_related_sessions`, `graph_session_map`,
  `create_project`, `export_for_anthropic`, `inspect_sessions`,
  `set_session_expiry`, `get_docs_for_session`, `session_link_doc`,
  `tag_as_anti_pattern`, `untag_anti_pattern`, `pin_session`,
  `save_memory_item`.

### Changed

- SH-106024: several of the tools above became keyword-only (`*,`) so the
  optional alias can sit before required parameters. MCP clients pass
  arguments by name and are unaffected; Python code calling the tool
  functions positionally must switch to keyword arguments.
- `search_sessions`, `get_session` and `get_recent_sessions` now return
  stored summaries, decisions, open questions and notes inside the
  untrusted-recall boundary, as `get_context_for` already did. Callers that
  compare these fields to exact text should strip the boundary first
  (`core.trust_framing.unwrap_untrusted`).

### Fixed

- Release-review hardening:
  - Deleted conversation text stays deleted. A later hook re-reading the
    same transcript no longer stores it again; an explicit
    `verbatim backfill --apply` restores it. `verbatim delete` says so.
  - Slash-command echoes and output, shell-mode input/output, background
    task notifications, persisted tool output and compaction summaries are
    no longer stored as conversation text.
  - Project, tag, date and visibility filters apply inside the stored-text
    search, so a filtered search no longer misses matching passages when
    other sessions rank higher.
  - `get_context_for(semantic=True)` returns passages like the keyword path.
  - `save_session` rejects an unknown `external_surface` or an oversized
    `external_session_id`, and reports a link that could not be recorded.
  - An exchange too long to store whole ends with a truncation note.
  - The one-time stored-text table rebuild is atomic and resumes an
    interrupted run; `update_session` uses the shared write lock;
    `backfill_verbatim` reads transcripts under custom roots.
  - Hooks validate the surface they record; Stop and SessionEnd hooks have
    30s to finish capture; the MCP smoke check has an overall timeout;
    `export-to-chat.sh` reports a failed export as a failure.
- `search_chunks` retains FTS match positions through private snippet markers;
  `_trim_passage` preserves boundary matches and removes markers before output.
  Populated legacy-schema coverage detects an omitted FTS rebuild.
- MCP and bundled fallback passages use the established untrusted-recall
  framing. Summary, hook capture and backfill share the descriptor-based,
  read-only transcript boundary; capture failures report only the error class.
- Session storage is private from creation, including hook-first directories.
  Purge removes complete source rows, handles source-only scopes, rolls back
  failed transactions and retries checkpoint/VACUUM after committed deletion.
- Cross-product cap tests import the canonical document-endpoint count/rank
  helpers and verify atomic concurrent saves against the shared cap.
- Release checks now exercise actual installed hooks under approved transcript
  roots, bounded initialized MCP clients and deterministic data-guard mutation
  checks. Full product and artifact gates remain separate release requirements.
- SH-106620: `cross_link_session` (session-save auto linking into LoreDocs)
  now honours LoreDocs' 500-link per-document lifetime cap. Before, it
  capped links per session (5) but never per document, so a document's
  inbound auto links grew without bound (one reached 13,479; WG-32 D-40b).
  At cap it replaces the lowest-similarity auto link only when the new one
  scores higher, otherwise skips -- the same rule as LoreDocs'
  `cross_link_doc`. `src/core/loredocs_bridge.py` vendors
  `LIFETIME_AUTO_LINK_CAP`, `DOC_AUTO_LINK_WHERE_SQL`,
  `DOC_AUTO_LINK_RANK_SQL`, `count_doc_auto_links` and
  `doc_auto_links_lowest_first` as a checked copy of the loredocs.storage
  rule (LoreConvo cannot import loredocs in an isolated install);
  `tests/test_loredocs_bridge.py::TestConstantSync` asserts equality.
  Tests: `TestCrossLinkSessionLifetimeCap` (mutation-verified).
- `save_to_loreconvo.py` `search_rows` now returns passages alongside each
  row; the fallback script prints matching passages as `> <passage>` lines
  under each session.
- `_bootstrap.py` verbatim resolver error message no longer names a
  non-working CLI invocation form (caught by the cli-invocation doc-sync
  rule).
- SH-106311: idle backstop hard-exit off by default
  - `server.app_lifespan` passes `backstop_env_var=None` to
    `idle_watchdog.install` unless `LORECONVO_ENABLE_IDLE_BACKSTOP` is
    exactly `1` or `true` (case-insensitive); only then is
    `LORECONVO_IDLE_BACKSTOP_TIMEOUT` honoured. The 24h hard-exit made
    Claude Desktop show "stopped running" daily; the 5-min `release_func`
    already frees resources without exiting.
  - `tests/test_server_backstop_wiring.py` runs the real `app_lifespan`
    and asserts the argument handed to `idle_watchdog.install`; a
    hard-coded backstop at the call site fails it (mutation-verified).

## v0.11.0 (2026-11-06)

### Added

- SH-105603: save-path secret redaction. `save_session`, `save_memory_item`,
  `update_memory_item`, `merge_session`, and `import_session` now redact
  AWS keys/secrets, generic password/token assignments, bearer tokens, JWTs,
  and PEM private keys from free-text fields (title/summary/decisions/
  open_questions/artifacts/metadata values) before any DB write, before
  `summarize=True` sends the summary to the Claude API, and before the
  response is built -- raw secrets never reach disk, the API, logs, or MCP
  responses. Metadata dict/list values are redacted recursively; keys are
  untouched. New `loreconvo-scan-secrets` CLI entry point retroactively
  scans and redacts existing rows (dry-run by default; `--apply` takes an
  exclusive transaction and fails closed on lock or row error with no
  partial changes). The scan cleans SQLite only; Pro users run
  `rebuild_index()` afterwards to rebuild `sessions.lance` from the
  redacted rows. SH-105853: redaction also covers
  `storage_core.upsert_session` (session hooks), the async Pro summarizer
  (transcript before the API call, model output before the DB write), and
  the fallback/CLI save echo. If a scan reports matches, rotate the exposed
  credential -- redaction removes it from LoreConvo's storage but does not
  invalidate it at its origin.

### Fixed

- SH-105579: `delete_session()` and `prune_expired_sessions()` now remove the
  deleted session(s) from the `sessions.lance` semantic index (Pro tier), not
  just SQLite. Previously the stale Lance rows stayed searchable and fed
  dangling cross-links in LoreDocs. Prune batches all expired ids into a
  single Lance delete call. Pinned sessions are untouched (never reach the
  prune/delete path); a Lance failure is logged and never blocks or rolls
  back the SQLite delete. If you have a store from before this fix, run
  `rebuild_index()` once to drop any pre-existing stale Lance rows for
  already-deleted sessions -- it rebuilds the index from SQLite only, so a
  leftover row for a gone session is dropped by construction.
- SH-105468: agent context searches scope retrieval to the requested project
  before ranking/limits, including semantic fallback. Project-only dream logs
  report an eligible surface digest when no project-wide digest exists.
- SH-105468: fallback recent reads and keyword search use shared accessors for
  visibility, time window, ordering and relevance. CLI expiry changes require
  an explicit timestamp or clear action.

## v0.10.20 (2026-10-26)

### Added

- SH-104672: configurable MCP tool groups. `src/core/tool_groups.py` is the
  single group -> tool registry (`core`, `memory`, `graph`, `agents`,
  `admin`). Resolution: `LORECONVO_TOOL_GROUPS` env var, then `tool_groups`
  in `~/.loreconvo/config.json`, then all groups on (upgrade-safe default).
  Disabled tools are removed from the FastMCP registry at startup via
  `remove_tool()` (uncallable, not just hidden). Malformed config fails
  closed to `core` + `ALWAYS_ON`. New always-on `configure_tools` tool lists
  or persists groups (locked atomic config write); takes effect on restart.
  Hermes integration filters its hand-written tools by group membership.

### Fixed

- SH-105343: async LLM summarization never ran on a DB migrated by the
  shipped code -- `session_summarizer._check_schema_ready` gates on a
  `v06_v07` row in `schema_migration_log` that only the monorepo-only
  `scripts/loreconvo_migrate_v06_v07.py` wrote (since v0.7.0). The in-package
  migration (`_migrate_add_summary_source_columns`) now records it with
  `INSERT OR IGNORE`.
- SH-105344: `SessionDatabase.close()` / `release_idle_connection()` run
  `PRAGMA wal_checkpoint(TRUNCATE)` before closing; `server.main()` closes the
  DB on stdin EOF (try/finally) and on SIGTERM (handler closes on a daemon
  thread, exits 128+signum). Previously MCP-written data stayed in
  `sessions.db-wal`, so `sessions.db` alone was not portable.
- SH-105345: fallback `save_to_loreconvo.py` parity with MCP -- `--search` /
  `--read` apply `storage_core.session_visibility_clause` (external-tool and
  expired sessions hidden by default; `--include-external` /
  `--include-expired`), `--expires-at clear` maps to None, and the hook
  bootstrap resolvers take `clear_breadcrumb` (fallback passes False) so
  fallback commands no longer delete `hook_failure.json`.
- SH-105346: `cli.py stats` prints `hook_saves_failing` via
  `usage_stats_with_hook_status()`.
- SH-105354: fallback `--read` / `--search` (FTS, LIKE-degrade, `--semantic`)
  apply `normalize_project_name` project filtering like MCP; `--inspect`
  refuses `--project` (MCP `inspect_sessions` has no project filter) instead
  of silently ignoring it.
- SH-105355: async summarizer crashed on real Haiku responses -- the model
  returns decisions/artifacts/open_questions as JSON arrays, which were bound
  straight into SQLite (ProgrammingError, outside the API try/except, session
  left `summary_pending`). Fields are normalized by `_as_list` and stored as
  `json.dumps(list)` like every other writer; the prompt asks for arrays; an
  apply failure marks the session heuristic (`apply_error:`).
- SH-105356: the wheel and sdist omitted `loreconvo/core/hermes_tool_schemas.json`,
  so the Hermes provider (which reads it from the installed package) exposed
  zero tools. Added `[tool.setuptools.package-data]`; `clean_env_matrix.sh
  --hermes` now asserts the installed provider's tool count.
- SH-104903: Hermes `handle_tool_call` dispatch parity. 14 of 42 advertised
  Hermes tools had no working dispatch path. Added `TOOL_NAME_ALIASES` for 5
  name mismatches and explicit handlers for 9 tools that need wrapping.
  `inject_agent_context` and `configure_tools` are disclosed as MCP-only
  (`MCP_ONLY_TOOLS`) rather than silently failing.
- SH-103849 / SH-105083: Hermes catalog tool set and Pro gating are derived
  from the MCP registry (`src/core/hermes_tool_loader.py`,
  `src/core/hermes_tool_schemas.json`); schemas regenerated after the
  SH-105079 docstring change.
- SH-104911: Hermes `get_related_sessions` fallback called the wrong DB
  method; aliased to `related_sessions_payload`.
- SH-105170: Hermes `system_prompt_block()` referenced retired
  `loreconvo_*` tool names; updated to current names.
- SH-105036: INSTALL.md tool count corrected (doc-sync check now detects all
  tool-count phrasings).

### Changed

- SH-105341: `requires-python` raised to `>=3.11`; `fastembed==0.8.0` ->
  `0.9.1` with an explicit `pillow==13.0.0` pin (pillow 13 needs 3.11).
- SH-105342: `LICENSE` is a release-managed surface (`release_surfaces.py`):
  the BSL Licensed Work names the release version and Change Date is the
  release day + 4 years.
- SH-104850: `server.json` (MCP Registry) is a managed version surface,
  bumped and verified by `release.sh` and published at release Step 10.
- SH-104652: CVE monitor comments on the `fastembed` pins (no version
  change; monitor-only disposition).
- SH-105079 (2026-10-25): `save_session(summarize=True)` and the post-turn
  capture worker now read `LORECONVO_ANTHROPIC_API_KEY`, the same key the
  async session summarizer already used. They previously read the generic
  `ANTHROPIC_API_KEY`, so a key exported for other tools could send data to
  the Anthropic API even with LoreConvo's own key unset, contradicting the
  README privacy statement. **Action for users of either feature:** set
  `LORECONVO_ANTHROPIC_API_KEY`; without it both fall back to local-only
  behavior (raw summary / no capture summarization).

### Security

- SH-105341: pip-audit found 37 advisories in pillow 12.3.0 (transitive via
  fastembed 0.8.0's `pillow<13` cap), all fixed in 13.0.0. Supersedes the
  SH-104652 monitor-only disposition (which covered 8). Text-only usage
  (`TextEmbedding`), but `import fastembed` loads PIL.
- SH-104737 (2026-10-25): startup migration removes existing `auto:cooccurrence`
  `session_links` rows that join sessions with different `project` values.
  SH-104211 (v0.10.19) stopped new cross-project cooccurrence links from being
  created but did not touch rows already written by the old code, so the
  original cross-project exposure remained for existing databases. Manual
  links and `auto:embedding` links are not affected. Idempotent; runs
  automatically on next startup, no action required.

## v0.10.19 (2026-10-23)

### Security

- SH-104211: `_auto_link_cooccurrences` and the `get_related_sessions`
  `cooc_rows` query joined `session_cooccurrences` on shared term with no
  project filter, unlike `_auto_link_embeddings`. Both now join `sessions`
  on both sides and require `s2.project IS s1.project` (NULL-safe). Existing
  cross-project `auto:cooccurrence` rows in `session_links` are NOT migrated
  or deleted.

### Fixed

- SH-104576 / SH-104634: bridge cross-product link query is now
  bidirectional (links created from the LoreDocs side were not returned).

### Changed

- SH-104370: `click`, `cryptography`, `packaging` moved from exact pins to
  bounded ranges (`>=floor,<next-major`) in `pyproject.toml` with per-dep
  `# allow-range` markers. `requirements.txt` stays exact-pinned. Reason: the
  Hermes memory provider installs loreconvo into Hermes's environment, so
  exact pins on shared packages broke catalog installs on every Hermes bump.

## v0.10.18 (2026-10-16)

### Security

- Updated the MCP library (`mcp[cli]`) from 1.28.1 to 1.30.0 to fix
  CVE-2026-59951. The startup compatibility check now expects 1.30.0, so
  correctly updated installs no longer show a false version-mismatch warning.

### Docs

- INSTALL now points to the public plugin marketplace and lists the correct
  tool count (40).

## v0.10.17 (2026-10-15)

### rebuild_index: background rebuild, progress, exclusion enumeration (SH-103913, SH-103914)

`rebuild_index` now runs in a background thread and returns immediately with
a status handle, so the MCP server stays responsive to other tool calls
(including FTS search and get_stats) while the rebuild runs. A new
`rebuild_index_status` tool polls progress (phase, count, percentage,
elapsed seconds).

The rebuild response now enumerates excluded sessions by reason
(`external_tool_session`, `source_periodic`, `source_file_memory`,
`skill_title`, `skill_summary`, `missing_id`, `missing_title`,
`missing_summary`), so `indexed + sum(exclusions) == total_in_db` is
checkable from the response alone.

The new index is built in a temp directory and atomically swapped in, so
interrupting a rebuild (kill, crash, timeout) leaves the previous index
intact and usable -- no partial lance directory.

Embedding is now batched (256 texts per batch, SH-103924) with progress updates after
each batch, replacing the previous single-call path that held the server
blocked for the entire duration.

`get_stats` (Pro tier) now includes a `semantic_index` section with
`available` (bool) and `sessions_indexed` (count) so users can see how many
sessions are semantically searchable.

The docstring previously said "may take 1-2 minutes for large session
stores"; the measured time on 7.5k sessions was 37 minutes. The docstring now
says "3-10 minutes per thousand sessions" and the CLI shows the elapsed time.

### Fix: _truncate_if_needed respects max_length when cap is smaller than the marker (SH-102442)

`core/storage_core.py`: `_truncate_if_needed` could return a value longer
than `max_length` when `max_length` was smaller than the truncation marker
itself (e.g. `max_length=20` with a 41-char marker). Added a guard that
short-circuits to a plain slice in that case. `hooks/scripts/auto_save.py`
aliases this function, so the fix applies there too; its test
`test_edge_case_very_short_max_length` previously asserted the overshoot as
correct behavior and was updated to assert the length cap. Mutation-tested
(removing the guard fails `test_truncate_marker_longer_than_cap_still_respects_cap`).

### Fix: Hermes provider gates memory reads on primary context (SH-103558)

`integrations/hermes/__init__.py`: `prefetch()` and `system_prompt_block()`
now return empty string when `_is_primary` is False (agent_context
cron/flush/subagent), preventing context injection into cron/fleet sessions.
Avoids token overhead and stale context in scheduled agent runs. Regression
tests parametrize both methods over primary/default/cron/flush/subagent and
were mutation-tested.

### LanceDB 0.30.2 -> 0.34.0

Bumped lancedb from 0.30.2 to 0.34.0 in both pyproject.toml and
requirements.txt. Exact pin (no range). Required for co-installability
with the Hermes Agent lancedb-suite plugin, which requires lancedb==0.34.0.
Full test suite passes (522 passed, 1 pre-existing flake). Known:
create_fts_index emits deprecation warnings on 0.34.0 (migration tracked
separately).

### Hermes plugin quarantine declaration

Added `integrations/hermes/pyproject.toml` declaring the hermes-plugin-loreconvo
package with `[tool.uv.exclude-newer-package] loreconvo = false` (exempts
LoreConvo from Hermes' proposed 14-day release quarantine). The version is
pinned in two places; a new check script
`scripts/check_hermes_plugin_version_sync.py` validates both match the product
version (mutation-tested: mismatched version returns exit code 2).

### Project-name normalization (SH-103918, SH-103942, SH-103956)

`core/storage_core.py`: new `normalize_project_name()` + `PROJECT_ALIASES`
(case, underscore-collapse, alias resolution; empty string -> None). Applied
on `save_session` and on the `project` param of `search_sessions` and
`get_recent_sessions`. A startup migration normalizes existing
`sessions.project` values in place. `get_context_for` runs a supplementary
project-filtered search when the topic normalizes to a project name. The
first cut passed the lowercased topic as the primary FTS query, breaking
camelCase compound-token expansion (QA HIGH, SH-103942); fixed by keeping the
original topic as the primary query. Regression test SH-103956.

### FTS query construction (SH-103916, SH-103927)

`core/storage_core.py`: prefix-match threshold for purely alphabetic tokens
raised from <=7 to <=10 chars; explicit trailing wildcards are honored.
snake_case tokens are no longer expanded inside compound-token queries
(reduced BM25 saturation).

### vault_suggest all-time fallback (SH-104015)

`get_suggestions()` fallback now calls `_get_suggestions_with_window(36500)`
instead of returning the 14-day result relabeled with all-time metadata, so
`skill_gaps`/`scan_count` agree with `expansion_note`.

### vault_suggest skill-gap window expansion (SH-104057, SH-104064)

In-window skill gaps no longer suppress window expansion in
`get_suggestions()`; expansion proceeds when the project-scoped revisit list
is empty.

### Shared embedding model (SH-104068)

`core/hybrid_search.py`: new `get_shared_embedding_model()` caches one
fastembed `TextEmbedding` per model name per process (lock-guarded);
`LanceIndex` and the cross-link path in `core/database.py` use it.
`SessionDatabase.close()` drops its `_lance_index`. Fixes native-memory growth
(~70 MB RSS per instance) behind the test-suite OOMs.

### Lance coverage guard + rebuild batch size (SH-103940, SH-103924)

`core/database.py`: startup guard checks Lance index coverage against the
sessions table; `get_stats` reports coverage. `REBUILD_BATCH_SIZE` raised
from 128 to 256.

### Diagnostics and docstrings (SH-103912, SH-103915, SH-103917, SH-103919, SH-103928, SH-103938, SH-103960)

Cooccurrence backfill script; known-item recall probe script; diagnostic
scripts routed through `_bootstrap.py`; docstring clarifications for
`search_sessions` (semantic vs FTS5, prefix matching), `vault_suggest`
(window expansion), and `get_memory_digest` (session-based).

## v0.10.16 (2026-10-05)

### Fix: plugin MCP server now starts (SH-103398)

The 0.10.14 move of `mcp[cli]` and `starlette` to the `[server]` extra
broke the `.mcp.json` launch line: `uvx loreconvo==<version>` no longer
installed the MCP server stack, so the server crashed with
`ModuleNotFoundError: No module named 'mcp'`. The generated `.mcp.json`
now uses `uvx --from loreconvo[server]==<version> loreconvo`, which
resolves the extra. A clear error message is also printed if the server
is launched without the extra. A release-gate smoke test now validates
the `.mcp.json` command starts a working MCP server before every release.

### Fix: Hermes provider gates memory writes on primary context

`integrations/hermes/__init__.py`: `on_memory_write` now returns early when
`_is_primary` is False (agent_context cron/flush/subagent), matching the
existing `on_session_end` gate. Regression tests parametrize both hooks over
primary/default/cron/flush/subagent and were mutation-tested.

## v0.10.15 (2026-10-02)

### click pin: 8.3.3 -> 8.4.2

Bumped for Hermes Agent core compatibility (hermes-agent's huggingface-hub
requires click>=8.4.2).

## v0.10.14 (2026-10-02)

### Dependencies: MCP server stack moved to [server] extra

`mcp[cli]` and `starlette` moved from base to `[server]` extra. Base install
is leaner for non-server use cases. `cryptography` bumped to 50.0.1.

## v0.10.13 (2026-10-02)

### integrations/hermes/ (new)

Hermes Agent memory provider plugin. `LoreConvoMemoryProvider` subclasses
`MemoryProvider` (agent/memory_provider.py). Implements `is_available`,
`initialize`, `shutdown`, `prefetch`, `sync_turn` (no-op), `on_session_end`,
`on_memory_write`, and three tools (`loreconvo_search_sessions`,
`loreconvo_get_context`, `loreconvo_save_memory`). Reads `agent_context`
from `initialize` kwargs and skips writes for cron/flush/subagent.

### packaging pin: 25.0 -> 26.0

`pyproject.toml`, `requirements.txt`. Hermes Agent venv resolves
`packaging==26.0`; loreconvo's internal use (`compat_check.py`) is
compatible with both. Bumped so the memory provider's declared
`python_dependencies: ["loreconvo==0.10.13"]` resolves under Hermes's
core constraints.
## v0.10.12 (2026-09-24)

### Added: memory-item CRUD on the fallback script (SH-102285)

`scripts/save_to_loreconvo.py` gains `--save-memory-item`,
`--query-memory-items`, `--transition-memory-item`, and
`--update-memory-item`, each a thin caller of the shared-core memory-item
methods the MCP tools use. `--read-id` output now includes
`previous_summary`. `FALLBACK_CONTRACT.md` documents the new ops.

### Added: MCP Server Registry metadata

New `server.json` (name `io.github.labyrinth-analytics/loreconvo`, PyPI
package over stdio via `uvx`). `README.md` carries the registry's
`mcp-name:` ownership marker as its final line; the registry validates it
against the PyPI README of this exact version, so the marker must survive
any README regeneration.

### Changed: license-delivery wording

`README.md` and `INSTALL.md` now state automatic key delivery within minutes
(Stripe webhook Lambda) instead of one business day.

## v0.10.11 (2026-09-21)

### Added: observability, export/import, and Pro search/digest ops on shared core (SH-101927, SH-101928, SH-101929, SH-101930)

Export/import logic moved out of `server.py` into `SessionDatabase`
(`export_payload`, `import_export_file`, `anthropic_export_payload`).
Observability added `usage_stats_with_hook_status`, `get_dream_log_entries`,
and `session_map_payload` (via `core/graph.build_session_map_payload`). Pro
search and consolidation added `related_sessions_payload`,
`consolidate_memories_payload`, `memory_digest_payload`, and
`context_for_payload` (carrying the SH-13436 trust framing). `server.py` tools
are now thin delegators over those methods.

The fallback script (`scripts/save_to_loreconvo.py`) gains 12 ops as a second
CALLER of the same `SessionDatabase` methods: no raw SQL, no second
implementation. Pro gating moved with the logic -- `get_related_sessions` and
`export_for_anthropic` are gated in shared core with the messages `server.py`
previously used, so free tier still hard-fails with an upgrade message on both
surfaces. `surface_coverage.FEATURE_SURFACES` and the `FALLBACK_CONTRACT.md`
tier-(a) table updated; parity gate green.

### Fixed: direct-write save_session truncation now marks the cut (SH-101877)

`truncate_session_fields()` (the direct MCP `save_session` path) now shares
the hook path's single truncation derivation (`_truncate_if_needed` in
`core/storage_core.py`): a cut summary, reasoning_notes, decision, or open
question carries a `[TRUNCATED: <field> exceeds <cap> chars]` marker, reserved
inside the cap so the stored value never exceeds the ratified length including
the marker. Previously the direct path sliced silently -- the stored record
stopped mid-word with no signal on recall. Cap values are unchanged.

### Fixed: shipped docs restated the superseded save caps (SH-102317 QA, SH-102277 QA)

`skills/loreconvo/SKILL.md`, `docs/mcp_tool_catalog.md`, `docs/cli_reference.md`
and the internal `docs/reference/DATA_DICTIONARY.md` all still stated 8000/500
for the direct path after SH-101938 raised it to 15000/2000. SKILL.md is the
consequential one: it ships into user context, so the stale 500 was steering
callers to compress decisions below the ratified cap. The same paragraphs also
still described truncation as silent, superseded by the SH-101877 marker, and
claimed a per-item cap on `artifacts` that `_cap_list` never applied
(`core/database.py` caps `decisions` and `open_questions` only).

`FALLBACK_CONTRACT.md` claimed the SH-101927 observability ops were covered by
`test_fallback_mcp_parity.py`; that file does not exercise them. Replaced with
an accurate statement of what `test_fallback_t3_surfaces.py` does and does not
guarantee. The `cli_reference.md` version example no longer pins a literal
version string.

### Changed: direct-path save_session caps raised to 2000/15000 (SH-101938)

`_MAX_DIRECT_SUMMARY_LENGTH` (summary + reasoning_notes) and
`_MAX_DIRECT_LIST_ITEM_LENGTH` (decisions + open_questions items) are new
direct-path constants in `core/storage_core.py`, set to 15000 and 2000.
`truncate_session_fields()` in `core/database.py` (the MCP `save_session`
write path) now enforces those, while the SessionEnd hook path
(`hooks/scripts/auto_save.py`) keeps its own 500/8000 pair -- the two
paths deliberately diverge per the ratified decision (hook caps defend
unbounded machine-generated transcript text; the direct path holds
deliberate, authored content). The shared `_truncate_if_needed` derivation
(SH-101877) is unchanged, so the direct path still marks every cut with
`[TRUNCATED: <field> exceeds <cap> chars]` inside the cap.

## v0.10.10 (2026-09-15)

### Fixed: memory digests could resurface external or expired sessions (SH-101733)

`HeuristicConsolidator` now records `source_session_ids` on every digest at
consolidation time (`consolidation.py`). `SessionDatabase._digest_sources_are_eligible()`
rechecks source eligibility on retrieval and rejects digests with legacy (missing)
provenance or a `safety_invalidated` flag. `_invalidate_memory_digests_for_session_scope()`
invalidates both the matching surface digest and the project-wide digest whenever a
source-affecting write occurs (exclusion toggle, expiry set/clear). Legacy digests
require reconsolidation to become recallable again; the user-controlled `disabled`
flag on a digest remains a separate, independent gate.

### Fixed: session export/import silently dropped or reset recall-control fields (SH-101734)

`export_sessions` now serializes the full set of recall-relevant fields (summary,
decisions, artifacts, tags, external-tool-session flag, expiry, pin state) rather
than a partial set. `import_session()` (`on_conflict=replace`) leaves omitted fields
at their current database value instead of resetting them to defaults when replaying
a legacy export that predates a field. Pinned imports clear expiry. New
`normalize_expiry_timestamp()` rejects expiry values with no timezone info and
normalizes timezone-aware values to UTC before they are stored. Scope note:
`export_sessions` was never a full-store backup and still excludes session links and
independently-saved memory items (`save_memory_item`); that boundary is unchanged,
just now documented rather than implied.

### Fixed: Free-tier session cap blocked updates to sessions the user already had (SH-101735)

The Free-tier capacity check in the upsert path now distinguishes a new UUID (still
rejected at the cap) from an update to an existing session UUID (now permitted
regardless of cap). Normal upsert and limit behavior for genuinely new sessions is
unchanged.

### Fixed: FTS tag filter was applied after LIMIT, hiding matches on later pages (SH-101736)

Tag-scoped full-text search now applies the tag predicate before the SQL `LIMIT`, so
a tag match outside the first unfiltered page of results is no longer silently
dropped. Ranking behavior for untagged queries is unchanged.

### Fixed: an unchanged summary overwrote the previously-saved distinct summary (SH-101737)

`previous_summary` is now only updated when a save actually changes the summary
text, checked uniformly across the normal save, async (LLM) save, hook-triggered
save, and import-with-replace paths. Saving the same summary twice in a row no
longer clobbers the last genuinely different summary; single-slot history semantics
are preserved.

### Fixed: opt-in post-turn capture wasn't wired into the shipped plugin (SH-101738)

`LORECONVO_POST_TURN_CAPTURE=1` now actually enables the bundled PostToolUse hook --
`plugin.json` registers it under `hooks.PostToolUse` for both plugin and package
installs, which prior 0.10.x versions did not do. The worker (`capture_worker.py`)
now checks the real Pro license gate instead of a nonexistent `tier_manager`/bypass
variable. Queue processed-marker handling is corrected so that two drains with no
new queue entries perform exactly one capture and one API call rather than
repeating work; shared daily call reservations are serialized against concurrent
writers.

## v0.10.9 (2026-09-05)

### Fixed: SessionEnd/Stop auto-capture clobber race (SH-101571)

`hooks/scripts/pre_compact_save.py` now guards against overwriting an
explicit save with a shallow auto-capture: `_has_explicit_save_signature()`
(imported from `auto_save.py`) is checked before the UPDATE that would
otherwise silently replace `source='session'`/tagged content with
`source='periodic'`-style shallow data. New
`hooks/scripts/detect_clobbered_sessions.py` CLI scans an existing DB for
sessions with an `auto-captured` tag but no `role:` tag (pre-fix clobber
victims). 6 new tests (`tests/test_save_clobber_race.py`), including a
mutation test confirming the guard is load-bearing.

The diagnostic script itself shipped with two same-day follow-on fixes:
a raw `sqlite3.connect()` that violated the `test_no_duplicate_ddl.py`
DDL-invariant (rewritten to use the `SessionDatabase` accessor, SH-101582),
and a package-path bug (`loreconvo.src.core.*` instead of
`loreconvo.core.*`, matching the actual `pyproject.toml` package-dir
mapping) that made the script's own documented CLI usage always raise
`ImportError` (SH-101589).

### Added: fallback contract tier -- `--semantic` and `--get-doc`, env-var hard-fail (SH-101553)

`scripts/save_to_loreconvo.py` gains `--semantic` on `--search` (Pro;
degrades to keyword search with a stderr tip, never a hard crash),
delegating to the existing `SessionDatabase.search_sessions(semantic=True)`
call. `_find_loreconvo_db()` now checks `LORECONVO_DB` ahead of the
Cowork-mount/home-dir fallbacks; a set-but-unresolvable override hard-fails
(`sys.exit(1)`, no stdout rows) instead of silently querying a different
corpus (SH-101500). New canonical contract doc: `FALLBACK_CONTRACT.md`. New
drift guard: `tests/test_fallback_mcp_parity.py` (5 tests), asserting the
fallback and the MCP server agree on every tier-(a) read operation,
including both hard invariants above. Shared `unwrap_result()` helper
extracted to `internal_tools/loremcp_fixtures/fixtures.py` (fixes a
FastMCP string-wrapped-JSON unwrapping bug surfaced while writing the
LoreDocs-side parity test) so both products' parity tests import one
implementation instead of each redefining `_payload()`.

### Added: capture-time field caps on the MCP direct-write path (SH-101425)

New `core.database.truncate_session_fields()` (single source of truth,
imported by both `server.py`'s `save_session` MCP tool and `database.py`'s
direct-write path) applies the same 8000/500-char caps already ratified
for the SessionEnd hook (SH-13531) to `save_session`'s
summary/decisions/open_questions/reasoning_notes fields -- closing a
previously-uncapped door on the direct-write surface. `save_memory_item`'s
`title` field is now also capped via the existing `_truncate_text`/
`_MEMORY_ITEM_FIELD_CAP` pattern. Both tools surface `truncated: true` when
a field is cut.

### Fixed: get_session_chain ignores auto-generated links by default (SH-101421)

`get_session_chain` now filters to explicit links only unless
`include_auto=True` is passed; previously a single explicit link could
pull in an entire `auto:cooccurrence`-contaminated chain of unrelated
sessions.

### Documentation: Pro key-issuance runbook note (follow-up to SH-100131)

`README.md`/`INSTALL.md` set the post-checkout expectation for manual Pro
key issuance.

## v0.10.8 (2026-09-02)

### Security: MCP-tool trust boundary extension -- get_context_for + inject_agent_context (SH-101476)

Extended the SH-13436 trust-boundary control from the Claude-Code-exclusive
SessionStart hook to the MCP retrieval/injection surface. `get_context_for`
wraps `summary` and every `decisions`/`open_questions` element in place;
`inject_agent_context` wraps its assembled `context` field after the
4000-char cap is applied (wrapper overhead is additive, not counted against
the cap). Field names and types are unchanged on both tools -- only string
*values* now carry wrapper markers.

New vendored copy `src/core/trust_framing.py` (third copy alongside the hook
and LoreDocs copies; HTML-comment convention since this surface is
cross-vendor, not `<system-reminder>`). `scripts/check_trust_framing_sync.py`
extended to three-way pairwise. 21 new tests (`test_trust_framing_mcp.py`) +
2 updated (`test_agent_context_crud.py`) + 8 updated sync-check tests, all
passing. Found by Brock (SH-101424, HIGH): these two tools were the only
LoreConvo MCP surface still returning recalled session content unwrapped.

### Documentation: Agent SDK local-load note in README (SH-101152)

`README.md` gained a note in the install section covering direct Claude Agent
SDK consumption: `git clone` the public repo and point the SDK's
local-directory plugin loader at the repo root, which is already a
self-contained plugin directory (`.claude-plugin/plugin.json` + `.mcp.json`).
No separate SDK-installable bundle exists or is needed.

### Documentation: tool-catalog sync for the v0.10.7 MCP fixes (SH-101244)

`docs/mcp_tool_catalog.md` now documents two behaviors that shipped in
v0.10.7 but were left undocumented: `save_session` preserves an existing
`start_date` when the argument is omitted, and `get_session` returns
`reasoning_notes` (null when none were saved).

### Packaging: Agent Plugins 1.0 manifests tracked at the product root

`plugin.json` and `mcp.json` at the product root are generated by
`scripts/release.sh` and were previously untracked. They are now committed
and carried in `BUMP_FILES`, so their version pins move with each release
instead of drifting.

## v0.10.7 (2026-08-28)

### Fixed: MCP round-trip bugs -- start_date clobber + unreadable reasoning_notes (SH-101061)

`src/server.py save_session` reset an existing session's `start_date` when
updating without an explicit `start_date` arg; it now reads the existing row
and preserves it. `get_session` omitted `reasoning_notes` from its response
dict; now included. Regression tests: `tests/test_mcp_roundtrip_bugs.py`.

### Fixed: proactive-consolidation cooldown queried wrong table (SH-100337)

`src/core/consolidation.py check_proactive_consolidation` Gate 7 queried
`memory_digest` (nonexistent) instead of `memory_digests`, so the cooldown
read always fell into the "unreadable clock -> allow" branch. Table name
corrected; cooldown now enforced. Tests: `tests/test_proactive_consolidation.py`.

### Fixed: orphaned session_cooccurrences sweep at startup (SH-100951)

`src/core/database.py` gains `_sweep_cooccurrence_orphans()`, wired into
`_init_schema` (idempotent, logs removed count). Repairs legacy residue from
deletes that predate FK enforcement; audit of all six sessions(id)-FK tables
found only `session_cooccurrences` affected. Mutation-verified tests:
`tests/test_cooccurrence_orphan_sweep.py`.

### Improved: parse_list warns on non-JSON list args (SH-100992)

`scripts/save_to_loreconvo.py parse_list()` emits a stderr warning naming the
flag, expected format, and truncated received value when a list flag isn't
valid JSON. Behavior unchanged (stored as single element, exit 0).

### Internal: AGENT_ROLE comment reference renamed to AGENT_SESSION_ROLE (SH-101172)

Comment-only in `hooks/scripts/auto_save.py`; matches the fleet-side env var
rename. No behavior change.

## v0.10.6 (2026-08-19)

### Fixed: `hook_saves_failing` blind spot on module-scope import failures (SH-100629)

A module-scope import error in a hook process dies before `_bootstrap`'s
`except BootstrapError` handler exists, so no `hook_failure.json` breadcrumb
was ever written -- `hook_saves_failing` silently reported false throughout
the outage (production hit this for 3h11m on 2026-08-14, `ModuleNotFoundError:
loreconvo.src`). `hooks/scripts/_write_generic_failure_breadcrumb.py` is a
stdlib-only fallback now invoked by the three save-hook shell wrappers
(`on_stop.sh`, `on_session_end.sh`, `on_pre_compact.sh`) on non-zero exit; it
writes a generic breadcrumb only if the hook's own handler hasn't already
written a fresher, richer one this run (mtime-vs-launch-timestamp check).
`scripts/audit_hook_module_imports.py` adds an AST-based static check (wired
into `safe_git.py` Step 0n) banning module-scope `import <product>` in hook
scripts, blocking the bug class at commit time. Out of scope:
`on_periodic_save.sh` (opt-in) and `on_session_start.sh` (read path, not a
save).

## v0.10.5 (2026-08-16)

### Added: `core/loredocs_bridge.py` -- direct-sqlite3 LoreDocs access (SH-100670)

Marketplace installs run LoreConvo and LoreDocs in isolated uvx environments,
so `from loredocs.storage import ...` raised `ImportError` even when LoreDocs
was installed and its database present -- a code path that only worked on a
dev machine with both packages pip-installed into the same venv.
`loredocs_bridge.py` reaches `~/.loredocs/loredocs.db` directly via `sqlite3`,
mirroring the approach LoreDocs already uses in the reverse direction.
Cross-link constants (schema version, embedding model/dim, L2 threshold,
per-entity cap and debounce) are vendored copies of `loredocs/storage.py`'s
definitions; `test_loredocs_bridge.py::TestConstantSync` imports the real
`loredocs.storage` when available and asserts equality against it -- errors,
does not skip, when loredocs is not importable (drift rule 1).

Two new exception types, `LoreDocsAccessError` and `LoreDocsSchemaError`,
make the three failure branches distinguishable instead of collapsing to one
opaque message: not installed, installed but the DB is unreadable, and
installed with a schema older than `REQUIRED_CROSS_LINK_SCHEMA_VERSION`. Four
call sites converted: `get_docs_for_session`, `session_link_doc`,
`_graph_cross_product_links`, `cross_link_session`. 32 new tests plus the
constant-sync check.

### Added: `after`/`before` date-range params on `search_sessions()` (SH-100303)

`core/database.py:search_sessions()` and the `search_sessions` MCP tool in
`server.py` take optional ISO-8601 UTC-instant `after`/`before` params, both
`None` by default and inert when unset -- inclusive on `after`, exclusive on
`before`. Closes the four open HIGH dispositions from the r4 review:

- `datetime.fromisoformat()` rejects a trailing `Z` on Python 3.10 (accepted
  from 3.11 on); the new `core/timeutil.parse_iso_utc()` normalizes `Z` ->
  `+00:00` before parsing, so behavior no longer depends on interpreter
  version.
- The backfill-offset assumption from the v0.10.4 UTC migration is now
  recorded in `schema_migration_log` -- the table existed but nothing wrote
  to it.
- Removed a dead `UPDATE` against `sessions.updated_at`, a column that does
  not exist on `sessions` (the original proposal conflated it with
  `memory_digests.updated_at`); it always raised `OperationalError`, silently
  swallowed by the method's top-level `except`, which also skipped the
  audit-log write above it.

New coverage: `tests/test_search_date_range.py`, plus additions to
`tests/test_start_date_normalization.py` and `tests/test_timeutil.py`.

### Fixed: `compat_check.extract_live_version_from_source()` PEP 660 resolution (SH-100401)

Only handled the legacy co-located editable-install layout (dist-info
alongside the source tree), so a proper PEP 660 editable install (dist-info
in site-packages, source root elsewhere) returned `None` instead of the live
version. Now reads `direct_url.json`'s `url` field first to locate the real
source root, falling back to the legacy layout. `get_server_info`'s
`install_kind`/`version_from_source` self-declaration depends on this
function, so this is what made that reporting correct on a real editable
install rather than only on the co-located dev layout. Also fixed a
cross-contamination bug where `compat_check.py`'s absolute import could
resolve to LoreDocs' `compat_check` module instead of its own. 14 new tests
(6 loreconvo `compat_check`, 6 loredocs `compat_check`, 2 shape-parity).

## v0.10.4 (2026-08-14)

### Added: `core/timeutil.utc_now_iso()` as the single timestamp source

All session writers (`hooks/scripts/auto_save.py`, `periodic_save.py`,
`pre_compact_save.py`) previously stamped rows with
`datetime.now().isoformat()`, which is naive local time. They now share
`utc_now_iso()`, which returns UTC with a `Z` suffix.
`test_start_date_normalization.test_writer_modules_no_naive_datetime` is the
guardrail against the naive form returning.

Hooks resolve the module through `_bootstrap.resolve_timeutil()` rather than
importing `loreconvo.core.timeutil` directly. Hooks run standalone under the
hook runner and cannot assume the package is installed, and a module-level
package import would also execute before the `resolve_storage_core()`
try/except, killing the process before it could write the
`hook_failure.json` breadcrumb. `resolve_timeutil()` mirrors the existing
two-path algorithm: installed package first, then a bounded upward search for
`src/core/timeutil.py` with no `sys.path` mutation.

### Added: `SessionDatabase._migrate_normalize_start_date_utc()`

One-time idempotent backfill converting `sessions.start_date`, `end_date` and
`updated_at` values that carry no timezone designator, using the machine's
current local offset. Appending the offset makes the value offset-aware and
SQLite converts it to UTC on its own.

Values that do not parse (malformed strings, date-only values) are excluded by
an `IS NOT NULL` guard on the converted expression rather than written back.
Without the guard, `strftime` returns `NULL` for those rows, which trips the
`NOT NULL` constraint on `sessions.start_date` and aborts the migration for
every valid row, and would blank an otherwise good `end_date`/`updated_at`.
The migration runs under `_init_schema()` and re-attempts harmlessly while any
unconvertible row remains.

`test_start_date_normalization` exercises the shipped method directly instead
of restating its SQL, and asserts the converted instant against a stdlib
`datetime` oracle rather than against a second copy of the migration.

### Added: `hook_saves_failing` on `get_server_info` and `get_stats`

Both tools now report whether the `hook_failure.json` breadcrumb written by
`_bootstrap` is present, surfacing a hook that cannot reach `storage_core`
through the MCP surface rather than only on discarded hook stderr.

### Added: `upgrade_url` on the `import_sessions` limit response

The free-tier limit-hit branch now carries `LORECONVO_UPGRADE_URL` alongside
the limit message.

### Fixed: FTS5 query sanitization in the fallback script

`scripts/save_to_loreconvo.py` passed raw input to `MATCH`, so FTS5 parsed
bare hyphens and colons as query syntax and `SH-100406` raised
`no such column: 100406`. It now calls `storage_core.sanitize_fts_query()`,
the same sanitizer the MCP and CLI search paths use, so ticket refs are
searchable at all. `sanitize_fts_query()` and `expand_compound_token()` moved
into `storage_core` to make that sharing possible instead of a second copy.

The `MATCH` failure fallback also changed from a substring `LIKE` over the
whole raw query to a per-term `AND` over `LIKE`. Matching the full string meant
`SH-100406 substack` never appeared verbatim in any summary and returned zero
rows, which read as "never saved": adding a term must narrow a result set,
never erase it.

---

## v0.10.3 (2026-08-11)

### Added: Opt-in semantic dedup pass in `consolidate_memories`

Consolidation can now collapse near-duplicate sessions before extracting
signals, so a project where the same decision was restated across several
sessions no longer produces a digest that repeats it. The pass compares the
LanceDB embeddings already held for the candidate sessions and drops a session
when its cosine similarity to a newer kept session exceeds the mode threshold.

The `dedup` argument accepts three values:

- `off` -- the pass does not run and consolidation behaves exactly as before.
  This is the default.
- `conservative` -- collapses near-verbatim restatements (cosine > 0.97).
- `balanced` -- collapses paraphrases (cosine > 0.95).

It can also be set with the `LORECONVO_CONSOLIDATION_DEDUP` environment
variable; an explicit argument always wins over the env var. Matching is
case-sensitive against those three lowercase literals, and an unrecognised
value resolves to `off` with a logged warning rather than failing the call.

The result dict gains `sessions_considered`, `sessions_collapsed`,
`sessions_consolidated`, `dedup`, and `collapsed` -- the last being a list of
`{session_id, similar_to, similarity}` records, so every collapse is
attributable rather than silent. A session with no vector in the index is
never collapsed, and the LanceDB read is scoped by project and surface, so a
session outside the consolidation scope cannot be compared against. If
LanceDB is unavailable the pass degrades to a pass-through.

### Fixed: A failing hook could surface as a session error

`on_session_end.sh` and `on_pre_compact.sh` propagated the Python exit code to
the caller. Both hooks invoke LoreConvo through `uvx`, which is
network-capable -- a first-run package download or an unreachable PyPI made
the hook fail, and that failure reached the user as an error in a session that
was otherwise fine. Both now log the failure to the hook log and exit 0
unconditionally. A hook that cannot save is a lost save, not a broken session.

### Fixed: Post-turn capture worker reprocessed entries it had already handled

`capture_worker.py` read the capture queue looking only for `queued` entries
and ignored the `processed` markers written beside them, so every drain
re-summarized everything still in the queue file -- burning API calls against
the daily ceiling and producing duplicate captures. The worker now reads the
`processed` markers first and skips any `queued` entry whose timestamp and
session ID have already been handled.

### Fixed: Fallback save script bypassed the Free-tier session limit

`scripts/save_to_loreconvo.py` -- the script path used when the MCP server is
unavailable -- inserted new sessions without checking the 50-session Free
limit that the MCP server's `save_session` enforces. Saving through the
fallback therefore had no cap. The script now performs the same check before
inserting a new session, and reports the limit with the upgrade link when it
is reached. Updates to existing sessions are unaffected, since they do not add
to the count.

## v0.10.2 (2026-08-09)

### Fixed: Commands named in errors and docs that could not run

The `loreconvo` console script is the MCP server entry point
(`loreconvo.server:main`). Several places named `loreconvo <command>` as if it
were the CLI, so following them started a stdio server that waits on stdin
instead of running the command. The bundled fallback CLI has no console script
of its own; it is invoked `python -m loreconvo.cli <command>`.

Corrected in four places:

- `anthropic_bridge.py` -- the `ToolError` raised when memory deletion is
  attempted through the Anthropic memory-tool bridge told the caller to run
  `loreconvo inspect --delete <id>`. This is the only one reachable at
  runtime rather than in documentation.
- `cli.py` -- `export --help` described importing the bundle via
  `loreconvo merge`.
- `INSTALL.md` -- the Team memory (Pro) bullet, same command.
- `skills/loreconvo/SKILL.md` -- the Chat-export section gave
  `loreconvo export --last --format markdown`. This file ships in the
  marketplace bundle, so the wrong form was also being read by Claude.

Flags and command names were correct throughout; only the invocation prefix
was wrong. A `cli-invocation` rule in `scripts/check_doc_sync.py` now derives
the real command set from the Click/Typer app and fails the build on any
shipped file naming a form that cannot work.

### Fixed: `graph_session_map` missing from the MCP tool catalog

The tool shipped in v0.10.0 but never reached
`docs/mcp_tool_catalog.md`, and the catalog's stated tool count still read 38.
Both corrected (39). The catalog had a drift test that could never run -- it
pointed at the monorepo `docs/` rather than the product's, and its body opened
with an unconditional skip -- so nothing caught the omission. The test now
delegates to `check_doc_sync.py`, which fails when any user-facing tool is
absent from the catalog or the stated count is stale.

## v0.10.1 (2026-08-09)

### Fixed: Documentation error in the v0.10.0 release notes

The v0.10.0 notes and README gave the new license command as
`loreconvo license clear`. That does not work: the `loreconvo` console script
is the MCP server entry point, so the command starts a stdio server instead.
The correct invocation is `python -m loreconvo.cli license clear`. Corrected
in both the changelog and the README; no code changed.

## v0.10.0 (2026-08-09)

### Added: Knowledge-graph Mermaid export (`graph_session_map`)

A new MCP tool renders the session graph -- sessions plus the `link_sessions`
relationships between them -- as a Mermaid diagram that can be pasted into any
Markdown renderer that supports Mermaid. Scope is controlled by project, a
root session ID, and a neighborhood depth. This brings the user-facing tool
count to 39.

### Added: Post-turn capture hook (opt-in)

A two-stage PostToolUse capture path. Stage 1 (`post_turn_capture.py`) is a
fast enqueue that writes a work item to `~/.loreconvo/capture_queue/` every N
tool calls; Stage 2 (`capture_worker.py`) drains the queue out of band and
summarizes. This keeps per-turn hook latency off the critical path.

Off by default. Enable with `LORECONVO_POST_TURN_CAPTURE=1`. Tunable with
`LORECONVO_TURN_CAPTURE_INTERVAL` (default 10 tool calls) and
`LORECONVO_TURN_CAPTURE_MAX_CALLS_PER_DAY`. Queue items older than 7 days are
discarded.

### Added: `license clear` command on the bundled fallback CLI

`python -m loreconvo.cli license clear` clears the stored Pro license key.
Pass `--suite` to also clear the suite-wide key held by the sibling product.
Warnings raised by the underlying `license_store.clear_key()` are now surfaced
in CLI output instead of being discarded.

Note the invocation: the `loreconvo` console script is the MCP server entry
point (`loreconvo.server:main`), so `loreconvo license clear` starts a stdio
server rather than running this command. The bundled CLI at `src/cli.py` is a
fallback surface for when MCP is unavailable and has no console script of its
own. The separate `loreconvo-cli` package is a different product (PROD-00910)
and does not carry this command.

### Changed: Database initialization deferred to first tool call

The MCP server previously constructed `SessionDatabase` at module import. It
now initializes lazily on first use, which removes database setup from server
startup. Note for anyone patching internals in tests: the module-level `db`
global is gone, replaced by `_db` behind a `_get_db()` accessor.

### Changed: Hook database write paths consolidated

`auto_save.py`, `periodic_save.py`, and `pre_compact_save.py` now route all
writes through a shared `core/storage_core.py` rather than each opening and
configuring their own connection. Connection setup (WAL mode, busy timeout,
row factory) has a single definition, and a guard test enforces that the
schema DDL is not duplicated across modules. No behavior change intended.

### Fixed: Spurious "install is degraded" warning on source installs

The hook bootstrap resolves `storage_core` from the installed `loreconvo`
package when one is present, and otherwise falls back to a bounded upward
search for a local `src/core/storage_core.py`. It misclassified "no package
installed" as "package installed but broken", because
`importlib.util.find_spec("loreconvo.core")` raises `ModuleNotFoundError` when
the parent package is absent rather than returning `None`, and a catch-all
`except Exception` recorded that as a broken-package error.

The effect was that every hook run on a source install (`install.sh`, no
`pip install loreconvo`) printed `WARNING: loreconvo package is installed but
broken (No module named 'loreconvo') ... The install is degraded; reinstall
loreconvo`. Saves succeeded normally throughout -- the warning was false, but
it advised a pointless reinstall. Only a genuinely broken package (parent
importable, `core.storage_core` failing) now triggers degraded mode.

### Security: cryptography 49.0.0 -> 50.0.0

Picks up the fix for CVE-2026-69247.

## v0.9.0 (2026-08-04)

### Added: Agent context injection

Two new MCP tools let agents auto-load targeted session context at session
start instead of relying on ad hoc searches: `configure_agent_context` stores
a named topic list per `(agent_name, project)`, and `inject_agent_context`
returns matching session context as markdown (stored config or call-time
topics), capped at 4000 characters. Responses use a four-state status enum
(`ok`/`warning`/`partial`/`error`) -- callers must branch on `status`
explicitly rather than treating anything other than `error` as success. See
the `using-loreconvo` skill for the caller pattern.

### Added: Structured memory items

A new `memory_items` layer stores decisions, open questions, and artifacts as
first-class structured records (separate from free-text session summaries),
with lifecycle transitions (retire/answer/wont-answer), FTS5 search, and
project scoping. New MCP tools: `save_memory_item`, `query_memory_items`,
`transition_memory_item`, `update_memory_item`.

## v0.8.10 (2026-07-31)

### Changed: Hook output format change -- recalled-content trust boundary

The auto-load SessionStart hook now wraps recalled session/digest content in
an explicit untrusted-data delimiter (`<system-reminder id="...">...</system-reminder>`)
before injecting it into Claude Code's context, with a per-session nonce, a
provenance line per session ("heuristic capture", "LLM summarized (Pro)",
etc.), and the removal of the prior free-floating instruction-like sentence
at the end of the block.

This is a framing/boundary-integrity fix (SH-13436), not a claim to solve
prompt injection. The injected-context text format has never been a
documented, stable contract for this hook; any external tooling parsing it
structurally should expect this and future format changes.

### Fixed: Auto-save length limits now match documented values

Session auto-save was still capping saved summaries and decisions at limits
left over from an earlier version of the hook (50,000 and 5,000 characters)
rather than the smaller values actually intended for this release (8,000 and
500). A separate bug in the truncation marker could also let a saved field
run slightly past its limit instead of stopping at it.

Starting in v0.8.10, saved summaries are capped at 8,000 characters and
decisions at 500, and the `[TRUNCATED: ...]` marker is reserved inside that
limit so a truncated field never exceeds it.

## v0.8.9 (2026-07-28)

### Fixed: Idle-watchdog now releases resources cleanly instead of killing the server

The idle-watchdog timeout (5 minutes with no MCP messages) would force-exit the
stdio server process when the timeout fired. Some clients (Claude Desktop, early
Claude Code versions) park stdio servers open while they're idle instead of
closing the pipe when they're done, causing the process to stay open, lock the
database, and leak system resources.

Starting in v0.8.9, the watchdog closes its database connection and drops its
cached Lance semantic-search index, then returns cleanly instead of exiting the
process. The server stays parked, but releases the resources it was holding.
Clients that do close the pipe promptly are not affected. Clients that park the
connection will now stay stable and will not block other Claude instances from
accessing the database.

If you were using the workaround environment variable `LORECONVO_IDLE_TIMEOUT=86400`
(1 day) to avoid the server exit, you can remove it — the fix handles the timeout
without needing a workaround.

## v0.8.8 (2026-07-26)

### Fixed: installing or updating LoreConvo from the marketplace

Installing or updating LoreConvo from the plugin marketplace failed with
"invalid manifest file ... Validation errors: hooks: Invalid input", and there
was no way around it from the user's side.

The plugin manifest declared its hooks in a shape the plugin loader does not
accept. Nothing about LoreConvo itself was wrong, but the marketplace validates
the manifest before it will install or update anything, so the whole plugin was
rejected at the door. Versions 0.8.3 through 0.8.7 are all affected.

This release fixes the manifest. Install and update both work again.

If you are stuck on an older version, update normally; no manual cleanup is
needed. There are no changes to the LoreConvo package itself in this release,
so nothing about your data, settings, or saved sessions changes.

## v0.8.7 (2026-07-26)

### Installs and updates now work the way you would expect

LoreConvo used to run from a Python virtual environment created in the source
tree, or from `uvx loreconvo@latest`. Both had the same problem: what actually
ran was not pinned. `@latest` resolves against a cache that can be stale, so a
server could keep running an old version indefinitely, and "did the update take
effect?" had no reliable answer. The venv had a sharper edge: its interpreter is
a symlink to a system Python, so upgrading or removing that Python broke the
server outright.

The plugin now ships a configuration pinned to an exact version, and the server
runs through `uvx` with its own managed Python. Installing or updating the
plugin is what changes your version, and nothing else does. There is no virtual
environment to create, break, or repair.

If you installed a previous version, leftover packages from the old pip install
are harmless; you can ignore them. Nothing needs to be uninstalled.

### Fixed: "database disk image is malformed" during search, and stale search results

A defect in the search index could corrupt it while saving a session, producing
"database disk image is malformed" errors on subsequent searches. A related
defect meant deleted sessions could leave fragments behind, so search sometimes
matched text that no longer existed in any session.

Both are fixed, and the fix is retroactive: upgrading repairs an index that has
already been damaged. Your sessions are not affected either way, since the
underlying data was never at risk, only the search index built over it. The
repair runs automatically on first start after the upgrade and needs nothing
from you. On a large history it may add a few seconds to that one startup.

### Fixed: diagnostics no longer hide the reason for a failure

`get_server_info` and the `loreconvo-compat-check` command reported that
something was wrong without saying what: the underlying error text was being
discarded. It is now included in the output. A missing `packaging` dependency
was also causing the compatibility check to disable itself silently; that
dependency is now declared, so the check runs and reports a real version.

### One install, every tier: semantic search now works out of the box

Semantic search used to be a separate install step. It needed the `[pro]`
extra, which pulled in PyTorch: a large download, a second environment to keep
up to date, and a common source of "why isn't semantic search working?"

Semantic search now ships in the standard install. The same embedding model as
before (BAAI/bge-small-en-v1.5) runs on ONNX Runtime instead of PyTorch, which
is roughly a third of the download size. There is one install path and one
environment for everyone. Pro is now purely a license flag: nothing extra to
install to unlock it.

`pip install loreconvo[pro]` still works and is now equivalent to a plain
install, so existing scripts do not break.

**Recommended one-time step:** run `rebuild_index` after upgrading. The new
runtime produces very slightly different vectors than the old one, so an index
built before this release will gradually drift out of step with new entries.
Rebuilding brings everything back onto the same footing. Keyword search is
unaffected and needs nothing.

The first semantic search after upgrading downloads the model (about 90MB) and
may take a minute. After that it is cached.

### Updated: MCP SDK

The bundled MCP SDK moves to 1.28.1, which carries fixes for three advisories in
the versions LoreConvo previously pinned (CVE-2026-52870, CVE-2026-52869,
CVE-2026-59950). None of them could affect LoreConvo: all three concern network
transports and a multi-client task feature that LoreConvo does not use, since it
runs over stdio as a single-client local server. The update means a security
scan of your install comes back clean.

## v0.8.6 (2026-07-24)

### Docs: corrected MCP tool count and tool references

The README and MCP tool catalog now report the accurate public tool count of 32
(previously listed as 28). Four tools that ship in the server but were missing
from the catalog are now documented: `pin_session`, `get_anti_patterns`,
`tag_as_anti_pattern`, and `untag_anti_pattern`. A reference to a nonexistent
`rebuild_semantic_index` tool was corrected to its real name, `rebuild_index`.
The `get_server_info` version-compatibility diagnostic is now excluded from the
advertised count, so "32 MCP tools" reflects user-facing tools only. This is a
documentation-only release with no code or behavior changes.

## v0.8.5 (2026-07-21)

### Security: auxiliary file and directory permissions hardened (SH-12892)

v0.8.4 hardened `sessions.db` itself; this release extends the same owner-only
treatment to everything else LoreConvo writes under `~/.loreconvo/`. The data
directory is now created with mode 0700, and `config.json` (both the tier
config in `core/config.py` and the onboarding config in `core/onboard_tool.py`)
plus the session-summarizer log file are chmod'd to 0600 on write. Files
created by an earlier version or under a permissive umask are corrected the
next time LoreConvo writes them.

### Fixed: spurious MCP compatibility warning (SH-12969)

The compatibility guard declared its tested MCP version as 1.27.2 while the
pinned dependency is 1.27.0, so the guard reported a version mismatch against
LoreConvo's own shipped pin. The constant now matches the pin and the warning
no longer fires on a correct install.

## v0.8.4 (2026-07-17)

### Added: Durable Pro license persistence

Your Pro license is now stored durably in a per-user file
(`~/.loreconvo/license.json`, owner-only permissions) instead of depending on an
environment variable being present in every shell. Once activated, Pro persists
across restarts and new sessions. The license is resolved in a stable order:
an environment variable takes precedence, then the file store, and a key
supplied via the environment is written through to the file store automatically
so it survives after the variable goes away. A short grace-period cache keeps
Pro working through brief license-validation outages.

Legacy installs that were granting Pro from an unverified local tier flag now
get a bounded 30-day grace window instead of indefinite access; after that a
verified key is required.

### Added: Automatic session capture on stop

LoreConvo now captures your session automatically when a Claude Code session is
halted mid-work, via a Stop hook, so context is saved even when you do not run a
manual save. The capture is overwritten by the normal end-of-session save when
the session closes cleanly.

## v0.8.3 (2026-07-15)

### Security: Updated click to 8.3.3 (CVE-2026-7246)

Bumped the `click` dependency from 8.3.1 to 8.3.3 to pick up the fix for
CVE-2026-7246. No functional or API changes; this is a security-only patch
release.

## v0.8.2 (2026-07-11)

### Fixed: Concurrent MCP clients no longer crash the server

Removed the single-instance PID lock (introduced incidentally in v0.8.0).
MCP clients that open more than one connection to the same server (some agent
frontends race parallel discovery threads at startup) previously hit a
RuntimeError crash-loop when the second connection arrived. LoreConvo now
relies on the same WAL + busy_timeout=10000ms concurrent-access protection
LoreDocs uses, so multiple simultaneous connections work. Covered by the new
`test_concurrent_instances.py`.

Also fixed pragma ordering in `_open_conn`: `busy_timeout` is now set before
the `journal_mode=WAL` switch, so the timeout covers the mode-switch pragma
under concurrent startup.

### Security: sessions.db file permissions hardened (SH-12873)

`sessions.db` is now chmod'd to owner-only permissions (0600) on every
connection open in `_open_conn`, so a database created or touched by an
earlier version (or a permissive umask) is corrected automatically.

### Fixed: idle watchdog survives a broken stderr (SH-12881)

The 5-minute idle watchdog no longer dies if its stderr pipe is closed when
it fires (e.g. the parent client already disconnected). The shutdown itself
proceeds normally.

### Removed

`scripts/rollback_anti_pattern_v080.py` -- the one-time rollback safety net
for the v0.8.0 anti-pattern tables. Those tables are a permanent feature as
of v0.8.1; the script was inert and nothing referenced it.

## v0.8.1 (2026-07-08)

### New: User-Controlled Session Durability (keep_forever)

Adds explicit session pinning so users can exclude sessions from automated
cleanup, closing the parity gap with Recall's "Durable Memory" tier (SH-11449).

**New MCP tool:** `pin_session(session_id, keep_forever=True)`
  - Pin a session to exclude it from automated cleanup.
  - Accepts bool, int (0/1), or string ("true"/"false"/"1"/"0") for keep_forever.
  - Returns `{"ok": True, "session_id": "...", "keep_forever": bool}`.
  - Returns `{"ok": False, "code": "feature_disabled", ...}` when pinning is
    disabled via LORECONVO_DISABLE_PINNING or config.json.

**New CLI command:** `loreconvo pin <session_id> [--unpin]`
  - Pin a session: `loreconvo pin <uuid>`
  - Unpin a session: `loreconvo pin <uuid> --unpin`
  - Exit codes: 0 = success, 1 = user error, 2 = DB error.

**New CLI flag:** `loreconvo save --permanent`
  - Save and immediately pin the session in one step.

**Schema change:** `keep_forever INTEGER NOT NULL DEFAULT 0` column added to
  the `sessions` table. Migration runs automatically on first startup.
  All existing sessions read as `keep_forever=False` (DEFAULT 0).

**Enforcement:** A `sessions_prunable` view (rows where `keep_forever=0`) with
  an INSTEAD OF DELETE trigger is the primary enforcement layer. All cleanup
  paths route through this view. A BEFORE DELETE trigger on `sessions` is a
  secondary defense-in-depth for raw-SQL tooling.

**Pinning disable (three-tier rollback):**
  - Tier 1: Set `LORECONVO_DISABLE_PINNING=1` (shell users).
  - Tier 2: Write `{"pinning_enabled": false}` to `~/.loreconvo/config.json`
    (managed marketplace users without shell access).
  - Tier 3: `pip install loreconvo==0.8.0` (PyPI users only).

**Downgrade instructions:** If you downgrade to 0.8.0 and a tool issues
  bare `DELETE FROM sessions` (bypassing the view), run:
  `scripts/loreconvo_0.8.1_downgrade.sql`
  Back up `sessions.db` first. After running, keep_forever=1 sessions lose
  protection. See the script header for full details.

**inspect_sessions:** Single-session detail now includes `keep_forever` (0 or 1).

**auto_load hook:** Pinned sessions receive a +1 scoring bonus (user-curation
  signal), same weight as artifact presence.

**Architecture:** SH-11664 / SH-12733 (r6 APPROVED_WITH_OPEN_HIGHS, 4 rounds).

---

## v0.8.0 (2026-06-26)

### New: Anti-Pattern Storage

Tag past sessions as anti-patterns so you and your agents can surface known
failure modes before repeating them.

**Three new MCP tools:**

- `get_anti_patterns([topic], [limit], [project])` -- Retrieve sessions tagged
  as anti-patterns. Call this at session start or before a tricky task to see
  what has failed before. Filter by keyword (`topic`) or project slug.
  Returns session ID, title, date, summary, decisions, and open questions for
  each match. Tagging is sparse by design, so FTS5 results may be slightly
  under-complete when `topic` is supplied -- the `truncated` field signals this.

- `tag_as_anti_pattern(session_id, source, reason)` -- Mark a session as an
  anti-pattern. Idempotent: tagging an already-tagged session is safe.
  Rate-limited to 20 calls per window to prevent bulk misuse.

- `untag_anti_pattern(session_id, source, reason)` -- Remove an anti-pattern
  tag. Idempotent. Both tag and untag record an audit entry so you can see the
  full tagging history for any session.

**Database changes:** Three new tables added automatically on first startup
after upgrade -- no manual migration needed:
- `anti_pattern_sessions` -- which sessions are tagged and when
- `anti_pattern_audit_log` -- full audit trail of every tag/untag operation
- `anti_pattern_rate_state` -- rate-limit state per caller

**Schema validation at startup:** LoreConvo now validates the anti-pattern
table schema on startup and exits immediately if a mismatch is detected
(protects against partial upgrades). Use the `--dry-run-validate` flag to run
just this check without starting the server: exit 0 = schema OK, exit 1 = mismatch.

**Duplicate server prevention:** A PID lockfile (`~/.loreconvo/server.pid`)
prevents two server instances from sharing the same database simultaneously.
If you launch a second server against the same database, it exits with an error
pointing to the running process ID. The lockfile is cleaned up automatically on
exit.

**Rollback:** `rollback_anti_pattern_v080.py` drops the three anti-pattern
tables and reverts to v0.7.5 schema. Back up `sessions.db` first; rolling back
discards all anti-pattern tags permanently.

32 MCP tools, 8 CLI commands.

---

(Earlier changelog entries not included; see git log for full history.)
