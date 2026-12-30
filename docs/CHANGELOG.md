# LoreConvo Changelog

What changed in each release, written for users (not developers).

---

## v0.13.2 (2026-12-29)

### Before you upgrade

- **Linking a session to a LoreDocs document by hand now needs LoreConvo Pro**
  everywhere. The documentation always listed `session_link_doc` as a Pro tool,
  but the MCP server and the fallback script did not check for it. Links you
  already made are kept. Linking sessions to each other is still free.
- **Hermes users with a Pro key:** Hermes now uses only the key set in the
  active Hermes profile. If Hermes was picking up a key saved by another
  LoreConvo install, set `LORECONVO_PRO` in that profile's `.env` file.
- **If you built something that reads LoreConvo's replies:** more tools now put
  a short marker before and after text that comes from saved sessions. Allow for
  it if you compare that text with an exact value. Exports, the fallback script
  and the CLI are unchanged.

### Added

- Periodic snapshots for the Claude Code plugin. Set
  `LORECONVO_CAPTURE_INTERVAL` to a number of tool calls, for example `25`, and
  LoreConvo saves the running session every that many calls. It is off by
  default. INSTALL.md, "Periodic Snapshots", explains what it costs to leave on.

### Changed

- Text recalled from old sessions is now marked as past notes, not instructions,
  in more tools and in Hermes. This helps your assistant avoid acting on
  something an old session happened to say. The marker is also much shorter, so
  recalled text uses less of your context.
- In Hermes, `vault_suggest` no longer asks for Pro. It is free, as it already
  was elsewhere.
- Hermes now lists only the tools it can run. Deleting a session and the
  correcting-dream tools never worked there, so they are no longer offered. They
  still work through the MCP server.

### Fixed

- **Hermes: saved details could be lost.** In earlier versions, saving a session
  from Hermes could drop its decisions, files, open questions, dates and notes,
  and `save_memory_item` could report success but store an empty item. Both now
  save everything. Details lost this way cannot be recovered, so check anything
  important you saved from Hermes. Other clients were not affected.
- Hermes: eleven tools that had stopped working are back, including
  `update_session`, `link_sessions`, `create_project` and `query_memory_items`.
- Hermes: search and recall tools now follow the filters and limits you give
  them. An option a tool does not support returns an error instead of being
  ignored.
- Hermes now waits up to five seconds for unfinished saves when it closes.
- Decisions from a session saved with a date but no timezone, such as
  `2026-12-28`, are now tracked and shown with the right status. The date is
  read as your local time. To add decisions from sessions you already saved, go
  to the LoreConvo plugin folder
  (`~/.claude/plugins/cache/labyrinth-analytics-claude-plugins/loreconvo/0.13.2`)
  and run
  `uvx --from loreconvo==0.13.2 python scripts/save_to_loreconvo.py --backfill-decisions`.
  That only shows a count. Run it again with `--apply` to add them; it makes a
  backup of your database first.
- When you resume a session that already had an AI summary, LoreConvo now writes
  a new one that covers the new messages. Before, the summary was replaced with
  basic text and never redone. A session with no new messages is not summarized
  again, so you are not charged for the same summary twice.
- Reaching your daily summary limit no longer counts as a failed attempt, so
  those sessions can still get a summary later.
- Pro: automatic memory consolidation at the end of a session now runs. It is
  off unless you set `LORECONVO_PROACTIVE_MIN_SIGNALS`; before this release it
  stopped with an error every time. Sessions without a project can now be
  consolidated too.
- Projects in folders with capital letters in their name now load their past
  sessions, digest and instructions when a session starts. Before, LoreConvo
  could save those sessions but not find them again at the next start. Sessions
  you already saved are found again after you upgrade. If you had the same
  project under two spellings, they are now one project.

## v0.13.1 (2026-12-21)

### Added

- Pro: a correcting-dream pass checks your open decisions and open questions
  against sessions saved later. It suggests which ones were reversed, answered,
  dropped or duplicated, and quotes the session text behind each suggestion.
  Nothing changes until you apply a suggestion. Dry run is the default and makes
  no request. A real run sends session excerpts to the summarizer backend you
  configured, using your key. Runs are limited to 10 requests and 120 seconds,
  and the cost is not capped. Listing and dismissing or applying suggestions
  work on every tier. The MCP tools are `run_correcting_dream`,
  `list_dream_proposals` and `resolve_dream_proposal`; the CLI commands are
  `run-correcting-dream`, `list-dream-proposals` and `resolve-dream-proposal`.
  See the README section "Correcting-dream pass" and the CLI reference.
- LoreConvo now checks once at startup whether a newer version has been
  released. If one has, it writes a single line to the server log that shows
  how to update your version pin. The check is a plain request to PyPI and
  sends no information about you. It runs in the background, so it never slows
  startup. To turn it off, set `LORECONVO_DISABLE_UPDATE_CHECK=1`. INSTALL.md,
  "Update check", has the details.
- Conversation text is now captured for Codex sessions too. When you save a
  session from inside Codex, LoreConvo reads that Codex conversation and stores
  its text, through the MCP tools, the CLI, the session hooks and the fallback
  script alike; `verbatim backfill` can add it for Codex sessions saved
  earlier. Antigravity capture is not switched on yet and will follow in a
  later release.
- The fallback script can now update a saved session in place, delete a
  session, link sessions to LoreDocs documents, and run the correcting-dream
  pass, matching the MCP tools.

### Changed

- Summaries need an explicit provider and model. Set
  `LORECONVO_SUMMARIZER_API_TYPE` (`anthropic`, `openai`, `openrouter`,
  `ollama` or `openai-compatible`) and `LORECONVO_SUMMARIZER_MODEL`, plus a key
  where the provider needs one. A partial or conflicting setting sends nothing.
  If you only set `LORECONVO_ANTHROPIC_API_KEY`, summaries keep working as
  before but log a deprecation warning; that fallback ends no earlier than
  2027-03-21. INSTALL.md, "Choosing a summarizer provider", has the details.
- Hermes users: each Hermes profile now gets its own session store by
  default. Your existing sessions are not deleted. To keep using the shared
  store, set `LORECONVO_HERMES_SHARED_STORE=1`, or follow "Migrating from the
  shared store" in INSTALL.md.
- The built-in local summarizer (`ollama-local`) now uses the `gemma4` model by
  default. Run `ollama pull gemma4` first, or set your own model.
- Rebuilding the semantic search index is now incremental: unchanged sessions
  are reused instead of re-embedded, so large stores rebuild much faster and
  finish completely.
- The licence check for revoked Pro keys now always runs at startup. The
  `LORE_REVOCATION_REFRESH` setting is no longer read.
- Install and troubleshooting commands shown by LoreConvo now name an exact
  version instead of installing whatever is newest.

### Fixed

- The local summarizer no longer times out on long sessions, and custom
  summarizer backends can now turn model thinking off and set the context
  size.
- Summaries are no longer cut off part way through. A reply that hits the
  length limit is rejected and the original text is kept instead.
- A save made by an agent briefing can no longer overwrite a session's real
  summary with a briefing-only one.
- Secret redaction now catches temporary AWS access key IDs (the `ASIA`
  prefix) as well as permanent ones.
- Recall now correctly hides a decision that was later replaced, even when
  newer sessions mention it.

## v0.13.0 (2026-11-27)

### Added

- New `get_retrieval_health` tool, with a matching `--health` option on the
  fallback script, checks that search can find what you saved. It works
  offline and changes nothing. Free covers keyword search; Pro can also check
  semantic search.
