# LoreConvo MCP Tool Catalog

LoreConvo provides <!-- mcp-tool-count:user_facing -->43<!-- /mcp-tool-count --> MCP tools that Claude calls during your sessions. You do not need to call these directly -- Claude uses them automatically when you ask it to save, search, or recall session context. Detailed entries below cover the core tools; the Quick Reference table at the bottom lists all <!-- mcp-tool-count:user_facing -->43<!-- /mcp-tool-count -->.

This catalog explains what each tool does, when Claude uses it, and what parameters it accepts.

---

## Session Memory

### `save_session`

Save a session summary to persistent memory. Claude calls this at the end of a session (or when you ask it to save).

**When Claude uses it:** After a work session, when you say "save this session" or when the auto-save hook fires at session end.

**Parameters:**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `title` | text | yes | Short descriptive title for the session |
| `surface` | text | yes | Where this session ran: `code` (Claude Code), `chat` (Claude.ai Chat web), or `cowork` (Claude.ai Cowork project sessions). Use `chat` for standard claude.ai conversations; use `cowork` only for Cowork project-scoped sessions. |
| `summary` | text | yes | 2-3 paragraph narrative of what happened |
| `decisions` | list of text | no | Key decisions made during the session |
| `artifacts` | list of text | no | Files created or modified |
| `open_questions` | list of text | no | Unresolved questions to carry forward |
| `tags` | list of text | no | Freeform tags for categorization |
| `skills_used` | list of text | no | Skills invoked during the session |
| `project` | text | no | Project name to associate with |
| `start_date` | text | no | ISO 8601 start time (defaults to now). Read as local time if it has no timezone; a bare date means midnight, so give a time when you replace and re-decide something on the same day. |
| `end_date` | text | no | ISO 8601 end time |
| `summarize` | boolean | no | Pass `true` to compress the summary via the summarizer provider and model you chose before saving. Requires `LORECONVO_SUMMARIZER_API_TYPE`, `LORECONVO_SUMMARIZER_MODEL` and `LORECONVO_SUMMARIZER_API_KEY` (see INSTALL.md, "Choosing a summarizer provider"; the generic `ANTHROPIC_API_KEY` is not used). Defaults to `false`. Falls back to saving the raw summary if nothing is chosen or the API call fails. |
| `reasoning_notes` | text | no | Optional free-form text capturing the reasoning chain behind key decisions in this session -- why you made a particular choice, what alternatives were considered, or what constraints shaped the outcome. Stored separately from the summary. Not indexed for search. |

**Note on `start_date`:** When updating an existing session, omitting `start_date` preserves the original value. Pass an explicit `start_date` only if you need to overwrite it.

**Field length limits:** `save_session` enforces two caps on the stored content:

- `summary` and `reasoning_notes`: each limited to 15,000 characters.
- Each individual item in `decisions` and `open_questions`: limited to 2,000 characters per item. This is a per-item cap, not a per-list cap -- a list with 20 items can store up to 20 x 2,000 = 40,000 characters across the list, but any single item longer than 2,000 characters is cut at that point. Items in `artifacts` are not capped.

These are the caps for `save_session`, the direct save path. Sessions written by the optional automatic capture hook use tighter caps (8,000 and 500), because that path stores machine-generated transcript text rather than authored content.

If a value exceeds its cap, it is stored truncated and ends with a `[TRUNCATED: <field> exceeds <cap> chars]` marker, so a cut is always visible on recall. The marker is reserved inside the cap, so a stored value never exceeds the stated limit. The response also includes `"truncated": true` when any cap fired, but does not identify which field or item was affected. To keep entries within their caps: keep each `decisions` and `open_questions` entry to a short, self-contained claim (one sentence is usually enough). Use `summary` for narrative detail -- its 15,000-character budget is large enough for several paragraphs.

**Automatic secret redaction (v0.11.0+):** Before anything is stored -- and before any
content is sent to Claude for summarization -- LoreConvo automatically redacts common
secret patterns: AWS access keys and secret keys, generic `name=value` or `name: value`
credential assignments, bearer tokens, JWTs, and PEM private keys. If your store was
created before v0.11.0, run `loreconvo-scan-secrets` from the command line to clean up
any previously saved secrets (dry-run by default; use `--apply` to redact in place).
Rotate any credential that appears in a scan result -- redacting the value from the
store does not invalidate it.

