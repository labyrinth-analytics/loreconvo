# LoreConvo v0.13.2

[![LoreConvo MCP server](https://mcprush.com/badge/loreconvo-mcp/card.svg)](https://mcprush.com/to/loreconvo-mcp?ref=badge)
[![labyrinth-analytics/loreconvo MCP server](https://glama.ai/mcp/servers/labyrinth-analytics/loreconvo/badges/score.svg)](https://glama.ai/mcp/servers/labyrinth-analytics/loreconvo)

Your memory follows your identity, not your tool — with your consent.

LoreConvo is the only AI memory that carries your context across Claude Code, Cowork, Codex, Cursor, and Hermes Agent. One install, one memory, everywhere you code.

> Install directly from Claude Code's plugin marketplace, or from PyPI (https://pypi.org/project/loreconvo/). LoreConvo needs uv; see https://docs.astral.sh/uv/getting-started/installation/

## Why LoreConvo?

### Works wherever you work

LoreConvo works across Claude Code, Cowork, Cursor, Codex, Antigravity, and Hermes -- the same memory
layer, no matter which client you reach for. When you switch mid-project, your
context travels with you automatically.

Most tools wall off memory by machine or workspace. LoreConvo stores everything
locally in a SQLite database you own, and surfaces it wherever you are. Capture
happens two ways: explicitly via the save tools, or automatically at session end
if you install the optional hooks. Either way, you can inspect, edit, or delete
any memory at any time.

### You control what gets saved

LoreConvo puts you in control: automatic capture only runs if you choose to install the session hooks, every save is inspectable, and you can delete sessions via the delete_session MCP tool.

Every memory shows you exactly where it came from — which surface captured it, when, what project context it belongs to, and which skill generated it. No mystery. Full provenance.

### Your memory stays on your machine

LoreConvo stores everything in a SQLite database on your own machine. Your data stays local unless you explicitly enable optional AI summarization (off by default) by choosing a provider and a model (`LORECONVO_SUMMARIZER_API_TYPE`, `LORECONVO_SUMMARIZER_MODEL` and `LORECONVO_SUMMARIZER_API_KEY`; see INSTALL.md, "Choosing a summarizer provider"). Nothing is sent until you choose. All summarization (background summaries, post-turn capture and `save_session(summarize=True)`) then goes only to the provider you chose: Anthropic, OpenAI, OpenRouter, an OpenAI-compatible endpoint, or a model on your own computer through Ollama. `gemma4` is the local model we tested; run `ollama pull gemma4` first. LoreConvo never reads the generic `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`. No cloud accounts. No vendor with access to your session history.

Your sessions live in `~/.loreconvo/sessions.db` -- a file you own, can back up, and can delete whenever you want.

### Structured memory, not raw transcripts

LoreConvo captures two types of memory for each session:

- **Episodic memory:** what happened -- summaries, artifacts created, open questions left behind
- **Semantic memory:** what was decided -- stable conclusions about the project that persist across sessions

Together these give Claude a structured, searchable record of your project's history, not just a pile of chat transcripts.

## Conversation text

Starting with version 0.12.0, LoreConvo also stores the text of your
conversations (what you typed and what the assistant replied) in the local
database, so search can find details a summary leaves out. Text is captured for
sessions recorded by the Claude Code and Cowork hooks and, from version 0.13.1,
for sessions you save from inside Codex. Cursor, Hermes and Antigravity
sessions are saved as summaries only for now.

- **What is not stored:** tool calls, tool results, shell/slash-command
  output, the assistant's thinking and system reminders are excluded. Only
  your messages and the assistant's text replies are kept.
- **It stays on your machine.** Team export, import and the Anthropic export
  do not include it.
- **Known secret formats** (API keys, tokens, private key blocks) are replaced
  with `[REDACTED]` before storage. This is pattern matching; it does not
  recognize every sensitive thing you might paste.
- **Size:** roughly 50 to 70 KB per session.
- **Which sessions get text:** Claude Code hook-captured sessions, and past
  sessions added through backfill (see below). Sessions saved by hand from
  Chat, Codex, Cursor or Hermes are summary-only in this release.

Turn it off, delete what is stored, or add past sessions from the bypass CLI:

```
python -m loreconvo.cli verbatim status
python -m loreconvo.cli verbatim off
python -m loreconvo.cli verbatim delete --all
python -m loreconvo.cli verbatim backfill          # dry run
python -m loreconvo.cli verbatim backfill --apply  # write
```

You can also set `LORECONVO_VERBATIM_CAPTURE=0` to turn capture off. Turning
it off keeps text already stored until you delete it.

### What backfill can and cannot restore

`verbatim backfill` only restores text whose transcript is still on disk. It
reads the Claude Code transcript files under `~/.claude` (and the Cowork
session folder, which uses the same reader). Expectations:

- **Only surviving transcripts are used.** A session whose transcript is gone
  stays summary-only. The share recovered depends on how many transcripts
  your machine still has, so run the dry run first: it reports the exact
  counts and writes nothing.
- **Cowork sessions are eligible, but only when their transcript is found.**
  Backfill does not guess a transcript for a Cowork session; sessions with no
  known transcript are reported and skipped.
- **Sessions that already have text are skipped.** This includes sessions the
  hooks captured. Backfill never adds missing exchanges to a session that is
  already partly stored.
- **Backfill is refused while capture is off.** The dry run still works.
- **An explicit backfill brings back deleted text.** After `verbatim delete`,
  later captures do not store the text again, but `verbatim backfill --apply`
  restores it from the transcript if the transcript still exists.
- **Restored text is treated like captured text:** the same secret redaction
  applies, and tool calls, tool results and thinking stay excluded.

## Quick Start

One command to install:

```bash
bash install.sh
```

This creates a virtual environment, installs dependencies, and verifies everything works. No system Python changes, no manual pip commands.

**Using the Claude Agent SDK directly?** `git clone` the public repo and point the SDK's local-directory plugin loader at it -- the repo root is a self-contained plugin directory (`.claude-plugin/plugin.json` + `.mcp.json`). No separate SDK-installable bundle exists or is needed.

## Using LoreConvo

### Claude Code (Terminal)

**Start a session with the plugin loaded:**

```bash
claude --plugin-dir /path/to/loreconvo
```

**Or load it inside an existing session:**

```
/plugin add /path/to/loreconvo
```

Replace `/path/to/loreconvo` with wherever you saved the source folder.

After making code changes, use `/reload-plugins` to refresh without restarting.

Once loaded, Claude has access to all <!-- mcp-tool-count:user_facing -->43<!-- /mcp-tool-count --> LoreConvo MCP tools automatically. Ask Claude to "save this session" or "recall what we discussed about X" and it will use the tools on its own.

### Cowork (Desktop App)

1. Click the **+** button next to the prompt box
2. Select **Plugins**
3. Select **Add plugin**
4. Browse to the `loreconvo` source folder

**Important: Shared Database Access**

Cowork runs in a sandboxed VM and can't see your Mac's filesystem by default. To read sessions saved by Claude Code, ask Claude in Cowork:

> "Mount my ~/.loreconvo folder"

Once mounted, Cowork reads and writes to the same database as Claude Code. Sessions saved in Code appear instantly in Cowork.

### Claude Chat (Web)

In the Claude Desktop app, install the LoreConvo plugin so Chat and Home get the skills (see the Claude Desktop section in INSTALL.md). In a browser at claude.ai, Chat doesn't support plugins, so LoreConvo provides a one-command bridge. Run this in your terminal:

```bash
bash export-to-chat.sh
```

This exports your last session and copies it to your clipboard (macOS). Switch to Chat and paste (Cmd+V). Chat instantly has the context from your Code or Cowork session.

To search for a specific session:

```bash
bash export-to-chat.sh "tax prep"
```

## How It Works Across Surfaces

The core value of LoreConvo is that context persists across Claude surfaces automatically. Here is the full chain:

```
Claude Code  (~/.claude/settings.json via `claude mcp add`)
  |-- SessionEnd hook --> auto_save.py --> ~/.loreconvo/sessions.db
  |-- SessionStart hook <-- auto_load.py <-+
                                           |
Cursor       (.cursor/mcp.json) <--MCP-----+
Codex        (~/.codex/config.toml) <--MCP-+
Hermes Agent (~/.hermes/config.yaml) <-MCP-+
Cowork       (MCP-native execution env) <--+
  All surfaces: save_session / get_recent_sessions / search_sessions

Claude Chat (web)
  |-- export-to-chat.sh --> clipboard --> paste into Chat
```

**Claude Code** is the primary surface. The hooks run automatically:

- When a session ends, `auto_save.py` captures the conversation and saves a structured summary (decisions, artifacts, open questions, tags) to the local SQLite database.
- When a new session starts, `auto_load.py` queries the database, scores recent sessions by signal quality, and injects the most relevant context into the session as system context. Sessions with open questions and decisions score highest; low-signal sessions are filtered out. It also indexes any MEMORY.md found in the project directory (see [MEMORY.md Auto-Indexing](#memorymd-auto-indexing) below).

**Cursor** connects via `.cursor/mcp.json` in the project root -- the same MCP protocol as Claude Code. See INSTALL.md for setup details.

**OpenAI Codex** connects via `~/.codex/config.toml` using a `[mcp_servers.<name>]` section. See INSTALL.md for setup details.

**Hermes Agent** connects via `~/.hermes/config.yaml` under the `mcp_servers:` key. See INSTALL.md for setup details.

**Claude Chat** (web) does not support plugins. The `export-to-chat.sh` script bridges the gap: it exports your most recent session to your clipboard so you can paste it directly into Chat. This gives Chat the same context that Code would have loaded automatically.

The result: when you switch surfaces mid-project, you never have to re-explain what you were doing.

## Your Data is Always Available

LoreConvo works through MCP tools when they are available and falls back to bundled scripts automatically when they are not. Your sessions are safe regardless of MCP status -- the same save, search, and recall operations work either way. You do not need to configure anything; the plugin skill handles the switch silently.

## Project Workspaces

LoreConvo projects are persistent workspaces -- every session, decision, and artifact
from your work on a project is searchable from any Claude surface.

```python
# Create a project workspace
create_project("my-api", "REST API project", expected_skills=["openapi", "python"])

# Add persistent project instructions (optional)
create_project(
    "my-api",
    description="REST API project",
    instructions="Python 3.10+, SQLite only. No cloud dependencies. Deploy via Docker."
)

# See recent sessions, skill usage, and open questions for the project
get_project("my-api")

# Search scoped to the project
search_sessions("auth design", project="my-api")
```

**Project Instructions** (optional): When you create a project, you can store persistent instructions or constraints that Claude will see at session start. This is useful for enforcing project-wide standards without repeating them in every CLAUDE.md file. Instructions are displayed in the auto-load context before recent session summaries.

Used with [LoreDocs](https://github.com/labyrinth-analytics/loredocs), LoreConvo forms a
portable project workspace for all of Claude -- session memory AND structured knowledge,
entirely on your machine. Where cloud AI workspaces tie you to one ecosystem, the Lore
pair works across every Claude surface you already use.

## MEMORY.md Auto-Indexing

If your project has a `MEMORY.md` file, LoreConvo automatically indexes it at every session start. The contents become searchable alongside your regular sessions via `search_sessions`.

This means Claude can recall project conventions, team notes, or architectural decisions from MEMORY.md without you having to mention them. Search results from MEMORY.md are tagged `memory_md` and have `source='file_memory'` so you can tell them apart from regular session entries.

**Which directory is scanned?**

By default, LoreConvo scans the directory where Claude Code is running (the current working directory). To point it at a different directory, pass `LORECONVO_PROJECT_PATH` as an env flag in your `claude mcp add --scope user` command:

```bash
"--env=LORECONVO_PROJECT_PATH=/Users/YOUR_USERNAME/projects/my_project"
```

Replace `YOUR_USERNAME` and `my_project` with your actual values. Use the full absolute path -- do not use `~` or `$HOME`.

**Filtering MEMORY.md entries in search results**

To include MEMORY.md entries in a search, use `search_sessions` normally -- they appear automatically. To see only MEMORY.md entries, filter by tag:

> "Search LoreConvo sessions tagged memory_md for 'database conventions'."

The index is updated each time a session starts (idempotent -- no duplicates accumulate).

---

## Verify Installation

After installing, verify LoreConvo is working by asking Claude:

> "Run `get_recent_sessions` and show me the results."

If you see a list of sessions (or an empty list if this is your first time), LoreConvo is connected. If you get an error about missing tools, re-run `bash install.sh` and reload the plugin.

For hooks verification (Claude Code only):

> "Check if LoreConvo auto-loaded any context at the start of this session."

If the SessionStart hook is working, Claude will have received context from your recent sessions automatically.

## Recommended CLAUDE.md Setup

For the best experience, add the following snippet to your `~/.claude/CLAUDE.md` (global) or your project's `CLAUDE.md`. This tells Claude how to use LoreConvo consistently across sessions.

```markdown
## LoreConvo (persistent session memory)

At session start:
1. Call `get_recent_sessions` to check for recent context relevant to the current work.
2. Use this context to avoid re-explaining things already discussed in prior sessions.

During the session:
- If important decisions are made or domain knowledge is shared, note it for the session summary.

At session end:
- Call `save_session` with a summary of what was accomplished, key decisions, open questions,
  and any artifacts created. Use appropriate tags (e.g., project name, surface).
```

**For Cowork users:** Cowork does not run hooks automatically. Add instructions to call `get_recent_sessions` at session start and `save_session` at session end in your project CLAUDE.md. See [COWORK_RESTORE.md](COWORK_RESTORE.md) for details.

## Plans: Free vs Pro

LoreConvo is local-first and free to use. Pro ($8/mo) removes the session limit and
unlocks LLM-quality summaries, hybrid retrieval search, and cross-product linking.
Everything runs on your machine on either plan -- Pro adds no cloud component.

Free tier search: keyword (FTS5) + recency ordering.
Pro tier search: hybrid retrieval -- vector (BGE-small-en-v1.5), BM25 full-text, and
recency reranking combined via RRF fusion. Finds sessions by meaning, not just keywords.

| | Free | Pro ($8/mo) |
|---|---|---|
| Saved sessions | 50 | Unlimited |
| Full-text search (FTS5) | Yes | Yes |
| MEMORY.md auto-indexing | Yes | Yes |
| Project tagging, session linking, skill history | Yes | Yes |
| Auto-load / auto-save hooks | Yes | Yes |
| Local-first, no cloud, zero API costs | Yes | Yes |
| Related-session discovery | Keyword co-occurrence | Embedding-based (BGE-small-en-v1.5) |
| LLM async session summarization | -- | Yes (provider and model you choose, opt-in) |
| Hybrid retrieval: vector + BM25 + recency reranking (`rebuild_index`) | -- | Yes (Pro) |
| Cross-product document linking (`get_docs_for_session`, `session_link_doc`) | -- | Yes (automatic links also need LoreDocs Pro) |
| Team memory -- export/merge sessions across machines | -- | Yes |
| Anthropic managed-agent export (`export_for_anthropic`) | -- | Yes |

Check your current tier and usage with `get_tier`. Activate a Pro license with
`vault_set_tier`.

## Features

- **Automatic session capture**: Sessions save at session end and load at session start via Claude Code hooks -- no manual `save_session` call required
- **Cross-client memory**: Your context follows you across Claude Code, Cowork, Cursor, Codex, and Hermes -- not locked to one IDE or machine
- **Structured sessions**: Captures decisions, artifacts, open questions -- not just raw text; optional reasoning_notes field stores agent reasoning chains
- **Project organization**: Group sessions by project with expected skill sets
- **Skill tracking**: Record which skills were used for smart filtering
- **Persona tagging**: Hierarchical personas for agent-specific memory (e.g., `ron-bot:sql`)
- **Full-text search**: SQLite FTS5 for fast keyword search across all sessions
- **MEMORY.md auto-indexing**: Your project MEMORY.md is automatically indexed at session start and is searchable alongside regular sessions via `search_sessions`
- **LLM async session summarization (Pro)**: Auto-saved sessions are upgraded to LLM-quality summaries in the background using the provider and model you choose. Opt in by setting `LORECONVO_SUMMARIZER_API_TYPE`, `LORECONVO_SUMMARIZER_MODEL` and `LORECONVO_SUMMARIZER_API_KEY`. If your plugin install has Summarizer settings, fill those in instead. A daily cap (`LORECONVO_SUMMARIZER_DAILY_CAP`, default 100) prevents runaway API spend. Pro tier only. The choice applies to all three summarization paths and can also live in the `summarizer` section of `~/.loreconvo/config.json` (INSTALL.md, "Choosing a summarizer provider"). A misconfigured or incomplete choice fails closed: nothing is sent anywhere.
- **Embedding-based related session discovery (Pro)**: `get_related_sessions` automatically discovers sessions with similar content using BGE-small-en-v1.5 embeddings (cosine >= 0.75). Up to 10 bidirectional auto-links per save, same-project scoped. Free tier gets keyword co-occurrence links. Set `LORECONVO_EMBEDDING_LINKS=0` to disable embedding links.
- **Cross-product document linking (Pro)**: Automatically discovers and links the LoreDocs documents most relevant to any session, and vice versa. Uses two new tools: `get_docs_for_session` and `session_link_doc`. Both products must be installed. The two tools need LoreConvo Pro. Automatic links also need LoreDocs Pro, because they search the LoreDocs semantic index.
- **Configurable tool groups**: Choose which groups of tools your assistant sees (`core`, `memory`, `graph`, `agents`, `admin`) with the `configure_tools` tool or `LORECONVO_TOOL_GROUPS`. All groups are on by default. See [Tool Groups](docs/mcp_tool_catalog.md#tool-groups-v01020).
- **Local-first**: SQLite database, no cloud dependency, zero API costs

## Tiers

**Free - 50 sessions**
- Full feature set: auto-load, full-text search, tagging, session linking, export and import
- Local SQLite storage -- your data, your machine, no cloud account required
- Install from the Labyrinth Analytics plugin marketplace (see INSTALL.md)

**Pro - $8/month**
- Unlimited sessions
- Team memory: share sessions with teammates (local-first async export/import, no server required)
- Related session discovery and semantic search
- Anthropic managed-agents export
- LLM-quality session summarization in the background (async)

[Upgrade to Pro -- $8/month](https://buy.stripe.com/9B65kv1VOgk3ekr7VD7N600)

After checkout, your license key is emailed automatically to the address you used at checkout, usually within a few minutes. Questions: info@labyrinthanalyticsconsulting.com.

## MCP Tools

LoreConvo provides <!-- mcp-tool-count:user_facing -->43<!-- /mcp-tool-count --> MCP tools that Claude calls automatically during sessions.
The table below shows the most commonly used ones -- see [MCP Tool Catalog](docs/mcp_tool_catalog.md) for the complete reference.

| Tool | What it does |
|------|-------------|
| `save_session` | Save a session summary with decisions, artifacts, and tags |
| `get_recent_sessions` | List recent sessions, optionally filtered by surface |
| `get_session` | Retrieve a specific session by ID |
| `search_sessions` | Full-text search across all saved sessions |
| `get_context_for` | Pull relevant context for a topic (best for "recall" use) |
| `tag_session` | Add a persona tag to a session |
| `link_sessions` | Connect related sessions with a relationship type |
| `get_related_sessions` | Find sessions related to a given session |
| `create_project` | Create a named project with expected skills |
| `get_project` | Get project details and associated sessions |
| `list_projects` | List all projects |
| `get_skill_history` | See which sessions used a specific skill |
| `vault_suggest` | Proactive suggestions for relevant context to load |
| `get_tier` | Check current tier and license key status |
| `vault_set_tier` | Set the active tier (free or pro) |
| `export_sessions` | Export sessions to a portable JSON format |
| `import_sessions` | Import sessions from a previously exported JSON file |
| `consolidate_memories` | Merge related sessions into persistent memory entries (Recall) |
| `get_memory_digest` | Inject a condensed memory digest into the current session (Recall) |
| `set_session_expiry` | Mark a session to expire and be pruned after a given date |
| `delete_session` | Delete a session and export it to a portable JSON for archiving |
| `update_session` | Update session title, summary, and other metadata |
| `get_stats` | Show usage statistics (session count, surface breakdown) |
| `get_retrieval_health` | Read-only check that search finds your saved sessions (index health plus a self-retrieval probe; Pro adds the semantic arm) |
| `inspect_sessions` | Inspect session internals for debugging |
| `export_for_anthropic` | Export sessions in Anthropic managed-agent format (Pro) |
| `rebuild_index` | Rebuild the LanceDB semantic search index (Pro) |
| `rebuild_index_status` | Poll the status of an in-progress rebuild_index operation (Pro) |
| `loreconvo_onboard` | First-time setup wizard |
| `get_dream_log` | View the consolidation activity log |
| `get_docs_for_session` | Retrieve LoreDocs documents linked to a specific session (Pro) |
| `session_link_doc` | Manually create a link between a session and a LoreDocs document (Pro) |
| `pin_session` | Pin or unpin a session to exclude it from automated cleanup |
| `get_anti_patterns` | List sessions tagged as anti-patterns (approaches to avoid) |
| `tag_as_anti_pattern` | Tag a session as an anti-pattern so future recalls flag it |
| `untag_anti_pattern` | Remove an anti-pattern tag from a session |
| `save_memory_item` | Save a structured memory item: a decision, open question, or artifact |
| `query_memory_items` | Query structured memory items by type, project, status, and recency |
| `transition_memory_item` | Move a memory item through its lifecycle (retire, answer, wont-answer) |
| `update_memory_item` | Correct a memory item's title, body, tags, or metadata, or move it between projects |
| `configure_agent_context` | Store or update a named topic config so an agent auto-loads targeted context at session start |
| `inject_agent_context` | Return targeted session context for an agent, using stored or call-time topics |
| `graph_session_map` | Export a Mermaid knowledge graph of sessions and their links |
| `run_correcting_dream` | Propose corrections for open decisions and questions that later sessions overtook (Pro; dry run by default; needs your own summarizer backend and key) |
| `list_dream_proposals` | List pending correcting-dream proposals with their verbatim evidence quote |
| `resolve_dream_proposal` | Apply or dismiss one proposal; nothing changes until you apply |

## Correcting-dream pass (Pro, optional, proposal-only)

`run_correcting_dream` asks the summarizer backend YOU configured whether an open decision or open question was contradicted, answered or duplicated by a later stored session. It records proposals only; no memory item changes until you call `resolve_dream_proposal` with `apply`. Each proposal carries a verbatim quote that is checked against the stored session text, and `apply` re-checks it.

- **Nothing calls an LLM without a backend and key you configured.** The default is a dry run that makes no request and names the backend host.
- **A real run (`dry_run=false`) sends session excerpts to that backend**, one request per item (at most 10 per run), with your key. Secret redaction is best-effort, not a guarantee.
- **Cost is not capped.** Billing is by tokens at your provider's rates. A run is bounded to 120 seconds and 10 requests; repeated runs are not limited. A server that trickles bytes can hold one request past the deadline.
- CLI: `python -m loreconvo.cli run-correcting-dream`, `list-dream-proposals`, `resolve-dream-proposal`.

## Requirements

- Python 3.11-3.14
- macOS or Linux
- `mcp` and `click` (auto-installed by `install.sh`)

## Data and Privacy

LoreConvo is **local-first**. All data lives in `~/.loreconvo/sessions.db` on your machine.

- **Data collected:** Session titles, summaries, tags, surface identifiers, project names, and skill names you provide when saving. No telemetry, usage analytics, or identifiers are collected automatically.
- **Storage:** SQLite database at `~/.loreconvo/sessions.db`. No cloud storage. Override the path with the `LORECONVO_DB` environment variable.
- **Third-party sharing:** None by default. Data leaves your machine only if you enable optional AI summarization. Choosing a provider and model sends a bounded, secret-redacted transcript excerpt or summary to that provider under your key. Background summaries (Pro), post-turn capture (Pro) and `save_session(summarize=True)` go only to the provider you chose (Anthropic, OpenAI, OpenRouter, an OpenAI-compatible endpoint or a local Ollama server), under `LORECONVO_SUMMARIZER_API_KEY`. (Deprecated: until the date in the CHANGELOG, setting only `LORECONVO_ANTHROPIC_API_KEY` still summarizes with Anthropic Haiku, with a notice on every run.) With a model on your own computer the text goes only to that local service; with a remote provider a redacted excerpt goes to that provider and its data-handling terms apply. Redaction is best effort. The generic `ANTHROPIC_API_KEY` and `OPENAI_API_KEY` are never read. Leave every key unset and everything stays local.
- **Network calls:** At MCP server startup LoreConvo fetches the license revocation list (a static public file at `https://labyrinthanalyticsconsulting.com/revocations.lrl`) in a background thread, at most once per 24 hours. This is a plain GET: no license key, email, purchase ID, or machine identifier is sent, and a failed fetch is ignored. This check is part of license validation and cannot be switched off in settings. It sends nothing that identifies you or your license; like any web request, the server host can see your IP address. If the file cannot be reached, nothing changes and the product keeps working.
- **Retention:** Data is kept in your local .loreconvo/ directory. Use the `set_session_expiry` MCP tool to set a TTL for automatic cleanup, or `delete_session` to manually delete sessions.
- **Contact:** info@labyrinthanalyticsconsulting.com

Full privacy policy: https://labyrinthanalyticsconsulting.com/privacy

## Troubleshooting

**MCP tools not showing up in Claude Code?**
Make sure you ran `bash install.sh` first. The `.venv` must exist with dependencies installed.

**"No module named 'mcp'" error?**
The `.mcp.json` points to `.venv/bin/python3` inside the plugin folder. If you moved the folder, re-run `bash install.sh`.

**Cowork can't see sessions saved in Code?**
Ask Claude to "mount my ~/.loreconvo folder" so Cowork can access the shared database.

## Fallback Script (Direct DB Access)

If the MCP server is unreachable (e.g., in scheduled tasks or automation scripts), `scripts/save_to_loreconvo.py` provides the same core operations directly against the SQLite database.

```bash
# Save a session
python scripts/save_to_loreconvo.py \
    --title "Daily QA run" \
    --surface "qa" \
    --summary "Ran full test suite. All passing." \
    --tags '["qa", "automated"]'

# Read recent sessions
python scripts/save_to_loreconvo.py --read --limit 5

# Filter by surface
python scripts/save_to_loreconvo.py --read --surface code --limit 3

# Search sessions
python scripts/save_to_loreconvo.py --search "tax pipeline"

# Update a saved session in place, or delete one
python scripts/save_to_loreconvo.py --update-session <session-id> --summary "Revised summary"
python scripts/save_to_loreconvo.py --delete-session <session-id> --confirm

# Link a session to a LoreDocs document, and list a session's links
python scripts/save_to_loreconvo.py --session-link-doc <session-id> --doc-id <doc-id> --vault-id <vault-id>
python scripts/save_to_loreconvo.py --docs-for-session <session-id>

# Correcting-dream pass (Pro): dry run by default (add --execute to run), then list proposals
python scripts/save_to_loreconvo.py --run-correcting-dream --project <project>
python scripts/save_to_loreconvo.py --list-dream-proposals --project <project>
```

Run `python scripts/save_to_loreconvo.py --help` for every option.

The script auto-discovers the database at `~/.loreconvo/sessions.db` (or pass `--db-path` explicitly). It generates proper UUIDs and writes the same schema as the MCP `save_session` tool.

## What's New

<!-- WHATS_NEW:START -->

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

<!-- WHATS_NEW:END -->

See the full [changelog](docs/CHANGELOG.md) for the complete release history.

## License

Business Source License 1.1 (BSL 1.1) - Labyrinth Analytics Consulting

Free for personal/non-commercial use (up to 50 sessions). Commercial use requires
a paid license. Converts to Apache 2.0 on 2030-03-31. See [LICENSE](LICENSE) for details.

mcp-name: io.github.labyrinth-analytics/loreconvo