- Open questions you record in a session are now tracked. Once you mark one
  answered or won't-answer, it stops showing up when you recall context
  (ask for resolved questions to see them again). LoreConvo can also point
  out questions that a later session seems to have settled. A backfill
  command, which starts as a dry run, brings in questions from sessions you
  saved before this release.
- Pro: choose which provider writes background session summaries. Anthropic
  stays the default. You can also use a local Ollama model or your own
  OpenAI-compatible endpoint. A configuration that is wrong or incomplete
  sends nothing and never falls back to another provider. INSTALL.md,
  "Choosing a summarizer provider", explains the setup.
- Pro license keys can now be revoked. Every release includes the current
  revocation list, so a revoked key stops working once you install a release
  that lists it. When the server starts, LoreConvo also
  downloads a small public revocation list from
  labyrinthanalyticsconsulting.com in the background, at most once a day.
  Nothing about you, your license or your sessions is sent. To stop the daily
  download, set `LORE_REVOCATION_REFRESH=0`.
- If an older setup saved sessions with a surface name LoreConvo no longer
  accepts, a one-time migration script can convert them. It starts as a dry
  run and takes a verified backup before it changes anything.

### Changed

- `save_session` and `update_session` now accept only the surface values
  `code`, `chat` and `cowork`. Any other value returns an error straight away
  instead of being saved.

### Fixed

- Lore Pro license keys that were pasted or printed into a session are now
  redacted before they are stored. To clean up keys saved before this
  release, run `loreconvo-scan-secrets` (it starts as a dry run).
- The Anthropic memory export now matches Anthropic's current Managed Agents
  memory format.
- Asking `consolidate_memories` for a mode that isn't available now returns a
  clear error instead of quietly running a different mode.
- Text from the summarizer is cleaned of hidden control and formatting
  characters, and conversation excerpts are redacted before they are sent for
  summarizing.
- Summaries from reasoning models are read correctly, and a model that runs
  out of budget before writing a summary is now reported.
- The health check no longer leaves extra database files next to an idle
  store.

## v0.12.1 (2026-11-20)

### Fixed

- LoreConvo no longer fails to start on Windows when it creates its database
  for the first time. Version 0.12.0 stopped at startup on new Windows
  installs.
- Conversation-text capture and backfill now work on Windows.

## v0.12.0 (2026-11-19)

### Added

- Search and project context can include matching text from conversations
  captured by supported hooks. Capture is on by default when those hooks are
  used; an MCP-only installation does not install capture hooks. Only user
  messages and assistant text replies are captured, with known secret formats
  redacted before local storage. Tool calls, tool results, shell/slash-command
  output, the assistant's thinking and system reminders are excluded.
  Matching passages keep the search term in view, are marked as untrusted
  conversation content, and respect project, tag and date filters.
- Set `LORECONVO_VERBATIM_CAPTURE=0` to stop new capture. Maintenance controls
  can inspect, delete or backfill captured text; backfill starts as a dry run.
  Turning capture off leaves existing text in place. Deleted text stays
  deleted: later captures do not store it again, and only a backfill you run
  yourself brings it back. Deleting captured text preserves saved summaries.
  Team export/import and export for Anthropic omit captured conversation text.
- Transcripts are read only from approved locations, as regular files opened
  read-only.
- `save_session` can record the calling tool's own conversation id
  (`external_session_id` with `external_surface`), so its transcript can be
  found later. Unknown surfaces are refused.
### Changed

- `search_sessions`, `get_session` and `get_recent_sessions` now mark stored
  summaries, decisions, open questions and notes as untrusted recalled
  content, as `get_context_for` already did. If you compare these fields to
  exact text, remove the marker first.
- A few session tools now take their optional parameters by name only. MCP
  clients always pass names and are unaffected.

### Fixed

- New databases and hook-created storage use private file permissions.
- Session-end hooks get 30 seconds to finish instead of 5.
- `export-to-chat.sh` reports a failed export as a failure instead of saying
  there was nothing to export.
- Automatic links to LoreDocs respect the shared document cap during
  concurrent saves and preserve manual links.

## v0.11.1 (2026-11-10)

### Added

- All session tools that accept a `session_id` parameter now also accept
  `lore_session_id` as an alias. This works around bridges (such as the one
  Claude Cowork uses) that strip arguments named `session_id` in transit.
  If you pass both, they must match. The `export_for_anthropic` tool
  similarly accepts `lore_session_ids` as an alias for `session_ids`. No
  existing call needs to change -- the original parameter name still works.

## v0.11.0 (2026-11-06)

### Added

- Secrets (AWS keys; standalone provider keys from Anthropic, OpenAI,
  GitHub, and Slack; API keys, passwords and tokens of 16 or more
  characters written as `name=value` or `name: value`; bearer tokens; JWTs;
  PEM private keys) are
  now automatically redacted before anything is saved, before
  a summary is sent to Claude for summarization, and before results are
  returned -- across saved sessions and memory items. A new maintenance
  command, `loreconvo-scan-secrets`, can scan and clean up anything saved
  before this update (dry-run by default). Pro users should run
  `rebuild_index` afterwards so the semantic search index is cleaned too.
  If it finds a match, rotate that credential -- redacting it here does not
  invalidate it elsewhere.

### Fixed

- Deleted and expired sessions no longer linger in Pro semantic search
  results. If you used semantic search before this update, run
  `rebuild_index` once to clear out any old entries.
- Agent context now stays within the requested project. Consolidation status
  is available when viewing a project without selecting a surface.
- The Python fallback now matches recent-session filtering and search ranking.
  Expiry changes require an explicit timestamp or a request to clear it.

## v0.10.20 (2026-10-26)

### Added

- You can now choose which groups of LoreConvo tools your AI assistant sees.
  Fewer tools means less clutter in the assistant's tool list and less
  context used. Use the new `configure_tools` tool, the
  `LORECONVO_TOOL_GROUPS` environment variable, or a `tool_groups` setting in
  `~/.loreconvo/config.json`. Changes apply after a restart. By default every
  group stays on, so nothing changes unless you opt in.

### Fixed

- Related-session links created by earlier versions between sessions in
  different projects are now removed automatically on first start. v0.10.19
  stopped new cross-project links; this cleans up the old ones. Links you
  created yourself are not touched. No action needed.
- Hermes users: LoreConvo tools that previously failed when called from
  Hermes now work, including export, onboarding, anti-pattern tagging and
  related-session lookup. Hermes now tells you when a tool is only available
  through the MCP server, and its built-in instructions use the current tool
  names.
- Pro: background session summaries now run when you have set
  `LORECONVO_ANTHROPIC_API_KEY`. They never started on databases set up by the
  normal install, so sessions kept their quick heuristic summary. **If you set
  that key on Pro (for example only for `summarize=True`), LoreConvo will now
  also send new session text to the Anthropic API in the background to write
  summaries**, up to 100 a day by default (`LORECONVO_SUMMARIZER_DAILY_CAP`).
  Unset the key to keep everything local.
- After your assistant closes normally, `~/.loreconvo/sessions.db` now holds
  every session on its own, so copying that one file to another machine brings
  them with it. Previously, sessions saved through the MCP server could stay in
  a side file (`sessions.db-wal`), so a copy of `sessions.db` alone could arrive
  empty. If LoreConvo is still running or was force-killed, copy the
  `sessions.db-wal` file too.