**Returns:** The new session ID and a confirmation.

**Example conversation:**
> You: "Save this session to LoreConvo. We worked on the K-1 parser and decided to use decimal types."
> Claude: *calls save_session with title, summary, decisions, and tags*

**Free tier note:** Free accounts are limited to 50 saved sessions. After that, you will see a "limit_reached" message with a link to upgrade.

---

### `get_recent_sessions`

Get a list of recent session summaries. Claude calls this at the start of a session to see what you have been working on.

**When Claude uses it:** At session start (via the auto-load hook or CLAUDE.md instructions), or when you ask "what was I working on?"

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `limit` | integer | no | 10 | Maximum sessions to return |
| `days_back` | integer | no | 30 | How far back to look |
| `project` | text | no | none | Filter to sessions in this project |
| `skill` | text | no | none | Filter to sessions that used this skill |

**Returns:** A list of sessions with ID, title, surface, date, summary preview (first 200 characters), decision count, and skills used.

**Example conversation:**
> You: "Check LoreConvo for my recent sessions about the rental property."
> Claude: *calls get_recent_sessions with project filter or follows up with search_sessions*

---

### `get_session`

Get the full details of a specific session, including the complete summary, all decisions, artifacts, and open questions.

**When Claude uses it:** When you ask for details about a specific session, or when Claude needs to drill into a session found via search.

**Parameters:**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `session_id` | text | yes | The UUID of the session to retrieve |

**Returns:** Complete session data including summary, decisions, artifacts, open questions, tags, skills, `reasoning_notes`, and `previous_summary` (the summary text from the prior save of the same session, or null if the session has never been updated). Use `previous_summary` to audit how a session summary evolved over time -- for example, to see what context was captured before a `/compact` mid-session save replaced it. `reasoning_notes` is null if none were saved.

---

### `search_sessions`

Search session memory by keyword, with optional filters. Matches against titles, summaries, and decisions.

**When Claude uses it:** When you ask "find the session where we discussed X" or "search LoreConvo for Y."

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `query` | text | yes | -- | Search keywords |
| `persona` | text | no | none | Filter to sessions tagged with this persona (supports prefix matching) |
| `tags` | list of text | no | none | Filter to sessions with any of these tags |
| `skills` | list of text | no | none | Filter to sessions that used any of these skills |
| `project` | text | no | none | Filter to sessions in this project |
| `after` | text | no | none | Return only sessions starting on or after this ISO-8601 UTC instant (e.g. `2026-08-01T00:00:00Z`). Inclusive. |
| `before` | text | no | none | Return only sessions starting before this ISO-8601 UTC instant. Exclusive. |
| `limit` | integer | no | 10 | Maximum results |

**Returns:** Matching sessions ranked by relevance score, with summary preview and decisions.

**Example conversation:**
> You: "Search LoreConvo for sessions about depreciation schedules."
> Claude: *calls search_sessions with query "depreciation schedules"*

---

### `get_context_for`

Get relevant session context for a topic. This is the best tool for "recall" -- it finds and returns the most useful session excerpts for a given subject.

**When Claude uses it:** At session start to load prior decisions and context, or when you ask Claude to "recall what we discussed about X."

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `topic` | text | yes | -- | The topic to find context for |
| `max_results` | integer | no | 5 | Maximum excerpts to return |

**Returns:** Session titles, dates, summaries, decisions, and open questions for the most relevant sessions.

---

## Organization

### `tag_session`

Tag a session with a persona for filtered recall. Supports hierarchical personas -- tagging with `ron-bot:sql` will match queries for `ron-bot`.

**When Claude uses it:** When you want to mark a session as relevant to a specific agent or role.

**Parameters:**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `session_id` | text | yes | The session to tag |
| `persona_name` | text | yes | Persona identifier (e.g., `ron-bot`, `tax-prep`) |
| `relevance_note` | text | no | Why this session matters for the persona |

---

### `link_sessions`

Connect two related sessions with a relationship type. Use this to create a chain of sessions that build on each other.

**When Claude uses it:** When you say "this session continues from my last one" or when Claude detects related work.

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `from_id` | text | yes | -- | Source session ID |
| `to_id` | text | yes | -- | Target session ID |
| `link_type` | text | no | `continues` | Relationship: `continues`, `related`, or `supersedes` |

---

## Projects

### `create_project`

Create or update a project definition. Projects group related sessions and can auto-associate based on skill usage.

