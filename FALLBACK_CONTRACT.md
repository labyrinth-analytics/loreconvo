# LoreConvo Fallback Contract

`scripts/save_to_loreconvo.py` is a direct-SQLite fallback for when the
LoreConvo MCP server is unreachable (e.g. scheduled tasks, batch scripts, an
MCP client outage). This document is the canonical, per-product statement of
what the fallback guarantees relative to the MCP server -- read it before
relying on the fallback in place of the MCP tools.

## Tier-(a) operations (the "emergency read path")

These fallback flags cover the read path an agent needs to keep working
while the MCP server is down:

| MCP tool | Fallback | Notes |
|---|---|---|
| `get_recent_sessions` | `--read` | Lists recent sessions. |
| `get_session` | `--read-id SESSION_ID` | One session's full metadata + content, including `previous_summary` when set. |
| `search_sessions` (keyword) | `--search QUERY` | FTS5, same as MCP. |
| `search_sessions` (semantic) | `--search QUERY --semantic` | Pro tier only. |
| `get_skill_history` | `--skill-history --skill-name NAME` | Sessions that used a skill. |
| `inspect_sessions` | `--inspect [--search|--tag-filter|--surface|--since] [--show-stats]` | Stored-session listing with filters. |
| `get_stats` | `--stats` | Usage dashboard incl. hook_saves_failing. |
| `graph_session_map` | `--graph --graph-session-id ID \| --graph-project NAME` | Mermaid graph; mermaid on stdout, errors on stderr. |
| `get_dream_log` | `--dream-log [--project P] [--surface S]` | Consolidation log entries + digest status. |
| `get_related_sessions` | `--related --related-session-id ID` | Pro only; free tier exits 1 with an upgrade message. |
| `get_memory_digest` | `--digest --project P [--surface S]` | Prints the digest markdown; no_digest exits 1. |
| `get_context_for` | `--context-for --context-topic TOPIC` | Trust-framed excerpts (SH-13436 boundary), same as MCP. |
| `query_memory_items` | `--query-memory-items [--memory-item-type T] [--project P] [--memory-item-status S] [--memory-item-artifact-type A] [--memory-item-days N] [--memory-item-limit N] [--memory-item-superseded {true,false}] [--memory-item-chain-for ID]` | Structured decisions/questions/artifacts; result JSON on stdout. `--memory-item-superseded false` hides superseded decisions, `true` returns only them; `--memory-item-chain-for ID` returns that decision's supersession chain, oldest to newest. |
| `verbatim status` (no MCP tool) | `--verbatim status` | Shows whether conversation text is stored, and how much. Three-surface parity exception (SH-106224): the switch, delete and backfill have no MCP tool by design. |
| `verbatim on` / `off` (no MCP tool) | `--verbatim on` / `--verbatim off` | Sets the `verbatim_capture` switch in `config.json`. `off` keeps already-stored text. |
| `verbatim delete` (no MCP tool) | `--verbatim-delete SESSION_ID\|all` | Deletes stored conversation text for one session (`--verbatim-delete <id>`) or every session (`--verbatim-delete all`). Summaries are not touched. |
| `verbatim backfill` (no MCP tool) | `--verbatim-backfill [--apply]` | Stores conversation text for past sessions whose transcript survives on disk. Dry run unless `--apply`; resumable; refuses when capture is off. |

Keyword search and `--read-id` predate this contract; `--semantic` and the
`LORECONVO_DB` env-var precedence fix are what this contract adds. The
observability read ops (SH-101927) and the Pro-search / digest / context
read ops (SH-101929/101930) extend it. `query_memory_items` (SH-102285)
extends it further. Every op delegates to the
same `SessionDatabase` methods the MCP server uses -- the fallback is a
second caller of that logic, never a second implementation of it.

## Write-side operations (out of the emergency read path)

The export/import ops (SH-101928) are second callers of the shared-core
`SessionDatabase` payload methods, not part of the tier-(a) read path:

| MCP tool | Fallback | Notes |
|---|---|---|
| `export_sessions` | `--export [--format json\|jsonl] [--output FILE]` | Writes a file or prints the payload. |
| `import_sessions` | `--import-file FILE [--on-conflict skip\|replace] [--dry-run]` | DB write; error summary on stderr. |
| `export_for_anthropic` | `--anthropic-export [--output FILE]` | Pro only; free tier exits 1 with an upgrade message. |
| `consolidate_memories` | `--consolidate --project P [--surface S]` | DB write; result JSON on stdout. |
| `save_memory_item` | `--save-memory-item --memory-item-type T --memory-item-title TITLE [--memory-item-body B] [--session-id ID] [--project P] [--memory-item-tags JSON] [--memory-item-metadata JSON] [--memory-item-external-id ID] [--memory-item-artifact-type A] [--memory-item-valid-from ISO] [--memory-item-valid-until ISO] [--memory-item-supersedes ID]` | DB write; result JSON on stdout. `--memory-item-supersedes ID` retires the named active decision and links it to the new one in one transaction. |
| `transition_memory_item` | `--transition-memory-item --memory-item-id ID --memory-item-transition T [--memory-item-reason R] [--closing-session-id ID] [--memory-item-superseded-by ID]` | DB write; result JSON on stdout. `--memory-item-transition` accepts `retire`, `reinstate`, `answer`, `wont-answer`. `reinstate` returns a retired decision to active and is refused with `newer_epoch_exists` when a newer epoch exists; `--memory-item-superseded-by ID` (with `retire`) retires and links in one transaction. |
| `update_session` | `--update-session SESSION_ID [--title T] [--summary S] [--project P] [--surface S] [--tags JSON] [--decisions JSON] [--artifacts JSON] [--open-questions JSON]` | DB write in place, never a new row; only supplied fields change; result JSON on stdout, exit 1 on error. Same `SessionDatabase.update_session_payload` as MCP. |
| `delete_session` | `--delete-session SESSION_ID --confirm` | DB write; refuses without `--confirm` and for pinned sessions; result JSON on stdout, exit 1 on error. Same `SessionDatabase.delete_session_payload` as MCP. |
| `session_link_doc` | `--session-link-doc SESSION_ID --doc-id D --vault-id V` | Pro only. Writes a manual link into the LoreDocs DB; result JSON on stdout, exit 1 when `ok` is false (no Pro license, doc/vault missing, LoreDocs absent). Same `loredocs_bridge.session_link_doc_payload` as MCP. |
| `get_docs_for_session` | `--docs-for-session SESSION_ID [--limit N]` | Read; result JSON on stdout, exit 1 when LoreDocs is absent or unreachable. Same `loredocs_bridge.docs_for_session_payload` as MCP. |
| `run_correcting_dream` | `--run-correcting-dream --project P [--max-items N] [--execute]` | Dry run by default (no network, no writes); `--execute` stores proposals. Result JSON on stdout, exit 1 on `ok: false`. Same `correcting_dream.run` as MCP. |
| `list_dream_proposals` | `--list-dream-proposals --project P [--include-stale]` | Read; result JSON on stdout, exit 1 on `ok: false`. Same `correcting_dream.list_proposals` as MCP. |
| `resolve_dream_proposal` | `--resolve-dream-proposal PROPOSAL_ID --project P --decision apply\|dismiss` | DB write; result JSON on stdout, exit 1 on `ok: false`. Same `correcting_dream.resolve` as MCP. |
| `update_memory_item` | `--update-memory-item --memory-item-id ID [--memory-item-title T] [--memory-item-body B] [--memory-item-tags JSON] [--memory-item-metadata JSON] [--new-project P --allow-project-change] [--memory-item-valid-from ISO] [--memory-item-valid-until ISO]` | DB write; result JSON on stdout. Omitting a valid flag leaves it unchanged; an empty string (`''`) clears it. Refused with `newer_epoch_exists` on a non-latest epoch. |
| `backfill_decisions` (no MCP tool) | `--backfill-decisions [--project P] [--apply]` | Mirrors legacy session `decisions` into `memory_items` under epoch identity (SH-108211). Dry run by default (reports `would_create`, writes nothing); `--apply` takes an integrity-checked backup of `sessions.db` first and refuses to continue if that fails. Sessions are processed oldest first (`start_date`, then `id`) so an old session never reopens a superseded decision; a re-run creates 0. Never edits `sessions`. |

## Guaranteed invariants

1. **A set-but-unresolvable `LORECONVO_DB` is a hard error, never a silent
   fall-through.** If `LORECONVO_DB` is set but the path does not resolve to
   an existing database, every operation exits `1` with an error on stderr
   and **no rows on stdout** -- it will not silently answer from another
   corpus (auto-discovery of a Cowork mount or `~/.loreconvo/`). Fix the
   path, unset the variable, or pass `--db-path` explicitly.
2. **`--semantic` degrades, it never crashes.** Without Pro extras (or off
   the Pro tier), `--semantic` prints an upgrade tip to stderr and falls
   through to an ordinary keyword search on stdout. Tip and results are
   never interleaved on the same stream.
3. **DB discovery precedence:** `--db-path` (explicit) > `LORECONVO_DB` (env
   override) > Cowork VM mount > `~/.loreconvo/sessions.db`. This matches
   the MCP server's own resolution.
4. **External-tool and expired sessions are hidden by default, as in MCP**
   (SH-105345). `--read` and `--search` hide external-tool sessions (unless
   `--include-external` on `--search`, or
   `LORECONVO_EXTERNAL_TOOL_EXCLUSION=0`) and expired sessions (unless
   `--include-expired` on `--search`). The rule is
   `storage_core.session_visibility_clause`. `--project` filters `--read`
   and `--search` with the same normalization as MCP, and `--inspect`
   refuses it (SH-105354). `--expires-at clear` clears an expiry, like MCP
   `set_session_expiry(expires_at=None)`. `--read` calls the shared recent-session
   accessor: internal periodic/file_memory captures are excluded and the default
   30-day window and ordering match MCP. Surface/tag filters apply before the
   requested limit. Keyword search uses the shared relevance-ranked accessor;
   the existing LIKE fallback remains available if the FTS index is damaged.
   CLI expiry updates require an explicit timestamp or `clear`; omitting
   `--expires-at` is an argument error and does not change the stored expiry.
5. **Fallback commands never clear `hook_failure.json`** (SH-105345). Only
   a hook's own successful bootstrap removes the marker, so `--stats`
   reports the same `hook_saves_failing` value as MCP `get_stats`.

## Drift guard

`tests/test_fallback_mcp_parity.py` asserts the fallback and the MCP server
agree on every tier-(a) operation against the same corpus, plus both
invariants above. Run per-product:

```
.venv/bin/python -m pytest ron_skills/loreconvo/tests/test_fallback_mcp_parity.py
```

## Out of scope

Session-save (`save_to_loreconvo.py` with no mode flag) and the write-side
ops named in the section above are not part of this contract's parity
guard -- they predate it or landed as write-side extensions and are not
covered by the tier-(a) drift guard. The tier-(a) observability read ops
added by SH-101927 are exercised by test_fallback_t3_surfaces.py, which
asserts each op against a shared database. That is not the same thing as a
cross-surface agreement guard: test_fallback_mcp_parity.py compares fallback
output to MCP tool output, and it does not yet cover these ops.