- The Python fallback script now matches the MCP tools more closely: `--search`
  and `--read` hide external-tool and expired sessions by default (on
  `--search`, add `--include-external` or `--include-expired` to show them),
  `--project` now actually filters `--search` and `--read` (it was accepted
  and ignored; `--inspect` now rejects it with an error instead), `--expires-at clear` removes an expiry, and the script no
  longer erases the record that session-saving hooks are failing.
- `python -m loreconvo.cli stats` now shows whether hook saves are failing,
  like the `get_stats` tool.

### Changed

- **Hermes catalog tool names changed.** If you call LoreConvo tools from Hermes
  workflows or scripts, two names changed: `loreconvo_get_context` is now
  `loreconvo_get_context_for`, and `loreconvo_save_memory` is now
  `loreconvo_save_memory_item`. The old names return an error. `loreconvo_search_sessions`
  is unchanged. This is because the catalog now exposes the full tool set by name
  rather than a fixed three-tool subset.
- **LoreConvo now requires Python 3.11 or newer.** Python 3.10 reaches end of
  life this month, and the security fixes below need 3.11. If you are on 3.10,
  stay on v0.10.19 until you upgrade Python.
- Automatic summaries (`save_session` with `summarize=True`) and turn capture
  now use only `LORECONVO_ANTHROPIC_API_KEY`. Earlier versions also picked up
  a general `ANTHROPIC_API_KEY` set for other tools, which could send session
  text to the Anthropic API when you had not configured LoreConvo to do so.
  **If you use either feature, set `LORECONVO_ANTHROPIC_API_KEY`.** Without it,
  LoreConvo stays local-only.

### Security

- Updated the embedding library and its image-handling dependency (Pillow) to
  versions that fix 37 published vulnerabilities. LoreConvo only embeds text,
  so the affected image code was not used, but the library was loaded.

## v0.10.19 (2026-10-23)

### Fixed

- Related-session suggestions and automatic links no longer connect sessions
  from different projects. Before this fix, two sessions in different projects
  that happened to share several keywords could be linked, which exposed that
  a session existed and what it was about across projects (for example,
  separate client engagements). `get_related_sessions` (Pro) and the
  knowledge-graph export now only relate sessions within the same project.
  Automatic links already created before this update are not removed.
- Links created automatically from the LoreDocs side (for example, when a
  LoreDocs document save links it to a related session) now appear in
  `get_docs_for_session` and `graph_session_map`. Previously only links
  created from the LoreConvo side were shown. (Pro)

### Improved

- Installing LoreConvo as a Hermes memory provider no longer breaks when
  Hermes updates `click`, `cryptography` or `packaging`. These three
  dependencies now accept newer compatible versions instead of one exact
  version.

## v0.10.18 (2026-10-16)

### Security

- Updated the MCP library (`mcp[cli]`) from 1.28.1 to 1.30.0 to fix
  CVE-2026-59951. The startup compatibility check now expects 1.30.0, so
  correctly updated installs no longer show a false version-mismatch warning.

### Docs

- INSTALL now points to the public plugin marketplace and lists the correct
  tool count (40).

## v0.10.17 (2026-10-15)

### Improved: rebuild_index no longer blocks the server

The semantic index rebuild (`rebuild_index`) now runs in the background. The
tool returns immediately with a status handle, and the server stays fully
responsive to all other tools while the rebuild runs. A new
`rebuild_index_status` tool shows live progress (phase, session count,
percentage, elapsed time). Rebuilds also run faster.

The rebuild response now lists how many sessions were excluded and why
(external tool sessions, periodic snapshots, skill-file content, etc.), so
you can verify that `indexed + excluded == total` from the response alone.

Interrupting a rebuild (closing the terminal, killing the process) no longer
leaves a partial index -- the new index is built in a temporary location and
swapped in atomically only on success.

`get_stats` now shows how many sessions are in the semantic index under
`semantic_index.sessions_indexed` (Pro tier).

### Fixed: project names spelled two ways now match

Sessions saved under slightly different spellings of the same project name
(for example, differing only in case or underscores) were split into separate
groups, so `get_context_for`, `search_sessions`, and `get_recent_sessions`
returned only some of them. Project names are now normalized when saved and
when searched, and existing sessions are normalized automatically the first
time the server starts after you upgrade.

### Fixed: search finds more partial-word matches

Partial-word (prefix) matching now applies to words up to 10 characters long
(previously 7), so searching for the start of a longer word finds sessions
that contain the full word. Compound names like `snake_case` identifiers are
no longer over-expanded, which keeps exact matches near the top.

### Fixed: get_context_for finds camelCase topics again

`get_context_for` with a topic like `autoSave` once again finds sessions that
mention the words separately ("auto ... save"), matching what
`search_sessions` returns for the same query.

### Fixed: vault_suggest all-time results

When `vault_suggest` widened its search to all time because recent sessions
had no suggestions, it returned the recent-window results under an all-time
label. It now returns the actual all-time results.

`vault_suggest` also no longer stops at the recent window when the only
suggestions there are skill gaps; it widens the window to find sessions worth
revisiting.

### Improved: lower memory use with semantic search (Pro)

The embedding model used by semantic search is now loaded once per process
and shared, instead of once per database connection, so long-running
sessions use noticeably less memory.

### Improved: clearer tool descriptions

The `search_sessions`, `get_memory_digest`, and `vault_suggest` tool
descriptions now explain when to use semantic versus keyword search, how
prefix matching behaves, and that the memory digest is built from sessions.

## v0.10.16 (2026-10-05)

### Fixed: plugin MCP server now starts

The Claude Code plugin MCP server was broken in 0.10.14 and 0.10.15: the
MCP server stack was moved to an optional extra, but the launch command
was not updated, so the server crashed on startup. The launch command now
installs the server stack correctly. If you were affected, update to
0.10.16 and reload your plugins.

### Fixed: Hermes memory-write mirroring in non-primary sessions

Memory writes from Hermes cron, flush, and subagent contexts were incorrectly
being mirrored to LoreConvo alongside primary session writes. Only primary
Hermes sessions should write to LoreConvo. This is now enforced.

## v0.10.15 (2026-10-02)

### Changed: click 8.4.2

Routine dependency bump.

## v0.10.14 (2026-10-02)

### Changed: slimmer base install

MCP server is now optional: `pip install loreconvo[server]` to get it back.
Base install is leaner for non-server use cases. cryptography bumped to 50.0.1.

## v0.10.13 (2026-10-02)

### Added: Hermes Agent memory provider integration

LoreConvo is now available as a memory provider for Hermes Agent via
`hermes plugins install loreconvo`. The provider wraps LoreConvo's existing
session store, so Hermes users share the same sessions, search, and
structured memory as their Claude Code sessions.

Activate with `hermes memory setup` -> select LoreConvo, or set
`memory.provider: loreconvo` in `config.yaml`.

Includes three tools: `loreconvo_search_sessions`,
`loreconvo_get_context`, and `loreconvo_save_memory`.

### Changed: packaging pin 25.0 -> 26.0

Bumped `packaging` dependency from 25.0 to 26.0 for compatibility with
Hermes Agent's managed environment. No behavioral change -- the package is
used only for internal version comparisons.
## v0.10.12 (2026-09-24)

### Added

- Structured memory items (decisions, open questions, and similar records)
  can now be created, searched, updated, and closed from the fallback script
  when the LoreConvo MCP server is unreachable. Session reads through the
  fallback also include the previous-summary field when one is set. These
  match the MCP tools of the same names.