**When Claude uses it:** When you ask to "create a project for X" or when setting up a new workstream.

**Parameters:**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `name` | text | yes | Project identifier (e.g., `secret-agent-man`) |
| `description` | text | no | What this project is about |
| `expected_skills` | list of text | no | Skills typically used in this project |
| `default_persona` | text | no | Auto-tag new sessions with this persona |

---

### `get_project`

Get project details including recent sessions and skill usage statistics.

**Parameters:**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `project_name` | text | yes | The project identifier |

---

### `list_projects`

List all defined projects with session counts. No parameters required.

---

## Discovery

### `get_skill_history`

See all sessions that used a specific skill. Useful for understanding how often a skill is used and in what contexts.

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `skill_name` | text | yes | -- | The skill to look up |
| `days_back` | integer | no | 90 | How far back to search |

---

### `vault_suggest`

Get proactive context suggestions based on your session history. This tool analyzes recent sessions and surfaces:

- Sessions with unresolved open questions that need follow-up
- Sessions with key decisions worth reviewing before starting new work
- Skill gaps: skills expected by a project but not used recently

**When Claude uses it:** At the start of a session when you ask "what should I work on?" or "what context should I load?"

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `project` | text | no | none | Filter suggestions to this project |
| `persona` | text | no | none | Filter to sessions tagged with this persona |
| `days_back` | integer | no | 14 | How far back to look |
| `limit` | integer | no | 5 | Maximum suggestions |

**Example conversation:**
> You: "What unresolved questions do I have from recent sessions?"
> Claude: *calls vault_suggest and presents open questions from recent sessions*

---

## Licensing

### `get_tier`

Check your current LoreConvo license tier and status. Returns whether Pro is active, the license mode, and key details.

**When Claude uses it:** When you ask "am I on the free tier?" or "check my LoreConvo license."

**Parameters:** None.

**Returns:** A dict with keys: `is_pro` (true/false), `mode` ("licensed", "dev_bypass", "free", or "invalid_key"), `product`, `exp` (expiry date), `email` (if present), and `error` (if invalid key).

---

### `vault_set_tier`

Activate a tier (free or pro) for LoreConvo. Pro tier removes the free-tier session limit (default: 50 sessions).

**When Claude uses it:** After you purchase a Pro license and set the `LORECONVO_PRO` environment variable.

**Parameters:**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `tier` | text | yes | Tier to activate: `free` or `pro` |

**Returns:** A confirmation message with your tier status.