- The package now carries the metadata the official MCP Server Registry
  requires, so LoreConvo can be listed there and installed by MCP clients that
  browse the registry.

### Changed

- License keys for Pro are now delivered automatically within a few minutes of
  checkout. Documentation previously said one business day.

## v0.10.11 (2026-09-21)

### Added

- If the LoreConvo MCP server is unreachable, the fallback script can now do
  much more than save and search. Twelve operations that previously required
  the MCP server work directly from the command line: browse and filter your
  stored sessions, view usage stats and consolidation history, render a
  session graph, export and import your data, and on Pro, related-session
  search, memory digests, and topic context retrieval. Each one calls the same
  underlying code the MCP server uses, so results match.

### Changed

- Session summaries and reasoning notes saved directly through the
  `save_session` tool can now be up to 15,000 characters, and each
  decision or open question up to 2,000 characters, before being
  shortened. Oversized fields still end with a clear
  "[TRUNCATED: field exceeds N chars]" note instead of stopping
  mid-sentence. Automatic session-capture hooks keep their previous,
  tighter limits.

### Fixed

- When a saved session field is longer than the storage limit, the stored
  record now ends with a clear "[TRUNCATED: field exceeds N chars]" note
  instead of stopping mid-sentence with no explanation.

## v0.10.10 (2026-09-15)

### Fixed

- Session export/import preserves exclusions, pinning, expiry, and summary
  history. Session exports do not include separate memory items or session links.
- You can update existing sessions when the Free plan is full. Tag-filtered
  search returns matching results beyond the first unfiltered page, and saving
  an unchanged summary preserves the previous distinct summary.
- Memory digests respect session exclusions and expiry. Older digests need to
  be consolidated again before they can be recalled.
- Opt-in post-turn capture now runs from both plugin and package installs,
  recognizes Pro licenses, and avoids repeating successfully processed work.

## v0.10.9 (2026-09-05)

### Fixed: session auto-capture no longer overwrites a save you already made

If you (or an agent) explicitly saved a rich session summary, the
background auto-capture that runs when a session ends or is compacted
could, in rare timing cases, silently replace it with a shallow one --
losing the detail you saved. Auto-capture now checks for an existing
explicit save first and leaves it alone. A new diagnostic script is
included to scan an existing database for sessions this may have already
affected.

### Added: the fallback script can now do semantic search, and follows a documented contract

If the LoreConvo MCP server is unreachable, the fallback command-line
script (`save_to_loreconvo.py`) can now run a semantic search (Pro),
matching what the MCP tools already do. If you set `LORECONVO_DB` to point
the fallback at a specific database and that path doesn't actually exist,
the fallback now stops with a clear error instead of silently searching
somewhere else. See `FALLBACK_CONTRACT.md` in the LoreConvo install for
exactly what the fallback guarantees and how it's kept in sync with the
MCP server.

### Fixed: session chains no longer pull in unrelated sessions automatically

Asking for a session's chain (`get_session_chain`) now follows only the
links you explicitly made by default, instead of also following
automatically-generated "related session" links -- so one deliberate link
no longer returns a large chain of loosely-related sessions you never
asked to connect. Pass `include_auto` if you want the old, broader
behavior.

### Changed: long session fields are now capped everywhere they're written

Session summaries, decisions, and open questions saved directly through
the MCP tools are now length-capped the same way they already are when a
session ends normally, preventing unbounded growth from any write path.

### Documentation: Pro license key issuance

The README and install docs now set expectations for how you receive your
Pro license key after checkout.

## v0.10.8 (2026-09-02)

### Changed: Retrieved session content is now wrapped in a trust boundary everywhere, not just in Claude Code

Session content returned by the context-recall and agent-context tools is
now wrapped in the same untrusted-data delimiter already used by the
auto-load hook, so any MCP client -- not only Claude Code -- gets the same
framing/boundary-integrity protection when it reads recalled content back.
This is a defense-in-depth framing fix, not a claim to solve prompt
injection; nothing about the tools' inputs, outputs, or behavior otherwise
changes.

### Documentation: Using LoreConvo with the Claude Agent SDK

The README now explains how to load LoreConvo when you are building on the
Claude Agent SDK directly: clone the public repo and point the SDK's
local-directory plugin loader at it. The repo root is already a
self-contained plugin directory, so there is no separate SDK bundle to
install.

### Documentation: Two clarifications in the tool reference

The tool reference now states that updating a session without passing a
start date preserves the original one, and that reading a session back
returns its reasoning notes. Both behaviors shipped in v0.10.7 -- only the
documentation was missing.

## v0.10.7 (2026-08-28)

### Fixed: Updating a saved session no longer loses its original start date

When you saved new details onto an existing session (adding a summary,
decisions, or tags later in the day), the session's start date was quietly
reset instead of being kept. Updates now preserve the original start date
unless you explicitly provide a new one.

### Fixed: Reasoning notes were saved but couldn't be read back

Sessions saved with reasoning notes stored them correctly, but reading the
session back never included them. Reading a session now returns the
reasoning notes along with everything else.

### Fixed: Proactive consolidation's cooldown timer now works

For those using the opt-in proactive consolidation feature: the cooldown
that spaces out consolidation runs was looking in the wrong place for the
last run time, so it could run more often than your configured interval.
The cooldown is now enforced as configured.

### Fixed: Old leftover link rows are cleaned up automatically

Sessions deleted long ago (before stricter database rules were in place)
could leave behind orphaned "related sessions" link rows. LoreConvo now
sweeps these out automatically at startup -- a one-time cleanup that keeps
related-session results accurate. Nothing you saved is touched.

### Improved: Clearer feedback when a save option isn't formatted as a list

Saving from the command line with `--decisions`, `--artifacts`,
`--open-questions`, or `--tags` expects a JSON list. If you pass plain text
instead, the save still succeeds exactly as before, but you now get a
warning explaining the expected format instead of silence.

## v0.10.6 (2026-08-19)

### Fixed: Failure alerts could go silent during the exact outage they're meant to catch

If a save hook crashed early enough -- before it finished starting up -- no
failure was ever recorded, so the "automatic saving has stopped working"
alert stayed silent through the one situation it exists to catch. Save hooks
now record a failure through a backup path even when they die this early, so
the alert fires for every failure mode, not just the ones that get far
enough along to report on themselves.

## v0.10.5 (2026-08-16)

### New: Search sessions by date range

Ask "what did I work on last week" or "show me sessions from before August,"
and LoreConvo can now narrow the search to that window instead of returning
everything and leaving you to scroll for it. You don't need to know any tool
syntax -- just ask naturally, and the date range is resolved for you.

### Fixed: Cross-product linking now works on every install, not just dev machines

When you installed both LoreConvo and LoreDocs from the marketplace, linking
a session to a document always returned "unavailable." The two plugins run in
isolated environments, and LoreConvo was trying to import LoreDocs as a
Python package -- something that works on a dev machine with both pip-installed
but never on a real install. LoreConvo now reads the LoreDocs database
directly (the same approach LoreDocs already uses in the other direction),
so the linking tools work on every machine. The three failure conditions are
now distinguishable in the tool responses: "LoreDocs not installed,"
"installed but unreachable," and "schema too old," instead of all returning
the same opaque message.

### Fixed: Server info now reports the right version on a development install

If you run LoreConvo from a local checkout instead of a normal install, the
diagnostic info it reports about itself could silently be wrong -- it only
knew how to find your version number in one specific layout, and reported
nothing usable in the more common one. It now recognizes both.

## v0.10.4 (2026-08-14)

### Fixed: Session times are now consistent across your whole history

Older sessions recorded their times in your computer's local timezone, while
newer ones record UTC. With both in one database, sorting by "most recent"
could put sessions in the wrong order, and a date filter could skip sessions
saved near midnight.

Everything records UTC now. The first time you open your database after
upgrading, LoreConvo converts the older entries once, using your machine's
current offset. Entries whose stored value was never a real timestamp are left
exactly as they are rather than guessed at. Nothing is deleted, and there is
nothing you need to do.

### Fixed: Searching for a ticket number or any hyphenated term

In the fallback search script, a query like `SH-100406` was read as search
syntax instead of as text, so it either errored or came back empty. Hyphens,
colons and similar characters are now treated as part of the term you typed.

Adding a second word now narrows the search instead of emptying it. A two-word
query used to be matched as one exact phrase, so adding a word to an otherwise
good search could take you from several results to none.

### New: LoreConvo tells you when automatic saving has stopped working

If the save hook cannot run, the sessions it should have captured simply were
not there, and nothing said so. Asking LoreConvo about your server or your
stats now reports whether saving is currently failing, so a silent gap in your
history is something you can find out about instead of discovering later.

### Improved: A clearer next step when an import hits the free limit

Importing more sessions than the free tier allows now returns the upgrade link
along with the limit message, so you can see what the limit is and what to do
about it in one place.

---

## v0.10.3 (2026-08-11)

### New: Merge sessions that say the same thing

If you work on one thing across several sessions, the same decision tends to
get restated in each of them, and your project digest repeats it back to you
several times. When you build a digest you can now ask LoreConvo to merge
those near-duplicates first, so each point shows up once.

Just ask for it in conversation:

> "Rebuild the digest for my project, and merge the sessions that say the
> same thing."

There are two levels. `conservative` merges only sessions that are nearly
word-for-word repeats. `balanced` also merges ones that make the same point in
different words. If you want it on for every run, set
`LORECONVO_CONSOLIDATION_DEDUP=conservative` (or `balanced`) in your
environment.

This is off unless you ask for it, so nothing changes about your existing
digests until you turn it on. Merging is never silent: the result tells you
exactly which sessions were folded together and which one each was folded
into. Nothing is deleted -- your sessions are untouched, only the digest is
shorter.

### Fixed: A failed save could show up as an error in your session

LoreConvo saves your session automatically when it ends, and again before a
long conversation gets compacted. If that save failed -- most often because it
was downloading the package for the first time, or PyPI was briefly
unreachable -- the failure surfaced as an error in Claude Code, in a session
that was otherwise perfectly fine.

Now a failed save is just a lost save. It gets written to the LoreConvo hook
log and your session carries on normally. A memory tool should never be the
reason your session breaks.

### Fixed: Automatic capture summarized the same work twice

If you turned on post-turn capture (`LORECONVO_POST_TURN_CAPTURE=1`), the
background worker was not keeping track of what it had already done. Every
time it ran, it re-summarized everything still sitting in the queue. That
produced duplicate captures and burned through your daily capture allowance
faster than it should have. It now skips anything it has already handled.

### Fixed: The fallback save script ignored the Free tier limit

**Worth knowing if you are on the Free tier.** When the MCP server is not
available, LoreConvo falls back to a save script. That script was not checking
the 50-session Free limit, so saving through it let you go past 50 sessions
when saving the normal way would have stopped you.

The script now applies the same limit everywhere. If you had gone over 50 this
way, your sessions are all still there and nothing has been removed -- but new
saves will now tell you the limit is reached until you upgrade. Updating a
session you already saved is unaffected, since that does not add to the count.

## v0.10.2 (2026-08-09)

### Fixed: Commands that did not work when you followed them

A handful of places told you to run `loreconvo <something>` -- in an error
message, in `--help`, in INSTALL.md, and in the bundled skill. None of those
work. `loreconvo` starts the MCP server, so following any of them left you
with a server sitting there waiting instead of the command you wanted.

The commands themselves are fine. Only the way they were written down was
wrong. Run the bundled CLI like this:

```
python -m loreconvo.cli export --last --format markdown
python -m loreconvo.cli merge <file>
python -m loreconvo.cli inspect --delete <id>
```

The one you were most likely to hit is the deletion message: if you tried to
delete a memory through the Anthropic memory-tool integration, the error told
you to run a command that did nothing useful.

(If you have installed the separate `loreconvo-cli` package, that one *is* a
real command and works as `loreconvo-cli <command>`. It is a different tool
with a smaller command set.)

### Fixed: A tool was missing from the tool catalog

`graph_session_map`, added in v0.10.0, never made it into the MCP tool
catalog, and the catalog still said LoreConvo had 38 tools. It has 39. Both
fixed. The check that was supposed to catch this had been looking in the wrong
place, so it never ran; it does now.

## v0.10.1 (2026-08-09)

### Fixed: The v0.10.0 notes gave the wrong command

The v0.10.0 release notes and README told you to run `loreconvo license clear`.
That does not clear anything -- `loreconvo` is the MCP server, so the command
just starts a server and waits. The command you want is:

```
python -m loreconvo.cli license clear
```

Sorry for the confusion. Nothing changed in the software; only the
documentation was wrong.

## v0.10.0 (2026-08-09)

### New: See your session history as a diagram

The new **`graph_session_map`** tool draws a picture of how your sessions
connect. If you have been linking sessions together (with `link_sessions`),
this renders the whole web as a Mermaid diagram you can paste into any
Markdown editor, wiki, or docs site that supports Mermaid.

You can scope the diagram to a single project, start it from one session and
walk outward a set number of hops, or export everything. Useful when you want
to see the shape of a long-running project rather than read through it session
by session.

### New: Capture context as you work, not just at the end

LoreConvo can now take snapshots partway through a session instead of waiting
for the session to end. It queues a snapshot every 10 tool calls and processes
it in the background, so it does not slow down what you are doing. If a session
ends unexpectedly, the work up to the last snapshot is still saved.

This is **off by default**. To turn it on, set `LORECONVO_POST_TURN_CAPTURE=1`.
You can change how often it snapshots with `LORECONVO_TURN_CAPTURE_INTERVAL`
and put a ceiling on daily processing with
`LORECONVO_TURN_CAPTURE_MAX_CALLS_PER_DAY`.

### New: Clear your Pro license from the bundled fallback CLI

```
python -m loreconvo.cli license clear
```

Removes the stored Pro license key from this machine. If you have suite-wide
Pro shared with LoreDocs, add `--suite` to clear it from both. The command now
tells you when something could not be cleared rather than failing quietly.

This is part of the bundled fallback CLI, which is there for when the MCP
server is not available. Invoke it with `python -m loreconvo.cli` -- the
`loreconvo` command itself starts the MCP server, not the CLI. (The separate
`loreconvo-cli` package is a different product and does not include this
command.)

### Improved: Faster server startup

LoreConvo no longer opens the database when the server starts -- it waits until
the first tool call that actually needs it. Sessions that load the plugin but
never touch memory no longer pay for database setup.

### Fixed: False "your install is degraded" warning