**Setup steps:**
1. Purchase a Pro license at [labyrinthanalyticsconsulting.com](https://labyrinthanalyticsconsulting.com)
2. Set `LORECONVO_PRO=<your-license-key>` in your environment
3. Restart the MCP server
4. Ask Claude to "activate Pro tier" -- Claude will call `vault_set_tier` with `tier='pro'`

**Note:** Reverting to `free` re-enables limits but preserves all existing sessions.

---

## Data Portability

### `export_sessions`

Export sessions to JSON or JSONL for migration or sharing. Includes session metadata and recall controls: decisions, artifacts, open questions, tags, skills, external-tool-session flag, expiry, and pinning state.

> **Scope note:** This export is NOT a full-store backup. Session links (relationships between sessions) and independent structured memory items (decisions, questions, and artifacts saved via `save_memory_item`) are not included in the export. Exported files are suitable for moving sessions to a new machine or sharing context with a teammate; they are not a substitute for a file-level backup of `~/.loreconvo/`.

**When Claude uses it:** When you ask "export my LoreConvo sessions" or "share my session history with a teammate."

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `output_path` | text | no | none | File path to write the export (e.g. `/tmp/loreconvo_export.json`). If omitted, data is returned inline. |
| `project` | text | no | none | Export only sessions from this project |
| `tags` | list of text | no | none | Export only sessions with any of these tags |
| `days_back` | integer | no | none | Limit to sessions from the last N days. Omit for all time. |
| `limit` | integer | no | 1000 | Maximum sessions to export |
| `format` | text | no | `json` | `json` (full export with metadata wrapper) or `jsonl` (one session per line) |

**Returns:** A dict with `status`, `session_count`, `format`, and either `data` (inline) or `path` (file written).

**Example conversation:**
> You: "Export all my sessions from the side_hustle project to /tmp/backup.json"
> Claude: *calls export_sessions with project="side_hustle" and output_path="/tmp/backup.json"*

---

### `import_sessions`

Import sessions from a LoreConvo export file (JSON or JSONL). Session UUIDs are preserved so re-importing the same file is safe.

**When Claude uses it:** When you ask "import sessions from a backup file" or "restore from this export."

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `file_path` | text | yes | -- | Path to the export file (JSON or JSONL format) |
| `on_conflict` | text | no | `skip` | What to do if a session ID already exists: `skip` (leave existing unchanged) or `replace` (overwrite with imported version) |
| `dry_run` | boolean | no | false | If true, parse and validate the file but make no database changes |

**Returns:** A dict with `status`, `imported` count, `skipped` count, and any `errors` encountered.

**Import behavior notes:**

- **on_conflict=`skip` (default):** Existing sessions are left exactly as-is -- their recall controls are not updated by the import.
- **on_conflict=`replace`:** The import overwrites the existing session with the exported data. Recall controls present in the export (external-tool-session flag, pin state, expiry) are applied. Fields omitted from a legacy export (produced before recall controls were included in the schema) are left at their current database values rather than reset to defaults.
- **Pinned imports clear expiry:** When an imported session carries a pin flag, expiry is cleared on import so the pin takes effect as intended.
- **Expiry validation:** Expiry values without timezone information are rejected. Timezone-aware values are normalized to UTC.

**Example conversation:**
> You: "Import sessions from /tmp/loreconvo_export.json -- skip duplicates."
> Claude: *calls import_sessions with file_path and on_conflict="skip"*

---

## Memory Recall

### `consolidate_memories`

When you need a compact summary of everything that has happened in a project, this tool scans your recent sessions, extracts the key decisions, open questions, and tech stack facts, and writes a markdown digest that Claude injects automatically at the start of every new session. It runs on-demand and returns the digest alongside a status flag. If another consolidation is already running, it returns `status: lock_held` rather than competing.

**When Claude uses it:** When you ask for a project brief or when your digest is stale.

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `project` | text | yes | -- | Project name matching the `--project` tag used when saving sessions |
| `surface` | text | no | none | Surface to consolidate: `code`, `cowork`, or `chat`. Omit to include all surfaces. |
| `max_sessions` | integer | no | 50 | Maximum number of recent sessions to analyze |
| `mode` | text | no | `heuristic` | Consolidation strategy. Only `heuristic` is available; any other value is ignored. |
| `dedup` | text | no | `off` | Collapse near-duplicate sessions before extracting signals: `off`, `conservative`, or `balanced`. See below. |

**Collapsing near-duplicate sessions:**

If the same decision was restated across several sessions, the digest repeats
it. Setting `dedup` collapses those near-duplicates first, so each point
appears once. Three values are accepted, and matching is case-sensitive:

- `off` -- no collapsing. Consolidation behaves exactly as it always has.
  This is the default, and an unrecognised value falls back to it.
- `conservative` -- collapses near-verbatim restatements only.
- `balanced` -- also collapses paraphrases of the same point.

You can set a default for every run with the `LORECONVO_CONSOLIDATION_DEDUP`
environment variable. Passing `dedup` on the call always overrides it.

Collapsing compares the semantic index LoreConvo already builds for your
sessions. If that index is not available, nothing is collapsed and the run
proceeds normally. When two sessions are near-duplicates the newer one is
kept, and only sessions inside the project and surface you are consolidating
are ever compared against each other.

**Returns:** The usual status flag and `digest_markdown`, plus
`sessions_considered`, `sessions_collapsed`, `sessions_consolidated`, the
resolved `dedup` mode, and `collapsed` -- a list of
`{session_id, similar_to, similarity}` entries naming every session that was
folded away and what it was folded into. Nothing is dropped silently. With
`dedup` off, `sessions_collapsed` is 0 and `collapsed` is empty.

**Example conversation:**
> You: "Build a fresh memory digest for the side_hustle project."
> Claude: *calls consolidate_memories with project="side_hustle"*

> You: "Rebuild the side_hustle digest, and merge the sessions that say the same thing."
> Claude: *calls consolidate_memories with project="side_hustle", dedup="balanced"*

**Free tier note:** Free users can run this tool up to 3 times per day. Pro users have unlimited runs.

---

### `get_memory_digest`

Returns the current consolidated memory digest without running a new consolidation. Use this when you want to read what LoreConvo already knows without triggering another analysis. If no consolidation has run yet, you get a `no_digest` status telling you to run `consolidate_memories` first. You can also use the optional `disable` flag to control whether the digest is injected automatically at session start.

**When Claude uses it:** When you ask to see the current digest or to enable or disable its automatic injection.

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `project` | text | yes | -- | Project name |
| `surface` | text | no | none | Surface filter (`code`, `cowork`, `chat`). Omit for all surfaces. |
| `disable` | boolean | no | omitted | Pass `true` to suppress automatic digest injection; `false` to re-enable. Omit to read without changing the setting. |

**Returns:** Digest status, `source_count`, `updated_at`, `disabled` flag, and the full `digest_markdown`.

**Example conversation:**
> You: "Show me the current memory digest for side_hustle."
> Claude: *calls get_memory_digest with project="side_hustle"*

---

### `set_session_expiry`

Sets or clears an expiry date on a session. After the date passes, the session is hidden from search results, the recent sessions list, and the auto-load hook. The session is NOT deleted -- it stays in the database and you can recover it explicitly if needed. Pass `expires_at=null` to clear a previously set expiry. This is useful for marking temporary debugging notes or one-off context as time-limited.

**When Claude uses it:** When you ask to expire a session or remove an expiry you set earlier.

**Parameters:**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `session_id` | text | yes | UUID of the session to update |
| `expires_at` | text | yes (nullable) | ISO 8601 timestamp (e.g. `2027-01-01T00:00:00Z`) when the session expires, or `null` to clear |

**Example conversation:**
> You: "Set the debugging session from yesterday to expire on June 1st."
> Claude: *calls set_session_expiry with the session UUID and expires_at="2026-06-01T00:00:00Z"*

---

### `update_session`

Updates metadata fields on an existing session in place. Only fields you provide are changed; fields you omit keep their current values. No new record is created. Use this to correct a title, refine a summary, retag, or fix a wrong surface label without re-saving the entire session.

**When Claude uses it:** When you ask to fix or update something about a saved session (e.g., "fix the title on that session" or "retag that session as 'urgent'").

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `session_id` | text | yes | none | UUID of the session to update |
| `title` | text | no | none | New title for the session |
| `summary` | text | no | none | New summary text (replaces existing) |
| `surface` | text | no | none | New surface -- 'code', 'chat', or 'cowork' |
| `project` | text | no | none | New project name |
| `tags` | array | no | none | New tag list (replaces existing tags) |
| `decisions` | array | no | none | New decisions list (replaces existing) |
| `artifacts` | array | no | none | New artifacts list (replaces existing) |
| `open_questions` | array | no | none | New open questions list (replaces existing) |
| `reasoning_notes` | text | no | none | New reasoning notes text |

**Example conversation:**
> You: "Fix the title on that last session -- it should say 'API Design Review'."
> Claude: *calls update_session with the session UUID and title="API Design Review"*

---

### `delete_session`

Permanently deletes a session from the database and removes it from all search indexes. The deletion is irreversible -- use `set_session_expiry` if you want to hide a session temporarily instead. Requires explicit confirmation via the `confirm=True` parameter. Use this when a session contains sensitive information, test data, or is no longer needed.

**When Claude uses it:** When you ask to delete a session or permanently remove a saved context.

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `session_id` | text | yes | none | UUID of the session to delete |
| `confirm` | boolean | yes | false | Must be `true` to confirm deletion. Prevents accidental deletes. |

**Example conversation:**
> You: "Delete that broken test session from this morning."
> Claude: *calls delete_session with the session UUID and confirm=true*

---

### `get_dream_log`

Returns recent consolidation log entries so you can see exactly what LoreConvo processed during each run: timestamp, project, surface, mode, number of sessions analyzed, and what triggered the run. Use this to confirm consolidation happened, monitor free-tier usage, or diagnose why a digest might be missing or stale.

**When Claude uses it:** When you ask for a log of consolidation runs or want to check how many free-tier runs you have used.

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `project` | text | no | none | Filter log entries to a specific project. Omit for all projects. |
| `surface` | text | no | none | Filter to a specific surface. Omit for all surfaces. |
| `limit` | integer | no | 10 | Maximum number of entries to return, newest first |

**Example conversation:**
> You: "Did a consolidation run for side_hustle today?"
> Claude: *calls get_dream_log with project="side_hustle" and limit=10*

---

## Anti-Pattern Storage (v0.8.0+)

---

### get_anti_patterns

Retrieve sessions tagged as anti-patterns. Use this at the start of a session
or before attempting a known-difficult task to surface past failures.

**When Claude uses this tool:**
> You: "What mistakes have we made with database migrations before?"
> Claude: *calls get_anti_patterns with topic="database migrations"*

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `topic` | text | no | none | Keyword to filter anti-patterns. Omit to return all, newest first. |
| `limit` | integer | no | 10 | Max results to return (1-100). |
| `project` | text | no | none | Restrict to a specific project slug. Case-sensitive. |

Each result includes: `session_id`, `session_title`, `date`, `project`,
`summary`, `decisions`, `open_questions`, and a `truncated` boolean (true when
keyword filtering may have missed some matches due to sparse tagging).

---

### tag_as_anti_pattern

Mark a session as an anti-pattern so it surfaces in future `get_anti_patterns`
calls. Idempotent -- tagging an already-tagged session is safe.

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `session_id` | text | yes | -- | UUID of the session to tag. |
| `source` | text | yes | -- | Who is tagging (e.g. "user", "agent-name"). |
| `reason` | text | no | none | Brief description of the failure mode. |

Rate-limited to 20 calls per window. Every call writes an audit entry.

---

### untag_anti_pattern

Remove an anti-pattern tag from a session. Idempotent -- untagging a session
that is not currently tagged is safe. Also writes an audit entry.

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `session_id` | text | yes | -- | UUID of the session to untag. |
| `source` | text | yes | -- | Who is removing the tag. |
| `reason` | text | no | none | Reason for removal. |

---

## Session Durability (v0.8.1+)

---

### pin_session

Pin a session to exclude it from automated cleanup. Use this for sessions that
contain decisions or context you want to keep indefinitely.

**When Claude uses this tool:**
> You: "Make sure we keep that migration decision session forever."
> Claude: *calls pin_session with the session UUID and keep_forever=True*

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `session_id` | text | yes | -- | UUID of the session to pin or unpin. |
| `keep_forever` | boolean | no | true | true = pin (exclude from cleanup); false = unpin. Accepts bool, 0/1, or "true"/"false". |

Returns `{"ok": true, "session_id": "...", "keep_forever": bool}` on success.

Pinning can be disabled globally via `LORECONVO_DISABLE_PINNING=1` or
`{"pinning_enabled": false}` in `~/.loreconvo/config.json`.

---

## Cross-Product Linking (Pro)

---

### get_docs_for_session

Retrieve LoreDocs documents cross-linked to a LoreConvo session. Requires
LoreConvo Pro. Automatic links are only made when LoreDocs has Pro too, because
they search its semantic index. Free-tier callers get an empty list back, not
an error.

**When Claude uses this tool:**
> You: "What LoreDocs pages relate to this session?"
> Claude: *calls get_docs_for_session with the current session ID*

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `session_id` | text | yes | -- | UUID of the LoreConvo session to look up. |
| `limit` | integer | no | 5 | Maximum number of linked documents to return. |

Returns a dict with `schema_version`, `cross_product_available`, `tier_gate`
(`"satisfied"` or `"pro_required"`), and `links` (list of matched documents,
manual links sorted first, stale-embedding auto-links flagged with
`is_stale` and an `upgrade_message`). When `cross_product_available` is
`false`, a `reason` field explains why:

| Reason | Meaning |
|--------|---------|
| `LoreDocs not installed` | No LoreDocs database found on this machine. |
| `LoreDocs installed but unreachable: <detail>` | LoreDocs is installed but its database could not be opened. |
| `LoreDocs schema too old: <detail>` | LoreDocs is installed but its database predates cross-product linking support -- upgrade LoreDocs. |

---

### session_link_doc

Manually create a cross-product link from a LoreConvo session to a LoreDocs
document. Requires LoreConvo Pro.

**When Claude uses this tool:**
> You: "Link this session to the architecture doc we just wrote."
> Claude: *calls session_link_doc with the session ID, doc ID, and vault ID*

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `session_id` | text | yes | -- | UUID of the LoreConvo session. |
| `doc_id` | text | yes | -- | ID of the LoreDocs document to link. |
| `vault_id` | text | yes | -- | LoreDocs vault containing the document. |

Returns `{"ok": true, "session_id": "...", "doc_id": "..."}` on success, or
`{"ok": false, "reason": "..."}` on failure:

| Reason | Meaning |
|--------|---------|
| `LoreDocs not installed` | No LoreDocs database found on this machine. |
| `LoreDocs installed but unreachable: <detail>` | LoreDocs is installed but its database could not be opened. |
| `LoreDocs schema too old: <detail>` | LoreDocs is installed but its database predates cross-product linking support -- upgrade LoreDocs. |
| `Cross-product linking requires Pro tier.` | No LoreConvo Pro license. The reply also has `"tier_gate": "pro_required"`, and nothing is linked. |
| `vault not found` | The given `vault_id` does not exist in LoreDocs. |
| `vault has cross-linking disabled` | The vault has cross-product linking opted out. |
| `document not found` | The given `doc_id` does not exist (or was deleted) in that vault. |

Both products read each other's database directly (no shared Python
environment or package installation is required between them) -- installing
LoreConvo and LoreDocs from separate marketplace installs is sufficient.

---

## Correcting-Dream Proposals (Pro)

Checks whether open decisions and open questions were overtaken by later sessions. It only records proposals; nothing changes until you apply one. It uses the summarizer backend and key you configured; with no backend and key, no request is ever made.

### `run_correcting_dream`

Pro. Asks your configured backend, one request per item, whether a later stored session contradicts, answers or duplicates an open item. Each proposal must carry a verbatim quote from the cited session, or it is discarded. The default is a dry run that makes no request and reports the backend host and the number of requests a real run would make. A real run sends session excerpts to that backend with your key, makes at most 10 requests and stops after 120 seconds. Billing is by tokens at your provider's rates; the tool does not cap spend across runs.

**When Claude uses it:** When you ask it to check whether old decisions or open questions are still current.

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `project` | text | yes | none | Project whose open items are reviewed |
| `max_items` | integer | no | 5 | Items to review, 1 to 10 |
| `dry_run` | boolean | no | true | When true, no request is made |

**Example conversation:**
> You: "Which of my open decisions in side_hustle have been overtaken?"
> Claude: *calls run_correcting_dream with project="side_hustle", then dry_run=false after you agree*

---

### `list_dream_proposals`

Lists pending proposals with the item, the proposed action, the verbatim evidence quote, the evidence session and the reason. Available on every tier.