If you installed LoreConvo from source with `install.sh` rather than
`pip install loreconvo`, every session hook printed a warning saying your
package was installed but broken, and told you to reinstall. Nothing was
actually wrong -- your sessions were being saved correctly the whole time, and
no reinstall was needed. LoreConvo now recognizes a source install as a normal
setup and stays quiet. The warning still appears when an installed package is
genuinely broken, which is what it was meant for.

### Fixed: Security update

Updated the `cryptography` dependency from 49.0.0 to 50.0.0 to pick up a fix
for CVE-2026-69247.

## v0.9.0 (2026-08-04)

### New: Structured memory items -- decisions, open questions, and artifacts

LoreConvo now tracks structured memory items alongside sessions. A memory item
is a single named thing you want to carry forward: a decision you made, a
question still open, or an artifact you produced. Four new tools cover the
full lifecycle:

- **`save_memory_item`** -- Save an item with a type (`decision`, `question`,
  or `artifact`), a body, optional tags, and an optional project name.
- **`query_memory_items`** -- Retrieve items by type, project, status (`active`,
  `retired`, `answered`, `wont_answer`), or recency.
- **`transition_memory_item`** -- Move an item to a terminal status: retire a
  decision that no longer applies, mark a question as answered, or record that
  a question will not be answered.
- **`update_memory_item`** -- Correct a title, body, or tag set on any item,
  or move it to a different project without losing its history.

Structured items appear in `get_memory_digest` output and survive session
consolidation. They have an explicit `status` field, so you can always tell
which questions are still open and which decisions are still in force.

### New: Agent context injection

Two new tools let agents configure and auto-load targeted topic context at
session start without scanning all recent sessions:

- **`configure_agent_context`** -- Store a named topic config for an agent
  (a set of search topics and context depth). The config persists across
  sessions so the agent does not need to pass topics on every call.
- **`inject_agent_context`** -- Return targeted session context for a named
  agent, using its stored config or call-time topic overrides.

This is intended for automated agent workflows where the same agent starts
many sessions and always needs context on the same topics.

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

### Docs: accurate MCP tool listing

The documentation now lists the correct number of MCP tools LoreConvo provides
(32, previously shown as 28) and includes four tools that were already available
but missing from the reference: pinning a session, and the anti-pattern tools
for tagging, untagging, and listing sessions to avoid. A reference to a tool
under an old name (`rebuild_semantic_index`) was corrected to its current name
(`rebuild_index`). This release only updates documentation; nothing changes in
how LoreConvo runs.

---

## v0.8.5 (2026-07-21)

### Security: file and folder permissions hardened

v0.8.4 locked down the session database itself. This release extends the same
owner-only protection to everything else LoreConvo keeps in `~/.loreconvo/`:
the folder is now created private to you, and your config files and the
session-summarizer log are set to owner-only permissions whenever they are
written. Files left readable by an earlier version, or by a permissive system
setting, are corrected automatically the next time LoreConvo writes them. No
action needed on your part.

### Fixed: spurious compatibility warning on startup

Some installs showed an MCP version-mismatch warning even though the shipped
version was correct: the compatibility check was comparing against the wrong
reference version. The warning no longer appears on a correct install.

---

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

---

## v0.8.2 (2026-07-11)

### Fixed: Concurrent MCP clients no longer crash the server

Removed the single-instance PID lock. MCP clients that open more than one
connection to the same server (some agent frontends race parallel discovery
threads at startup) previously hit a RuntimeError crash-loop when the second
connection arrived. LoreConvo now relies on the same WAL + busy_timeout
concurrent-access protection LoreDocs uses, so multiple simultaneous
connections work.

Also fixed pragma ordering in the database layer: `busy_timeout` is now set
before the WAL journal-mode switch, so the timeout protects the mode switch
itself under concurrent startup.

### Security: sessions.db file permissions hardened

`sessions.db` is now set to owner-only permissions (0600) every time a
connection opens, so a database created or touched by an earlier version (or
a permissive umask) is corrected automatically.

### Fixed: idle watchdog survives a broken stderr

The 5-minute idle watchdog no longer dies if its stderr pipe is closed when
it fires (e.g. the parent client already disconnected). The shutdown itself
proceeds normally.

### Removed

`scripts/rollback_anti_pattern_v080.py` -- the one-time rollback safety net
for the v0.8.0 anti-pattern tables. Those tables are a permanent feature as
of v0.8.1; the script was inert.

---

## v0.8.1 (2026-07-08)

### New: User-Controlled Session Durability (keep_forever)

Adds explicit session pinning so users can exclude sessions from automated
cleanup, closing the parity gap with Recall's "Durable Memory" tier.

**New MCP tool:** `pin_session(session_id, keep_forever=True)`
  - Pin a session to exclude it from automated cleanup.
  - Accepts bool, int (0/1), or string ("true"/"false"/"1"/"0") for keep_forever.
  - Returns `{"ok": True, "session_id": "...", "keep_forever": bool}`.
  - Returns `{"ok": False, "code": "feature_disabled", ...}` when pinning is
    disabled via LORECONVO_DISABLE_PINNING or config.json.

**New CLI command:** `loreconvo pin <session_id> [--unpin]`
  - Pin a session: `loreconvo pin <uuid>`
  - Unpin a session: `loreconvo pin <uuid> --unpin`

**New CLI flag:** `loreconvo save --permanent`
  - Save and immediately pin the session in one step.

**Schema change:** `keep_forever INTEGER NOT NULL DEFAULT 0` column added to
  the `sessions` table. Migration runs automatically on first startup.
  All existing sessions read as `keep_forever=False` (DEFAULT 0).

**Enforcement:** A `sessions_prunable` view (rows where `keep_forever=0`) with
  an INSTEAD OF DELETE trigger is the primary enforcement layer. A BEFORE
  DELETE trigger on `sessions` is a secondary defense-in-depth for raw-SQL tooling.

**auto_load hook:** Pinned sessions receive a +1 scoring bonus (user-curation
  signal), same weight as artifact presence.

---

## v0.8.0 (2026-06-26)

### New: Anti-Pattern Storage

Tag past sessions as anti-patterns so you and your agents can surface known
failure modes before repeating them.

**Three new MCP tools:**

- `get_anti_patterns([topic], [limit], [project])` -- Retrieve sessions tagged
  as anti-patterns. Call this at session start or before a tricky task to see
  what has failed before. Filter by keyword (`topic`) or project slug.

- `tag_as_anti_pattern(session_id, source, reason)` -- Mark a session as an
  anti-pattern. Idempotent. Rate-limited to 20 calls per window.

- `untag_anti_pattern(session_id, source, reason)` -- Remove an anti-pattern
  tag. Idempotent. Both tag and untag record audit entries.

**Database changes:** Three new tables added automatically on first startup
after upgrade -- no manual migration needed.

**Duplicate server prevention:** A PID lockfile (`~/.loreconvo/server.pid`)
prevents two server instances from sharing the same database simultaneously.

**Startup validation:** `--dry-run-validate` flag checks schema and exits
without starting the server (exit 0 = OK, exit 1 = mismatch).

**Rollback:** `rollback_anti_pattern_v080.py` removes the anti-pattern tables.
Back up `sessions.db` before running.

32 MCP tools, 8 CLI commands.

---

## v0.7.5

### Security

- **Dependency security updates.** `pydantic-settings` is upgraded from 2.13.1 to
  2.14.2, clearing a moderate-severity advisory (GHSA-4xgf-cpjx-pc3j). `idna` is
  upgraded from 3.11 to 3.15, clearing PYSEC-2026-215. All runtime dependencies
  remain exact-pinned.