**When Claude uses it:** After a run, or when you ask what corrections are waiting.

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `project` | text | yes | none | Project to list |
| `include_stale` | boolean | no | false | Also show pending proposals whose item is closed or whose evidence session was deleted |

---

### `resolve_dream_proposal`

Applies or dismisses one pending proposal. Apply re-checks the quote against the stored session, then retires the decision or answers or drops the question. Available on every tier, so a lapsed Pro user can still clear the queue.

**When Claude uses it:** When you tell it to accept or reject a listed proposal.

**Parameters:**

| Name | Type | Required | Default | Description |
|------|------|----------|---------|-------------|
| `project` | text | yes | none | Project the proposal belongs to |
| `proposal_id` | text | yes | none | Id from `list_dream_proposals` |
| `decision` | text | yes | none | `apply` or `dismiss` |

---

## Tool Groups (v0.10.20+)

You can choose which of the <!-- mcp-tool-count:user_facing -->43<!-- /mcp-tool-count --> tools your AI assistant sees. Fewer tools means
a shorter tool list for the assistant to read and less context used. Available
on all tiers. By default every group is on, so nothing changes unless you opt in.

| Group | What it covers |
|-------|----------------|
| `core` | Saving, searching, and loading sessions. Always on. |
| `memory` | Recall/consolidation, structured memory items, tagging and anti-patterns, pinning and expiry, skill history, suggestions, the semantic index, LoreDocs linking |
| `graph` | Session links, related sessions, and the knowledge-graph export |
| `agents` | Agent context configuration and injection |
| `admin` | Projects, export/import, tier and licence, stats, inspection, onboarding |

Call `configure_tools` with no arguments to see each group's tool count and
whether it is enabled.

Three ways to choose groups (first match wins):

1. The `LORECONVO_TOOL_GROUPS` environment variable, comma-separated, for
   example `LORECONVO_TOOL_GROUPS=memory,graph`.
2. A `tool_groups` list in `~/.loreconvo/config.json`, for example
   `"tool_groups": ["memory", "graph"]`. The `configure_tools` tool writes this
   for you.
3. Neither set: all groups on.

`core` is always included. Changes take effect when the LoreConvo server
restarts; a client that is already connected may keep showing the old tool
list until it reconnects. If the setting contains an unknown group name or is
malformed, LoreConvo loads only `core` (plus the two always-available tools
below) rather than guessing.

### `configure_tools`

Lists or sets the enabled tool groups. Always available, whatever groups are
selected, and not counted in the <!-- mcp-tool-count:user_facing -->43<!-- /mcp-tool-count --> tools (like the `get_server_info`
diagnostic).

**Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `groups` | list of strings | No | Group names to enable. Omit to list every group, its tool count, and whether it is enabled. |

With `groups`, the selection is validated and saved to `config.json`; restart
the server to apply it. If `LORECONVO_TOOL_GROUPS` is set, the tool returns an
error instead of saving, because the environment variable overrides the file.