### Docs

- Removed a deprecated Cowork-surface restore guide that leaked an internal
  filesystem path. The install-hook guide now uses a generic install-directory
  placeholder and correctly names the session database file (`sessions.db`).
  The schema diagram's version header and internal role names are updated to
  match the current release.

---

## v0.7.4

### Security

- **Dependency security updates.** `cryptography` is upgraded from 46.0.7 to 49.0.0,
  clearing an OpenSSL advisory (GHSA-537c-gmf6-5ccf). `starlette` is now pinned to
  1.3.1, which clears five advisories. All runtime dependencies are exact-pinned.
- **Transcript path validation.** The auto-save hook now verifies that the session
  transcript path resolves inside `~/.claude` before reading it, so a crafted path
  cannot point the reader somewhere else.

### Reliability

- **WAL journal-mode guardrail.** LoreConvo now detects and refuses to mix SQLite
  journal modes on the same database, avoiding a class of "database is locked" and
  integrity errors that could occur when a WAL-mode database was opened on an older
  code path. In-memory databases (which cannot use WAL) are exempt.

### Packaging

- License metadata migrated to SPDX form (`BUSL-1.1`); the build now requires
  setuptools >= 77.

### Docs

- The install guide adds Codex and Hermes MCP setup sections. The README adds a
  Free-vs-Pro plan comparison and removes stale team-tier wording.

---

## v0.7.3

Internal packaging release: prepared plugin metadata for the MCP plugin registry
submission. No user-facing functional changes.

---

## v0.7.2

### Fixes

- **No more "database is locked" errors from leaked server processes.** Some MCP
  clients keep a stdio server parked open instead of closing it, leaving a process
  that held the SQLite write lock. The idle-exit watchdog now defaults to 5 minutes
  (override with `LORECONVO_IDLE_TIMEOUT`) and connections wait briefly on contention
  instead of failing instantly, so transient locks resolve on their own.
- **Fixed a startup crash** caused by an internal journal-mode validation call that no
  longer existed.
- **Mid-session (PreCompact) saves are now correctly filed.** Sessions captured by the
  PreCompact hook are now namespaced to the right project and tagged with the agent
  name, instead of occasionally being saved un-namespaced.

### Improvements

- **Auto-save now captures open questions.** When a session is saved automatically, any
  unresolved questions are extracted heuristically so they surface in your next session.
- **Safer exports.** Export paths are validated to prevent writing outside the intended
  directory.
- **More predictable installs.** The Anthropic SDK is pinned (`anthropic==0.87.0`) and
  LoreConvo is verified against MCP Python SDK 1.27.2.
- **Better crash diagnostics.** Auto-save crash-recovery stubs are now tagged with the
  agent and run that produced them.

### Project

- **GitHub issue templates added.** Bug-report and feature-request forms (with a privacy
  reminder not to paste keys or private session contents) make reporting issues clearer.
- Documentation updates to the install guide, MCP tool catalog, and schema-migration notes.

---

## v0.7.1

### New Features

- **Cross-product session linking with LoreDocs (Pro).** LoreConvo Pro can now discover and display the LoreDocs documents most relevant to any session, and vice versa. When you save a session, LoreConvo automatically identifies the most semantically similar vault documents and links them. Two new MCP tools expose this: `get_docs_for_session` (see which LoreDocs documents relate to a session) and `session_link_doc` (manually create a session-to-document link). Cross-product linking requires both LoreConvo Pro and LoreDocs Pro to be installed, and can be disabled per-session via opt-out.

---

## v0.7.0

### New Features

- **LLM async session summarization (Pro).** LoreConvo now automatically upgrades
  auto-saved sessions from heuristic summaries to LLM-quality summaries in the
  background, using Claude Haiku. Set `LORECONVO_ANTHROPIC_API_KEY` to opt in.
  Summarization happens after your session ends, without blocking the hook.
  A daily cap (configurable via `LORECONVO_SUMMARIZER_DAILY_CAP`, default 100)
  prevents runaway API spend. Each session tracks its summary quality via a new
  `summary_source` field: `heuristic`, `summary_pending`, `claude_async`, or
  `permanently_heuristic` (after 5 failed retries). Pro tier only.

### Migrations

- No action required. LoreConvo migrates your database automatically the next time
  it starts after you upgrade. The v0.7.0 upgrade adds the `summary_source`,
  `summary_retry_count`, and `fallback_reason` columns to sessions and creates the
  `cap_state` and `schema_migration_log` tables that async summarization needs. The
  migration is idempotent and preserves all existing sessions.

---

## v0.6.1

### New Features

- **Embedding-based related session discovery (Pro).** `get_related_sessions` now
  returns a v2 response envelope (`{"version": 2, "sessions": [...]}`) where each
  session includes `link_type` and `shared_term_count` fields. Pro users get automatic
  embedding-based links using BGE-small-en-v1.5 (cosine >= 0.75, up to 10 bidirectional
  pairs per save, same-project scoped, circuit-breaker protected). Free tier: keyword
  co-occurrence links only. Deduplication: if the same session pair is linked by both
  co-occurrence and embedding, co-occurrence wins. To disable embedding links, set
  `LORECONVO_EMBEDDING_LINKS=0`.

- **Session version history (previous_summary).** Each time you update a saved session,
  LoreConvo now captures the prior summary before overwriting it. The previous summary is
  stored in a new `previous_summary` field on the session and returned by the `get_session`
  MCP tool. This is an audit field -- it is not indexed for search. Use it to see what
  context was captured before a mid-session save (for example, from the PreCompact hook)
  replaced the original summary.

- **reasoning_notes parameter for save_session.** You can now pass an optional
  `reasoning_notes` text field when saving a session. Use this to record the reasoning
  chain behind a decision -- why you made a particular choice, what alternatives were
  considered, or what constraints shaped the outcome. Reasoning notes are stored separately
  from the session summary and are not indexed for search.

---

## 2026-05-19 -- v0.6.0

### New Features

- **Memory Recall: LoreConvo now consolidates your sessions into a living memory digest.** When you call `consolidate_memories`, LoreConvo reads your recent sessions and synthesizes a compact digest of standing facts, open questions, and recurring themes -- so you can ask "what have I been working on?" and get a coherent answer instead of a wall of raw session text. The digest is automatically injected into your next Claude session via the SessionStart hook, so you pick up context without hunting through history.

- **Session expiry (TTL).** You can now set an expiration date on any session using `set_session_expiry`. Once expired, the session is excluded from search results, the recent sessions list, and auto-load context. This lets you mark short-lived context (like one-off debugging notes) as temporary without deleting it. Expired sessions remain in the database and can be queried explicitly if you need them.

- **Get Memory Digest and Get Dream Log tools.** Two new read tools complement `consolidate_memories`: `get_memory_digest` returns your current consolidated digest, and `get_dream_log` shows the consolidation log -- what was processed, when, and which sessions contributed. Useful for understanding what LoreConvo knows and when it last updated its summary.

### Bug Fixes

- **Expired sessions no longer surface in search or auto-load.** Previously, setting an expiry on a session had no effect on what appeared in search results or the auto-load context injected at session start. All three paths (search, `get_recent_sessions`, auto-load) now filter out expired sessions automatically.

---

## 2026-05-17 -- v0.5.1

### New Features