**Example prompt:** "Show me which LoreConvo tool groups are enabled" or
"Only load LoreConvo's core and memory tools."

---

## Quick Reference

| Tool | One-line summary |
|------|-----------------|
| `save_session` | Save a session with decisions, artifacts, and tags |
| `update_session` | Update metadata fields on an existing session in place |
| `get_recent_sessions` | List recent sessions (optionally filtered) |
| `get_session` | Get full details of one session by ID |
| `search_sessions` | Full-text keyword search across sessions |
| `get_context_for` | Load relevant context for a topic |
| `tag_session` | Tag a session with a persona |
| `link_sessions` | Connect two related sessions |
| `create_project` | Create or update a project definition |
| `get_project` | Get project details and session stats |
| `list_projects` | List all projects with session counts |
| `get_skill_history` | See sessions that used a specific skill |
| `vault_suggest` | Proactive suggestions for what context to load |
| `get_tier` | Check current tier and license key status |
| `vault_set_tier` | Activate free or Pro tier |
| `export_sessions` | Export sessions to JSON or JSONL for backup or migration |
| `import_sessions` | Import sessions from a LoreConvo export file |
| `get_related_sessions` | Find sessions related to a given session (Free: keyword co-occurrence; Pro: adds embedding-based auto-links) |
| `graph_session_map` | Export a Mermaid knowledge graph of sessions and their links (scope by project, root session, and neighborhood depth) |
| `consolidate_memories` | Merge related sessions into persistent memory entries (Recall) |
| `get_memory_digest` | Inject a condensed memory digest into the current session (Recall) |
| `get_dream_log` | View the consolidation activity log |
| `delete_session` | Permanently delete a session and remove it from all indexes |
| `set_session_expiry` | Mark a session to expire and be pruned after a given date |
| `get_stats` | Show usage statistics: session count, surface breakdown |
| `get_retrieval_health` | Read-only retrieval health check: index sync plus a self-retrieval probe per search arm (Pro adds semantic; opt-in) |
| `inspect_sessions` | Inspect session internals for debugging |
| `export_for_anthropic` | Export sessions in Anthropic managed-agent format (Pro) |
| `rebuild_index` | Rebuild the LanceDB semantic search index (Pro; runs in background) |
| `rebuild_index_status` | Check progress of a background semantic-index rebuild |
| `loreconvo_onboard` | First-time setup wizard |
| `get_docs_for_session` | Retrieve LoreDocs documents linked to a session (Pro) |
| `session_link_doc` | Manually link a session to a LoreDocs document (Pro) |
| `get_anti_patterns` | Retrieve sessions tagged as anti-patterns (optionally filtered by keyword or project) |
| `tag_as_anti_pattern` | Mark a session as an anti-pattern for future avoidance |
| `untag_anti_pattern` | Remove an anti-pattern tag from a session |
| `pin_session` | Pin or unpin a session to exclude it from automated cleanup |
| `save_memory_item` | Save a structured memory item: a decision, open question, or artifact |
| `query_memory_items` | Query structured memory items by type, project, status, and recency |
| `transition_memory_item` | Move a memory item through its lifecycle (retire, answer, wont-answer) |
| `update_memory_item` | Correct a memory item's title, body, tags, or metadata, or move it between projects |
| `configure_agent_context` | Store or update a named topic config so an agent auto-loads targeted context at session start |
| `inject_agent_context` | Return targeted session context for an agent, using stored or call-time topics |