- **Opt-in session summarization via Claude API.** When saving a session with `save_session`, you can now pass `summarize=True` to have LoreConvo automatically compress your summary using Claude Haiku before storing it. Long session summaries that would otherwise bloat your context window are condensed to the key facts. This requires an `ANTHROPIC_API_KEY` in your environment; if the key is absent or the API call fails for any reason, the original summary is saved as-is. The feature is strictly opt-in -- nothing changes if you do not pass `summarize=True`.

---

## 2026-05-14 -- v0.5.0

### New Features

- **Semantic search for Pro users.** LoreConvo Pro now supports hybrid semantic search: your sessions are indexed with BGE-small embeddings and searched using a combination of vector similarity, BM25 full-text, and a recency decay reranker. In practice this means queries like "the auth bug we fixed last sprint" find the right session even if those exact words don't appear in the summary. If the semantic index isn't available, search falls back silently to FTS5. Install with `pip install loreconvo[pro]` to enable this feature.

- **Related session discovery (Pro).** LoreConvo now automatically detects sessions that are topically related by analyzing which keywords co-occur across your session history. The new `get_related_sessions` tool surfaces sessions you might want to pull in as context when starting a new conversation on a familiar topic. This runs without any external API calls -- it's purely local analysis of your existing session data.

- **Anthropic Managed Agents export (Pro).** A new `export_for_anthropic` tool exports your sessions in the format required by Anthropic's managed-agents memory API (`memory_20250818`). This makes LoreConvo usable as a drop-in memory backend for agents built on the Anthropic SDK. The export includes a `--days-back` option on the CLI (`loreconvo export anthropic-v1`) to control how far back the export reaches.

---

## 2026-04-18

### Bug Fixes

- **Search now returns accurate results for more query terms.** The fallback search script (`save_to_loreconvo.py --search`) was using slow keyword matching for all queries. It now uses LoreConvo's full-text search engine first, which is faster and understands word boundaries correctly. If your search term contains special characters that the full-text engine cannot parse (such as hyphenated words like "build-time"), the script automatically retries with keyword matching instead. You do not need to do anything differently -- searches just work better now.

### Improvements

- **Session timestamps are now stored in a consistent UTC format.** LoreConvo now saves all session timestamps as UTC ISO 8601 strings (for example: `2026-04-18T14:30:00Z`). This aligns with the format LoreDocs uses and prepares both products for future cross-product time comparisons and cloud sync. Existing sessions are not affected -- they were already recorded in UTC, just without the explicit timezone marker.

---

## 2026-04-13

### Improvements

- **Multi-word search now finds more results.** When you searched for two-word phrases like "stripe billing," LoreConvo was treating them as an exact phrase match -- so a session that mentioned "stripe" and "billing" in separate sentences would not show up. LoreConvo now treats each word as an independent search term and returns sessions that contain all the words anywhere in the text. This significantly improves recall for multi-word queries.

- **Faster database queries.** Three new indexes were added to the session database to speed up lookups by date, project, and persona. The query that lists all projects was also rewritten to use a single database call instead of one per project. No visible changes -- queries simply complete faster as your session count grows.

---

## 2026-04-08

### Bug Fixes

- **Sessions now save reliably in Cowork.** Previously, when running inside a Cowork VM, the fallback save script (`save_to_loreconvo.py`) could write sessions to a temporary directory that disappears when the VM ends -- meaning any session saved there was silently lost. The script now checks your persistent mounted data path first and only falls back to the local VM directory if no persistent path is found. If you have been running agents in Cowork and noticed sessions not appearing, update to this version and your sessions will persist correctly going forward.

---

## 2026-04-06

### Bug Fixes

- **Install script now correctly creates the `loreconvo` entry point.** If you cloned LoreConvo and ran `install.sh` on a fresh machine, the `loreconvo` command might not have been created, causing a "module not found" error. The installer now runs `pip install .` to install the full package and entry point binary. If you hit this issue before, delete your `.venv/` folder and run `bash install.sh` again.

- **Hook scripts now work after a fresh install.** The SessionStart and SessionEnd hooks (which auto-load and auto-save your Claude sessions) were silently failing if you installed by cloning the repo. This is because git does not preserve file execute permissions. The install script now explicitly sets the correct permissions. Auto-save and auto-load now work correctly after a fresh install without any manual steps.

---

## 2026-04-03

### New Features

- **License key validation for Pro tier.** Pro access now uses Ed25519-signed license keys instead of a simple environment variable. Free users are unaffected. If you have a license key, set it as your `LORECONVO_PRO` environment variable and LoreConvo validates it locally (no internet needed). Keys are product-scoped and expiry-checked.

- **Onboarding skill (`/lore-onboard`).** New built-in skill that walks you through verifying your LoreConvo installation. Run it in Claude Code or Cowork to check that the database, MCP tools, hooks, and plugin structure are all working. Useful after a fresh install or upgrade.

- **Onboard verification script.** A new `scripts/onboard_verify.py` script that checks your installation programmatically: database connectivity, tool count, hook presence, and plugin structure. Used by the onboarding skill.

### Improvements

- **Plugin defaults fixed.** The public plugin `.mcp.json` now ships with empty `LORECONVO_PRO` values (not "1"), so new users start on the free tier as intended. The internal development `.mcp.json` retains dev-mode access.

- **Session limit error message updated.** When free-tier users hit the 50-session limit, the error message now explains how to upgrade with a license key.

---

## 2026-04-01

### Improvements

- **Plugin onboarding UX.** Improved the first-run experience for new plugin installs. Clearer error messages when the database is not initialized.

- **Pipeline sync.** Internal pipeline integration improvements for the agent team (does not affect end users).

---

## 2026-03-31

### New Features

- **BSL 1.1 license.** LoreConvo is now licensed under the Business Source License 1.1. Free for personal and non-commercial use (up to 50 sessions). Converts to Apache 2.0 on 2030-03-31.

- **50-session free tier enforcement.** Free accounts can save up to 50 sessions. After that, `save_session` returns a friendly "limit_reached" message with a link to upgrade. Existing sessions are never deleted.

---

## 2026-03-29

### New Features

- **CLI entry point.** LoreConvo now has a full command-line interface with 7 commands: `save`, `list`, `search`, `export`, `skill-history`, `skills list`, and `stats`. See the [CLI Reference](cli_reference.md) for details.

- **Skills list command.** New `skills list` subcommand shows all distinct skills recorded in session memory, sorted by usage count.

### Improvements

- **Dependency pinning.** All dependencies are now pinned to exact versions in `requirements-lock.txt` for reproducible installs.

- **Security hardening.** Redacted API keys from reports, set up virtual environments for isolation, improved `.gitignore` coverage.

---

## 2026-03-25

### New Features

- **Renamed from ConvoVault to LoreConvo.** The product has a new name. All tool names, database paths, and documentation have been updated. If you were using ConvoVault, your existing data at `~/.loreconvo/sessions.db` is preserved.

### Improvements

- **Auto-load session scoring.** The SessionStart hook now scores recent sessions by signal quality: sessions with open questions (+3), key decisions (+2), and artifacts (+1) are prioritized. Low-signal sessions are filtered out. Output is capped at 4000 characters to avoid overwhelming Claude.

- **Vault suggest tool.** New `vault_suggest` MCP tool that proactively recommends which context to load based on open questions, key decisions, and skill gaps.

---

## Earlier Releases

LoreConvo v0.1.0-v0.2.0 established the core architecture: SQLite+FTS5 storage, 12 MCP tools, auto-save/auto-load hooks for Claude Code, and cross-surface support for Cowork and Chat.
