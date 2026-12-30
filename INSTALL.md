# LoreConvo Installation Guide

**LoreConvo** gives Claude persistent memory across sessions. When you finish a session,
LoreConvo saves a summary. When you start a new session, it loads the most relevant
context automatically. Works with Claude Code and Cowork.

---

## Prerequisites

- **uv** (which provides `uvx`) -- this is the only thing you need to install
- Claude Code or Cowork installed

LoreConvo runs through `uvx`, which downloads a pinned copy of the server and
manages its own Python. You do not need to create a virtual environment, and you
do not need a particular system Python.

Install uv if you do not have it:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Check it is available:

```bash
uvx --version
```

If that prints a version, you are good to go.

---

## Option A: Install as a Claude Code or Cowork Plugin (Recommended)

Add the Labyrinth Analytics plugin marketplace, then install LoreConvo from it:

```
/plugin marketplace add labyrinth-analytics/claude-plugins
/plugin install loreconvo@labyrinth-analytics-claude-plugins
```

> **Installed from the claude-community marketplace before?** That marketplace is retired by Anthropic, so reinstall LoreConvo from the Labyrinth Analytics marketplace above.
>
> **Sessions that authenticate with an environment token or `apiKeyHelper`** do not load account-synced plugins (the `<name>@synced` form from claude.ai/plugins, Claude Code 2.1.273+ with a Claude account sign-in). In those sessions, install from the Labyrinth Analytics marketplace above, or run LoreConvo with uvx: see [Connecting to Claude Code](#connecting-to-claude-code).

Then restart Claude Code or Cowork. LoreConvo MCP tools will be available in your next session.

---

## Option B: Developer Install

Clone the repo and run the one-command installer:

```bash
git clone https://github.com/labyrinth-analytics/loreconvo.git
cd loreconvo
bash install.sh
```

The installer will:
1. Check that `uv` is available (nothing is pip-installed)
2. Set the correct execute permissions on the hook scripts
3. Create the database directory at `~/.loreconvo/`

You should see output ending with `Installation complete!`.

The server itself is not installed into a virtual environment. It runs via
`uvx --from loreconvo[server]==<version> loreconvo`, pinned to the version the plugin shipped with, and
uvx fetches it on first use.

### Running from a working copy

To run the code in your clone rather than the published version:

```bash
uv run --with . loreconvo
```

---

## Connecting to Claude Code

After installation, register LoreConvo with Claude Code using the `claude mcp add` command:

```bash
claude mcp add --scope user \
  "--env=LORECONVO_PRO=<your-license-key>" \
  loreconvo -- \
  uvx --from loreconvo[server]==<version> loreconvo
```

Replace `<version>` with the version you want to pin to (for example `0.10.17`).
There is no path to substitute: uvx resolves the package itself.

The `--env=LORECONVO_PRO=<your-license-key>` flag is optional -- omit it if you are using the free tier. The `--scope user` flag registers LoreConvo for all Claude Code sessions (not just the current project).

> **Why pin an exact version?** The pin is what makes an install reproducible
> and an upgrade deliberate. An unpinned `uvx --from loreconvo[server] loreconvo` can change underneath
> you mid-session. The plugin ships a generated `.mcp.json` carrying the pin for
> exactly this reason.

> **Why `claude mcp add` instead of editing settings.json?** Claude Code reads
> user-level MCP servers from `~/.claude.json`, managed by `claude mcp add --scope user`.
> Adding `mcpServers` entries to `~/.claude/settings.json` is silently ignored --
> the server will not load. (GitHub issue #4976.)

### Environment variables

| Variable | What it is for | How to set it |
|----------|---------------|--------------|
| `LORECONVO_PRO` | Your Pro license key (optional) | `--env=LORECONVO_PRO=<key>` in the `claude mcp add` command |
| `LORECONVO_DB` | Path to your session memory database (optional) | `--env=LORECONVO_DB=/path/to/sessions.db` in the command |
| `LORECONVO_PROJECT_PATH` | Directory to scan for MEMORY.md at session start (optional) | `--env=LORECONVO_PROJECT_PATH=/path/to/project` in the command |
| `LORECONVO_DREAM_INJECT` | Controls whether the memory digest is injected at session start (optional) | Set to `false` to disable digest injection globally: `--env=LORECONVO_DREAM_INJECT=false` |
| `LORECONVO_ANTHROPIC_API_KEY` | Key for the `anthropic-haiku` backend (and the deprecated implicit default, see "Choosing a summarizer provider"), used by async session summaries (Pro), post-turn capture (Pro), and `save_session(summarize=True)` -- optional. Selecting another backend (below) moves all three paths to it | `--env=LORECONVO_ANTHROPIC_API_KEY=<key>` in the `claude mcp add` command. Note: this is separate from `ANTHROPIC_API_KEY`; LoreConvo uses its own key so it never interferes with your main Claude session budget. |
| `LORECONVO_SUMMARIZER_DAILY_CAP` | Maximum sessions to upgrade via LLM summarization per day (optional, default: 100) -- Pro only | `--env=LORECONVO_SUMMARIZER_DAILY_CAP=50` to reduce API spend |
| `LORECONVO_SUMMARIZER_BACKEND` | Which LLM backend all three summarization paths use (optional, default: `anthropic-haiku`). Overrides the `summarizer.backend` setting in `config.json`. See [Choosing a summarizer provider](#choosing-a-summarizer-provider) | `--env=LORECONVO_SUMMARIZER_BACKEND=ollama-local` |
| `LORECONVO_EMBEDDING_LINKS` | Disable embedding-based session auto-links (optional) -- Pro only | Set to `0` to use keyword co-occurrence links only: `--env=LORECONVO_EMBEDDING_LINKS=0` |
| `LORECONVO_TOOL_GROUPS` | Which tool groups to load, comma-separated (optional; default: all). `core` is always loaded. Overrides the `tool_groups` setting that the `configure_tools` tool saves. See [Tool Groups](docs/mcp_tool_catalog.md#tool-groups-v01020) | `--env=LORECONVO_TOOL_GROUPS=memory,graph` in the command |
| `HF_HUB_OFFLINE` | Blocks HuggingFace Hub network calls after the initial model download (Pro tier only, optional) | Set to `1` to prevent all post-download hub requests: `--env=HF_HUB_OFFLINE=1` |

If `LORECONVO_DB` is not set, LoreConvo defaults to `~/.loreconvo/sessions.db`.
If `LORECONVO_PRO` is not set, LoreConvo runs on the free tier (up to 50 sessions). To upgrade, use the Pro link in README.md; your license key is emailed automatically to your checkout address, usually within a few minutes.
If `LORECONVO_PROJECT_PATH` is not set, LoreConvo scans the current working directory for a MEMORY.md file.

### Verify the connection

After running `claude mcp add`, restart Claude Code. Run the `/mcp` command in Claude
to verify LoreConvo is connected. You should see `loreconvo` listed with a green status.

---

## Connecting to Cursor IDE

Cursor uses the same MCP protocol as Claude Code. Configure it by creating a `.cursor/mcp.json` file in your project root:

```json
{
  "mcpServers": {
    "loreconvo": {
      "command": "uvx",
      "args": ["--from", "loreconvo[server]==<version>", "loreconvo"],
      "env": {
        "LORECONVO_PRO": "your-license-key"
      }
    }
  }
}
```

Or copy `.mcp.json` as `.cursor/mcp.json` if you already have a working Claude Code setup.

Restart Cursor after adding the configuration. LoreConvo MCP tools will be available in the next Cursor session.

---

## Connecting to OpenAI Codex

Codex uses a TOML config file at `~/.codex/config.toml`. Add a `[mcp_servers.loreconvo]` section:

```toml
[mcp_servers.loreconvo]
command = "uvx"
args = ["--from", "loreconvo[server]==<version>", "loreconvo"]

[mcp_servers.loreconvo.env]
CODEX_HOME = "/Users/your-username/.codex"  # Required by Codex to locate its own config when running MCP servers as subprocesses
LORECONVO_PRO = "your-license-key"
```

Replace `<version>` with the version you want to pin to, and `your-username` / `your-license-key` with your values. There is no install path to substitute -- uvx resolves the package itself.

**macOS note:** `~/.Codex/config.toml` (capital C) resolves to the same location on a case-insensitive filesystem. The canonical path is lowercase `~/.codex/config.toml`.

Restart Codex after saving the file. LoreConvo MCP tools will be available in the next Codex session.

---

## Connecting to Antigravity

**Option A: plugin bundle (recommended).** The LoreConvo repository includes an
Antigravity plugin in `antigravity/`. From a clone of the repository:

```
agy plugin install ./antigravity
```

**Option B: MCP config.** Add LoreConvo to `~/.gemini/config/mcp_config.json`:

```json
{
  "mcpServers": {
    "loreconvo": {
      "command": "uvx",
      "args": ["--from", "loreconvo[server]==0.13.2", "loreconvo"],
      "env": { "LORECONVO_PRO": "<your Pro key, or omit for Free>" }
    }
  }
}
```

After either option, fully quit Antigravity (Cmd+Q), reopen it and start a new
conversation; an open conversation keeps the old server. Then ask the agent to
call `get_server_info` and check the version.

Grant two permissions in Settings -> General -> Advanced -> Tool permissions:
MCP tools `loreconvo/*`, and file reads for `/Users/<you>/.loreconvo` only. Do
not allow reads of other tools' config folders (`.claude`, `.cursor`), which
can hold API keys. `antigravity/README.md` has the details.

---

## Connecting to Hermes Agent

LoreConvo is listed in the Hermes plugin catalog and can be installed with one command. You can also connect LoreConvo as an MCP server if you prefer the MCP approach.

### Option A: Hermes Plugin Catalog (Recommended for simplest setup)

This is the simplest way to add LoreConvo to Hermes. The catalog installs LoreConvo as a native Hermes memory provider. By default it keeps Hermes memory in a per-profile database at `<hermes_home>/loreconvo/sessions.db` (for example `~/.hermes/loreconvo/sessions.db`, or the directory of a named Hermes profile). To share one store with Claude Code and your other LoreConvo clients instead, add `LORECONVO_HERMES_SHARED_STORE=1` to `~/.hermes/.env` and restart the Hermes gateway. An explicit `LORECONVO_DB` path overrides both defaults.

> **Tool coverage note (v0.10.20+):** The catalog integration exposes a registry-derived tool set with the `loreconvo_` prefix: `loreconvo_search_sessions`, `loreconvo_get_context_for`, `loreconvo_save_memory_item`, and more. Tools without a Hermes-native handler (including `configure_tools`, `inject_agent_context` and the correcting-dream tools) are not listed. Pro gating applies. If you need the full <!-- mcp-tool-count:user_facing -->43<!-- /mcp-tool-count -->-tool MCP suite for non-Hermes contexts, use Option B instead.
>
> **Upgrading from v0.10.19:** Two catalog tool names changed. Update `loreconvo_get_context` to `loreconvo_get_context_for` and `loreconvo_save_memory` to `loreconvo_save_memory_item`. The old names return an error in v0.10.20.

**First install:**

```bash
hermes plugins install loreconvo
```

The installer shows a disclosure and asks four questions:

1. **`LORECONVO_HERMES_PROJECT`:** The default project name for sessions Hermes saves to LoreConvo.
   - Press Enter (leave it empty) unless you want every Hermes session filed under a specific project name. An empty value means LoreConvo uses `"hermes"` as the project, which is correct for most setups. You can change this later in `~/.hermes/.env`.

2. **`LORECONVO_PRO`:** Your Pro license key (optional).
   - Press Enter to skip if you are on the free tier. If you have a Pro key (starts with `LAB-`), paste it here to unlock Pro features (unlimited sessions, semantic search, and more) in Hermes sessions. The key applies only to the Hermes profile you enter it in: set it in each profile that should have Pro. Keys saved on disk by other LoreConvo clients are not used.

3. **"Enable 'loreconvo' now?":** Answer `y`.
   - Hermes plugins install disabled by default. This step activates the plugin for your current profile.
   - **Important:** Enabling the plugin does NOT automatically set it as your memory provider. To use LoreConvo as Hermes memory, run `hermes memory setup` and select `loreconvo`, or manually add `memory.provider: loreconvo` to `~/.hermes/config.yaml`. Once activated, LoreConvo will prefetch relevant sessions at the start of each turn and save each turn to your session database.

4. **"Prepare these with Hermes through PM now?" (Python deps):** Answer `y`.
   - This installs the `loreconvo` package into Hermes' managed Python environment. If you answer `n`, run these two commands afterwards:
     ```bash
     hermes plugins enable loreconvo
     hermes pm repair
     ```
   - After the dependency install, restart the Hermes gateway if one is running: `hermes gateway restart`. Hermes prints this reminder automatically.

**Verify the install:**

```bash
hermes plugins doctor
```

You should see `loreconvo` listed as enabled with manifest, import, and registration checks all passing. A warning that the pip dependency is not installed until the plugin is enabled is expected during a fresh install and resolves after enabling.

#### Migrating from the shared store (existing Hermes users)

If you installed an earlier version of the LoreConvo Hermes plugin, your Hermes sessions are in the shared `~/.loreconvo/sessions.db`. The new default looks in the per-profile database instead, so earlier Hermes sessions will not appear until you choose one of these options:

- **Keep using the shared store:** add `LORECONVO_HERMES_SHARED_STORE=1` to `~/.hermes/.env` and restart the Hermes gateway. Hermes keeps reading and writing `~/.loreconvo/sessions.db`, as before.
- **Move to the per-profile store:** copy the sessions into the profile with LoreConvo export and import (`export_sessions` from the shared store, then `import_sessions` into the profile's database). The shared `~/.loreconvo/sessions.db` stays in place for Claude Code and your other clients. Do not copy the SQLite file by hand while any LoreConvo process is running.

Option B (MCP server) is unchanged and still uses `~/.loreconvo`.

---

**Upgrading from a non-catalog install** (for example, a development copy or a manual install from before the catalog listing):

- `hermes plugins install loreconvo` fails with "Plugin 'loreconvo' already exists"
- `hermes plugins update loreconvo` fails with "was not installed from git (no .git directory). Cannot update."

The working fix is to remove the old install and re-install from the catalog:

```bash
rm -rf ~/.hermes/plugins/loreconvo
hermes plugins install loreconvo
```

Your session data in `~/.loreconvo/sessions.db` is stored outside the plugin directory and is not affected by this removal.

After re-installing from the catalog, future upgrades should use:

```bash
hermes plugins update loreconvo
```

> Note: catalog-based updates via `hermes plugins update` are tested and verified working. You will see a dependency-consent prompt ("Apply this update? Python dependencies: ...") which is expected -- accept it to complete the update.

---

### Option B: MCP Server via YAML Config

Hermes Agent also supports LoreConvo as an MCP server through its YAML config file. This gives you the full set of <!-- mcp-tool-count:user_facing -->43<!-- /mcp-tool-count --> LoreConvo MCP tools, providing direct access to advanced features like consolidation, semantic search, and anti-pattern tagging.

Add an entry under `mcp_servers:` in `~/.hermes/config.yaml`:

```yaml
mcp_servers:
  loreconvo:
    command: uvx
    args:
      - "--from"
      - "loreconvo[server]==<version>"
      - "loreconvo"
    enabled: true
    env:
      LORECONVO_PRO: your-license-key
```

Replace `<version>` with the version you want to pin to and `your-license-key` with your Pro license key. Omit the `LORECONVO_PRO` line if you are using the free tier. There is no install path to substitute -- uvx resolves the package itself.

Restart Hermes Agent after saving the file. LoreConvo MCP tools will be available in the next Hermes session.

**Long tool calls.** By default Hermes reaches MCP tools through its tool-search bridge. With some models, a call carrying long multi-line text, such as a session summary for `save_session`, fails with `tool_call 'calls' is not valid JSON`. The model writes raw line breaks inside the call and Hermes rejects them (Hermes issues #119640 and #122711). The model may then retry with a shorter, one-line summary, so the session is saved with less detail. To avoid this, turn tool search off in `~/.hermes/config.yaml`:

```yaml
tools:
  tool_search:
    enabled: "off"
```

With tool search off, Hermes sends every tool definition to the model on each turn, which uses more of the context window. The catalog plugin (Option A) is not affected: Hermes calls its tools directly, not through the bridge.

---

## Claude Desktop (Chat and Home): install the plugin so skills load

Claude Desktop is the standalone desktop app (Cmd+Space, search "Claude"). Chat and the
merged Home tab need two things: the LoreConvo **skills** (they tell Claude when to recall
and save) and the LoreConvo **MCP tools** (the server that reads and writes your database).
The steps below install the skills. Adding the MCP server alone does not install the skills,
so do both.

### Install the plugin

1. Open **Customize > Plugins > Add > Add marketplace**. Enter `labyrinth-analytics/claude-plugins` and click **Sync**.
2. If Desktop shows "A marketplace with the same name ... already exists", the marketplace was already added (for example from Claude Code). Do not add it again. Cancel and browse the existing marketplace instead.
3. Under **Plugins**, browse the marketplace list. Click **Add** on LoreConvo (v0.13.0).
4. Quit Claude Desktop with **Cmd+Q** and reopen it. In Chat, ask Claude to list its LoreConvo skills. `loreconvo` and `using-loreconvo` should appear.

If Chat still does not list the skills after step 4, add them under **Settings > Plugins > Add** by uploading the skill folder as a zip.

### Before you install: remove duplicates

- **Older uploaded copy.** If you uploaded LoreConvo by hand earlier (it shows as "By you" under Plugins), remove that copy first. Older copies carry older skills; a 0.3.0 copy lacks first-turn recall and checkpoint-save capture.
- **Duplicate MCP server.** If you also have a Local dev MCP server named `loreconvo`, disable it. Two servers with the same name give Chat duplicate tools.

### Chat on a second device

Installing the plugin from the marketplace gives Desktop the skills. It does not start the
plugin's MCP server for Chat. So Chat, on this Mac or on another device, gets the LoreConvo
tools only from the manual entry in the next section.

Add that entry in `claude_desktop_config.json` on the Mac where Claude Desktop runs. Chat on
another device reaches the tools through that Mac's Desktop app, so the app must be running
on that Mac. Nothing is configured on the other device.

### Using LoreConvo in Chat and Home

Chat and Home do not run the Claude Code hooks, so nothing is saved or loaded unless you ask.

- **Use a Chat Project.** Create a Project, add project instructions that tell Claude to check LoreConvo at the start and save to it at the end, and do your work in that Project.
- **Start and end with plain phrases.** Say "pick up where we left off" to start and "wrap up" to end.
- **A second checkpoint updates the same session.** A later checkpoint in the same conversation updates the session it created. It does not create a duplicate.
- **Standalone Chat outside a Project does not save on its own.** Save and recall manually with the prompts in "Saving and recalling in Chat and Home" below.

## Adding the LoreConvo MCP tools to Claude Desktop

This section adds the MCP server, which gives Chat the LoreConvo tools. It does not install
the skills; do the plugin install above as well.

Claude Desktop lets Chat use your session memory -- the same database that Claude Code uses.

### Find your config file

Open the config file in a text editor. The path contains a space, so use this command
to open it safely:

```bash
open -e ~/"Library/Application Support/Claude/claude_desktop_config.json"
```

If the file does not exist yet, Claude Desktop has not created it. Start Claude Desktop
at least once to generate it, then run the command above.

### Add LoreConvo under mcpServers

Find the `mcpServers` key (or add it if absent) and add an entry for LoreConvo:

```json
{
  "mcpServers": {
    "loreconvo": {
      "command": "/Users/YOUR_USERNAME/.local/bin/uvx",
      "args": ["--from", "loreconvo[server]==<version>", "loreconvo"],
      "env": {
        "LORECONVO_PRO": "your-license-key"
      }
    }
  }
}
```

Replace `YOUR_USERNAME` with your Mac username, `<version>` with the version you want
to pin to (for example `0.11.0`), and `your-license-key` with your Pro license key.
Omit the `env` block entirely if you are on the free tier.

> **Why the full path to uvx?** Desktop apps launch without your shell's PATH. If you
> use just `uvx` as the command, Claude Desktop cannot find it. You need the full absolute
> path. Find yours by running `which uvx` in your terminal; on most macOS installs it is
> `/Users/YOUR_USERNAME/.local/bin/uvx`.

### Restart Claude Desktop

Quit Claude Desktop fully -- use **Cmd+Q** (not just closing the window, which leaves
it in the menu bar). Then reopen it. The LoreConvo tools load at startup.

> **Note:** This same `mcpServers` entry also applies to Claude Desktop's Code tab
> (when you open it from the desktop app). One entry in `claude_desktop_config.json`
> covers both surfaces.

### Verify it worked

In a Chat session, ask Claude:

```
Call get_server_info
```

You should see a response showing the LoreConvo version and status `ok`. Then ask:

```
List my 3 most recent LoreConvo sessions
```

If LoreConvo is working, Claude returns sessions from your local `~/.loreconvo/` store --
the same sessions you have in Claude Code.

### Saving and recalling in Chat and Desktop Home

The SessionEnd and SessionStart hooks (above) are Claude Code-only. They do NOT run in Chat or the merged Desktop Home tab (Cowork was merged into Home in August 2026). To save sessions from these surfaces, use manual checkpoint saves:

**At the end of a conversation or at key checkpoints, ask Claude:**
```
Save this session to LoreConvo with project "my_project"
```

Claude calls `save_session` directly. Use the `--project` name that matches your other sessions so they stay grouped in search results.

**For long conversations in Chat/Home, prevent duplicate saves by reusing the session ID from the first save:**

1. Save the first checkpoint: "Save this conversation checkpoint to LoreConvo as project my_project"
   - Claude returns a session ID (e.g., `<session-id>`)
2. At the next checkpoint: "Update session <session-id> with these new decisions: ..."
   - Claude reuses the same session ID, updating the record instead of creating a duplicate

**For first-turn context recall in hook-less surfaces:**

Ask Claude to load prior context before you start the work:
- "What did we decide about X last week?"
- "Load context for project my_project"
- "Get my 3 most recent sessions"

Claude calls `get_recent_sessions()` or `get_context_for()` to retrieve and inject relevant prior sessions at the start, eliminating the need to re-explain context.

### Browser-based Claude.ai (export-to-chat.sh)

If you use Claude through a browser at claude.ai (not the desktop app), LoreConvo is
not available as an MCP server. As a workaround, `export-to-chat.sh` (included in the
repo) exports your most recent sessions as text you can paste into a Chat window to
give Claude context. This is a one-time paste, not a live connection. For persistent
memory across browser sessions, switch to Claude Desktop and follow the Desktop setup
above.

---

## Setting Up Auto-Save and Auto-Load

Install these hooks once and every session is captured automatically -- no `save_session`
call needed. When you finish a session, the SessionEnd hook saves a structured summary
(decisions, artifacts, open questions) to your local database. When you start a new
session, the SessionStart hook loads the most relevant recent context back in.

This uses Claude Code hooks.

After running `install.sh`, add the hooks to `~/.claude/settings.json`:

```json
{
  "hooks": {
    "SessionStart": [
      {
        "matcher": "",
        "hooks": [
          {
            "type": "command",
            "command": "/Users/YOUR_USERNAME/projects/loreconvo/hooks/on_session_start.sh"
          }
        ]
      }
    ],
    "SessionEnd": [
      {
        "matcher": "",
        "hooks": [
          {
            "type": "command",
            "command": "/Users/YOUR_USERNAME/projects/loreconvo/hooks/on_session_end.sh"
          }
        ]
      }
    ]
  }
}
```

Replace `YOUR_USERNAME` with your actual Mac username.

> **If hooks were silently not running:** This was a known issue fixed in the 2026-04-06
> release. The install script now sets the correct execute permissions. If you installed
> before that fix, run `bash install.sh` again from your loreconvo directory to fix it.

### MEMORY.md Auto-Indexing

If your project has a `MEMORY.md` file, the SessionStart hook automatically indexes it into LoreConvo at the start of each session. No extra setup is required -- it happens as part of the hook you already configured above.

The MEMORY.md content is stored as a searchable entry tagged `memory_md`. Claude can find it alongside regular session history when you ask it to recall project conventions or decisions.

**To point LoreConvo at a specific project directory** (instead of the current working directory), add `LORECONVO_PROJECT_PATH` as an env flag in your `claude mcp add` command:

```bash
claude mcp add --scope user \
  "--env=LORECONVO_PRO=<your-license-key>" \
  "--env=LORECONVO_PROJECT_PATH=/Users/YOUR_USERNAME/projects/my_project" \
  loreconvo -- \
  uvx --from loreconvo[server]==<version> loreconvo
```

Replace `YOUR_USERNAME` and `my_project` with your actual values. Use the full absolute path -- do not use `~` or `$HOME`.

If you have multiple projects, leave `LORECONVO_PROJECT_PATH` unset. The hook will use wherever Claude Code is opened as the project directory, which is correct for most setups.

---

### PreCompact Hook (Recommended)

LoreConvo can also save your session before Claude Code compresses the context window.
This fires both when you manually run `/compact` and when Claude Code automatically
compresses because the context limit was reached. No session context is lost.

Add the PreCompact hook to your `~/.claude/settings.json` alongside the SessionStart
and SessionEnd hooks above:

```json
{
  "hooks": {
    "PreCompact": [
      {
        "matcher": "",
        "hooks": [
          {
            "type": "command",
            "command": "/Users/YOUR_USERNAME/projects/loreconvo/hooks/scripts/on_pre_compact.sh",
            "timeout": 30
          }
        ]
      }
    ]
  }
}
```

Replace `YOUR_USERNAME` with your actual Mac username.

After adding this hook, restart Claude Code. You can verify it is working by running
`/compact` and then checking `~/.loreconvo/hook.log` for a line like:

```
[Mon Apr 21 10:00:00 PDT 2026] pre-compact (manual): <session-id>
```

If you see that line, the hook is saving your session before compaction.

---

### Periodic Snapshots (Opt-In)

Set `LORECONVO_CAPTURE_INTERVAL` to a number of tool calls (for example `25`) in the environment Claude Code
starts from, and the plugin saves a snapshot of the running session every that many calls. Leave it unset to
keep snapshots off. The final save at session end replaces the snapshot. While it is on, a short Python
process runs on every tool call to count them. If you chose a summarizer provider, each snapshot also retries
up to three finished sessions that still have no LLM summary, under your key and the daily cap.

### Post-Turn Capture (Opt-In, Pro)

Post-turn capture takes a lightweight snapshot after every N tool calls during a session. Unlike the SessionEnd hook (which saves once at the end), post-turn capture builds an incremental record of how your session evolved -- useful for long-running or complex sessions where mid-session state matters.

**This hook is opt-in and disabled by default.** The plugin registers it as a PostToolUse event, but it exits immediately unless you set the environment variable below.

**To enable,** add `LORECONVO_POST_TURN_CAPTURE=1` to your `claude mcp add` command:

```bash
claude mcp add --scope user \
  "--env=LORECONVO_POST_TURN_CAPTURE=1" \
  "--env=LORECONVO_PRO=<your-license-key>" \
  loreconvo -- \
  uvx --from loreconvo[server]==<version> loreconvo
```

**How it works:**

1. **Stage 1 (fast, every N tool calls):** `post_turn_capture.py` enqueues a snapshot to `~/.loreconvo/capture_queue/` and exits. The interval is per-session and controlled by `LORECONVO_TURN_CAPTURE_INTERVAL` (default: every 10 tool calls).
2. **Stage 2 (async worker):** `capture_worker.py` drains the queue, summarizes captured content using the active summarizer backend (default `claude-haiku-4-5-20251001`), and saves to your database.

**Environment variables:**

| Variable | Default | Description |
|----------|---------|-------------|
| `LORECONVO_POST_TURN_CAPTURE` | `0` | Set to `1` to enable. Any other value disables. |
| `LORECONVO_TURN_CAPTURE_INTERVAL` | `10` | Tool calls between snapshots (per session). |
| `LORECONVO_TURN_CAPTURE_MAX_CALLS_PER_DAY` | `100` | Daily cap on Haiku API calls across all sessions. |

**Requirements:**

- **Pro license required.** The worker checks your Pro license before making API calls.
- **No `anthropic` package needed.** Summarization uses LoreConvo's built-in HTTP client.
- **API key required.** Set `LORECONVO_ANTHROPIC_API_KEY` in your environment. The generic `ANTHROPIC_API_KEY` is not used. Post-turn capture follows the summarizer backend selected below; it calls the provider you chose. The worker waits up to 5 s for Anthropic and up to the backend's `timeout_s` (600 s for `ollama-local`) otherwise; it runs detached, one inference at a time, so a slow local model never blocks your turn.

**Queue cleanup:** Queue entries older than 7 days are discarded automatically. If the daily cap is reached, remaining queue entries are held until the next day.

---

## Choosing a summarizer provider

Available from LoreConvo 0.13.0. Older builds ignore these settings and keep
using Anthropic whenever `LORECONVO_ANTHROPIC_API_KEY` is set (after a downgrade, a setup that
uses only the new variables below is unconfigured: nothing is sent).

**Nothing is sent until you choose a provider and a model.** Summaries send a redacted excerpt of your
sessions to an LLM provider, so LoreConvo has no default provider and no default model.

### Simple config (recommended)

| Environment variable | `config.json` key (`summarizer`) | Meaning |
|----------------------|----------------------------------|---------|
| `LORECONVO_SUMMARIZER_API_TYPE` | `api_type` | `anthropic`, `openai`, `openrouter`, `ollama` or `openai-compatible` (required) |
| `LORECONVO_SUMMARIZER_MODEL` | `model` | model id at that provider (required, no default) |
| `LORECONVO_SUMMARIZER_BASE_URL` | `base_url` | `openai-compatible` only (required there, rejected for the others) |
| `LORECONVO_SUMMARIZER_API_KEY` | (never stored) | the one key variable; not needed for `ollama` |

The environment wins over `config.json`. The key is read from the environment only. Setting any of these
without both `api_type` and `model`, or together with `LORECONVO_SUMMARIZER_BACKEND` / `summarizer.backend`,
is an error and nothing is sent. Check your setup (no request is made, no key is printed):

```
python -m loreconvo.core.summarizer_backends --check
```

The output includes `source: simple-config`.

**Plugin installs with a settings screen:** this applies only if the plugin's settings in Claude show Summarizer
fields. An install from the Labyrinth Analytics marketplace has none and uses the variables above. A plugin
that shows them reads none of those variables from your shell. Set its four settings instead: *Summarizer provider* (`summarizer_api_type`), *Summarizer model*
(`summarizer_model`), *Summarizer base URL* (`summarizer_base_url`, `openai-compatible` only; your key is sent
to this address, so use only a provider you trust) and *Summarizer API key* (`summarizer_api_key`, stored as
a secret). The key setting is used only for the provider you name, never for the legacy Anthropic variable.
**Upgrading:** if you previously set only the API key, summaries stop until you choose a provider and model.
**Checking the plugin:** plugin settings are not visible in your terminal, so the `--check` command above does
not cover them. After your next session ends, open `~/.loreconvo/summarizer.log`: it names a missing or wrong
provider, model or base URL. If nothing new was written there, the API key setting is probably empty.

**Deprecation notice:** setting only `LORECONVO_ANTHROPIC_API_KEY` still summarizes with `anthropic` /
`claude-haiku-4-5-20251001` for now, but that implicit default is deprecated. Every summarizer run logs
a `DEPRECATED` line to `summarizer.log`, and `--check` prints it (`source: legacy-implicit-default`).
The default ends no earlier than 90 days after this release (the date is in the CHANGELOG); after that,
`LORECONVO_ANTHROPIC_API_KEY` alone sends nothing. To keep Anthropic summaries, set
`LORECONVO_SUMMARIZER_API_TYPE=anthropic`, `LORECONVO_SUMMARIZER_MODEL=<model>` and
`LORECONVO_SUMMARIZER_API_KEY=<key>`.

**Setup prompt** -- paste this into your own Claude Code, Codex or similar:

```
I use LoreConvo and want to turn on optional AI session summaries. Summaries send a redacted excerpt of my
sessions to an LLM provider, so I must choose the provider and model myself. Please help me set it up:

1. Ask me which provider I want: anthropic, openai, openrouter, ollama (local, nothing leaves my machine),
   or openai-compatible (I will give you the base URL). Do not suggest or pick one for me.
2. Ask me which model id to use with that provider. Do not pick a default model.
3. Tell me where the API key goes: the environment variable LORECONVO_SUMMARIZER_API_KEY. Do not ask me to paste
   the key into this chat or into any file in a repository. Help me set it in my shell profile or secret store myself.
   (ollama needs no key.)
4. Write the non-secret settings: set LORECONVO_SUMMARIZER_API_TYPE and LORECONVO_SUMMARIZER_MODEL in my environment
   (and LORECONVO_SUMMARIZER_BASE_URL for openai-compatible), or write summarizer.api_type / summarizer.model
   (and base_url) under "summarizer" in ~/.loreconvo/config.json, keeping every other setting in that file.
5. Run: python -m loreconvo.core.summarizer_backends --check   -- it makes no request and never prints a key.
   Show me the output and confirm that "source" says simple-config and the provider and model are the ones I chose.
6. Tell me what will be sent: a redacted excerpt of my sessions goes to the provider I chose, under my key.
```

### Advanced: backend ids and overlays

All three summarization paths use the selected backend: the background summarizer (Pro,
upgrades auto-saved sessions to LLM-quality summaries), post-turn capture (Pro), and
`save_session(summarize=True)`. A backend is one of three kinds:

| Backend id | What it is | Key it reads |
|------------|-----------|--------------|
| `anthropic-haiku` | Anthropic Messages API, `claude-haiku-4-5-20251001` | `LORECONVO_ANTHROPIC_API_KEY` |
| `ollama-local` | A local [Ollama](https://ollama.com) server at `http://127.0.0.1:11434/v1` (OpenAI-compatible Chat Completions), model `gemma4` | none required |
| your own id | Any endpoint that accepts the OpenAI Chat Completions request shape (`POST {base_url}/chat/completions`, `Authorization: Bearer`) | `LORECONVO_<ID>_API_KEY`, derived from the id (hyphens become underscores) |

The built-in `ollama-local` sends think off and `num_ctx` 32768. `gemma4` was tested at about 1-5 minutes per summary on a laptop; run `ollama pull gemma4` first.

**Select a backend** with `LORECONVO_SUMMARIZER_BACKEND=<id>` or with `summarizer.backend` in
`~/.loreconvo/config.json`. The environment variable wins. Naming an id is an explicit choice. With nothing chosen, see the simple
config and the deprecation notice above.

**Define your own backend** in `config.json` (other settings in the file are untouched):

```json
{
  "summarizer": {
    "backend": "my-provider",
    "backends": {
      "my-provider": {
        "protocol": "openai-chat",
        "base_url": "https://api.example.com/v1",
        "model": "my-model",
        "extra_body": {"store": false, "reasoning_effort": "low"},
        "max_input_chars": 40000,
        "max_output_tokens": 4096,
        "timeout_s": 60
      }
    }
  }
}
```

Then set `LORECONVO_MY_PROVIDER_API_KEY` in the environment. Rules:

- `protocol` is `openai-chat` or `anthropic-messages` (for the latter, `base_url` is the complete Messages endpoint).
- `base_url` must be `https://`. Plain `http://` is accepted only for `127.0.0.1`, `::1` or `localhost`, and those loopback targets bypass any `HTTP(S)_PROXY`. No userinfo, query or fragment. HTTP redirects are refused, so a key is never forwarded to another host.
- `extra_body` may contain only `store`, `reasoning_effort`, `temperature`, `top_p` and `seed`, with plain values; it may also contain `think` (`true` or `false`) and `options` with only `num_ctx` (an integer from 1024 to 1048576), for example for a local Ollama overlay. `max_tokens_field` may be `max_tokens` (default) or `max_completion_tokens` for endpoints that require the newer name.
- Limits: `max_input_chars` 1000 to 2000000, `max_output_tokens` 64 to 8192, `timeout_s` 1 to 300 (1 to 900 for loopback `http://` openai-chat backends, where the default is 600; other backends default to 60).
- A backend id matches `^[a-z][a-z0-9-]{0,31}$`, may not reuse a built-in id, and may not derive a built-in key name (so `anthropic` is rejected). Keys are read only from the environment, never from `config.json`.
- Daily cap (`LORECONVO_SUMMARIZER_DAILY_CAP`) and the per-session retry budget apply to every backend.
- The default output limit is 4096 tokens so reasoning models are not cut off; a reply that stops at the token limit is logged as `truncated_max_tokens` and never stored as a summary.

**Reasoning models** (for example `qwen3.5`) can spend the whole output budget on hidden reasoning
and return nothing. LoreConvo reports this as `reasoning_exhausted_output` in the log. Fix it with a
per-model overlay that turns reasoning off:

```json
{"summarizer": {"backend": "my-qwen", "backends": {"my-qwen": {
  "protocol": "openai-chat", "base_url": "http://127.0.0.1:11434/v1",
  "model": "qwen3.5:9b", "key_optional": true, "timeout_s": 120,
  "extra_body": {"reasoning_effort": "none"}}}}}
```

**Latency.** `save_session(summarize=True)` waits at most 30 seconds, then saves the raw summary.
The background summarizer and capture worker wait up to `timeout_s`. Local models cost no money per
call but use CPU/GPU, memory and battery; quality and speed are your trade-off. The daily caps still apply.

**Fail closed.** A missing, unknown or invalid backend, or a selected backend whose key is unset,
skips summarization with one line in `~/.loreconvo/summarizer.log` (`backend config invalid: ...`).
LoreConvo never falls back to a different provider than the one you selected. Sessions keep their
heuristic summary and are retried once the configuration is fixed.

**Check your configuration** without making a request (prints the resolved backend, protocol, host,
and whether its key is set; never the key itself):

```bash
python -m loreconvo.core.summarizer_backends --check
```

**Privacy.** Summarization is off unless you configure it. If you choose a model running on your own
computer (for example through Ollama), the session text is sent only to that local service (the
loopback address). If you choose a remote provider, a redacted excerpt of the session text is sent to
that provider using your own API key, and that provider's data handling applies. Redaction is best
effort. LoreConvo cannot control your Ollama installation: if you bind Ollama to a network interface or
expose it through a tunnel, other hosts may reach it, so keep the default loopback binding.

---

## Memory Recall (Dreaming)

Starting with v0.6.0, LoreConvo can consolidate your session history into a persistent memory digest. After you have saved 10 or more sessions, run the consolidation tool once to give Claude a compact summary of your project's standing decisions, open questions, and tech stack facts. The digest is automatically injected at session start from then on.

### How to run consolidation

Ask Claude:

> "Run consolidate_memories for the side_hustle project."

Claude calls `consolidate_memories` with your project name. The tool analyzes your recent sessions and writes a digest. You will see a summary of decisions extracted, open questions found, and a formatted markdown brief.

**Free tier:** up to 3 on-demand consolidations per day. Pro users have unlimited runs.

### After a consolidation run

The digest is injected into every future session start automatically. If you want to read it without running a new consolidation, ask:

> "Show me the current memory digest for side_hustle."

Claude calls `get_memory_digest` and returns the stored digest.

To see a log of all consolidation runs, ask:

> "Show me the consolidation log for side_hustle."

Claude calls `get_dream_log` and returns timestamps, session counts, and trigger information for recent runs.

### Disabling digest injection

If you want to suppress digest injection for a project without deleting the digest, set the environment variable:

```
LORECONVO_DREAM_INJECT=false
```

Add it via `--env=LORECONVO_DREAM_INJECT=false` in your `claude mcp add` command. This disables injection globally across all projects. To disable injection for one project only, ask Claude to call `get_memory_digest` with `disable=true`.

### Known limitations (v0.6.0)

- **Heuristic mode only:** `consolidate_memories` supports `mode='heuristic'` only. Requesting `mode='llm'` returns `status='mode_unavailable'` and runs nothing. The `no-llm` tag has no effect today; all sessions are processed.
- **Bulk imports leave the digest stale.** If you import a batch of sessions, the digest is not updated until you run `consolidate_memories` again. LoreConvo uses the `updated_at` timestamp on the digest to determine freshness -- importing sessions does not update that timestamp.
- **Project or surface renames strand the digest.** Digests are keyed by project name and surface. If you rename a project in `--project` tags, the old digest is no longer linked. Run `consolidate_memories` again after renaming.
- **Free-tier rate limit is enforced in the MCP layer.** The 3/day limit applies to calls through the MCP tool. The Python consolidation library does not enforce this limit if called directly.

### Setting session expiry (TTL)

You can mark any session to expire on a specific date. After the date passes, the session is hidden from search results and the auto-load hook -- but it is not deleted and can be recovered manually.

Ask Claude:

> "Set the debugging notes session to expire on June 1st, 2027."

Claude calls `set_session_expiry` with the session UUID and the ISO 8601 expiry date. To clear an expiry you previously set, ask Claude to call `set_session_expiry` with `expires_at=null`.

---

## Verifying the Installation

After connecting LoreConvo to Claude Code or Cowork, verify it is working:

**In Claude Code**, run:

```
/mcp
```

You should see `loreconvo` listed. Then ask Claude:

```
Call the get_recent_sessions tool with limit 5
```

If LoreConvo is working, Claude will respond with a list of your recent sessions
(or an empty list if this is your first time). If you see an error, check the
Troubleshooting section below.

---

## Troubleshooting

**"Module not found" or "command not found" error**

Usually the pinned environment is incomplete or stale. Refresh it -- uvx rebuilds
the environment from scratch:

```bash
uvx --refresh --from loreconvo[server]==<version> loreconvo
```

Use the same version your client is configured with (see `.mcp.json`). There is
no `.venv/` to delete: since the unified-uvx release, nothing is pip-installed
into the source tree.

**Hooks are not running (no auto-save/load)**

Check that the hook scripts have execute permission:

```bash
ls -la /path/to/loreconvo/hooks/
```

You should see `-rwxr-xr-x` for the `.sh` files. If you see `-rw-r--r--` (no `x`), run:

```bash
chmod +x /path/to/loreconvo/hooks/on_session_start.sh
chmod +x /path/to/loreconvo/hooks/on_session_end.sh
chmod +x /path/to/loreconvo/hooks/scripts/on_pre_compact.sh
```

Or simply re-run `bash install.sh` -- it sets the permissions automatically.

**`$HOME` or `~` not expanding in settings.json**

Claude Code does not expand shell variables in `settings.json`. Replace any `~` or
`$HOME` with the full absolute path to your home directory
(e.g., `/Users/debbie` instead of `~`).

**Free tier limit reached**

The free tier supports up to 50 sessions. When you reach the limit, `save_session`
returns a message explaining how to upgrade. Contact Labyrinth Analytics for a Pro
license key, then re-run `claude mcp add --scope user` with `--env=LORECONVO_PRO=<your-key>` included.

**"loreconvo stopped running" banner in Claude Desktop (or "Server disconnected" in Claude Code)**

This banner appears when the LoreConvo MCP server exits unexpectedly. The server
stays alive indefinitely while your client keeps the connection open (even if idle for 24+ hours).
Idle connections release database resources every 5 minutes but do not exit, so Claude Desktop
and Claude Code can park a connection without seeing false-failure banners.

If you see this banner, upgrade to the latest version:

```bash
# Update your Claude Code config to pin the latest version
claude mcp add --scope user \
  loreconvo -- \
  uvx --from loreconvo[server]==0.13.2 loreconvo
```

The pin above is the version current when this guide was generated; check `https://pypi.org/project/loreconvo/` for newer releases.

Then restart Claude Code or Desktop. The server will no longer hard-exit on idle.

**Update check (new releases)**

When the server starts, it asks PyPI once for the latest LoreConvo version. If a
newer release exists, it writes one line to the server's stderr log that names
the version and shows how to change your pin. The check sends one plain GET to
the PyPI JSON API with a generic User-Agent and no identifiers. It runs in the
background and never delays startup. `get_server_info` reports the result under
`update_check`.

To turn the check off, set `LORECONVO_DISABLE_UPDATE_CHECK=1` in the server's
environment. With it set, no network call is made at all.

**Duplicate LoreConvo instances (Claude Desktop spawning 2+ servers)**

Claude Desktop may spawn multiple LoreConvo MCP servers if both a Plugin AND a manual
`~/.claude.json` config entry are active at the same time. Check your configuration:

1. **Via Plugin:** Run `/plugin list` in Claude Desktop. If you see `loreconvo` listed, the
   plugin is active.
2. **Via ~/.claude.json:** Check if LoreConvo is listed there:
   ```bash
   cat ~/.claude.json | grep -A 5 loreconvo
   ```

If you see LoreConvo in BOTH places, remove one:

- **Keep the Plugin (recommended):** Edit `~/.claude.json` and delete the entire `loreconvo` entry.
- **Keep manual config:** Remove the plugin via `/plugin remove loreconvo@labyrinth-analytics-claude-plugins`.

Then restart Claude Desktop. You should see only one LoreConvo instance in the logs.

---

## Upgrading

To upgrade LoreConvo to the latest version:

```bash
cd /path/to/loreconvo
git pull
bash install.sh
```

The installer detects the existing venv and updates it in place. Your session data
at `~/.loreconvo/sessions.db` is preserved.

---

## Schema Migrations

Schema migrations are automatic -- there is no manual step. When a new version of
LoreConvo adds database columns or tables, the migration runs the next time LoreConvo
starts after you upgrade (when the MCP server loads or you run any CLI command). Your
session data at `~/.loreconvo/sessions.db` is preserved.

Migrations are idempotent (safe to run repeatedly) and apply in-place, so upgrading
from any earlier version brings your existing database fully up to date with no action
on your part. For example, the v0.7.0 upgrade automatically adds the `summary_source`,
`summary_retry_count`, and `fallback_reason` columns and creates the `cap_state` and
`schema_migration_log` tables needed for async LLM summarization.

---

## Data Storage

All session memory is stored locally at `~/.loreconvo/sessions.db`. Nothing is sent
to any cloud service. You own your data.

---

## Privacy Note: summarize=True

By default, LoreConvo stores session data locally with no external network calls.
If you pass `summarize=True` to `save_session`, LoreConvo sends the session summary
to the summarizer provider and model you chose (see "Choosing a summarizer provider")
to produce a compressed version before saving locally. This is opt-in and disabled by default.

When `summarize=True`:
- Your redacted session summary is transmitted to the provider you chose (for example Anthropic, subject to
  Anthropic's [Privacy Policy](https://www.anthropic.com/legal/privacy)); with `ollama` it goes only to
  your local Ollama service.
- If no provider and model are chosen, the key is not set, or the API call fails for any reason, LoreConvo
  falls back to saving the raw summary. Session saves never fail due to this feature.
- The call waits at most 30 seconds, then the raw summary is saved.
- This path follows the summarizer provider selection (see "Choosing a summarizer provider").

---

## Automatic secret redaction (v0.11.0+)

LoreConvo redacts common secret patterns before anything is written to your store,
before content is sent to Claude for summarization, and before results are returned.
Patterns that are redacted automatically:

- AWS access keys and secret keys (`AKIA...`, `aws_secret_access_key = ...`)
- Generic credential assignments (`password=...`, `token: ...`, `api_key = ...`)
- Bearer tokens and JWTs in authorization-style values
- PEM private keys (`-----BEGIN ... PRIVATE KEY-----` headers and similar)

The redaction covers the text you and your agents write: sessions, memory items,
imports, project descriptions and instructions, persona notes, anti-pattern reasons,
and agent context topics. Short labels that LoreConvo matches exactly are stored as
given: tags, skill names, project names, persona names, agent names, external ids,
metadata keys, link types, and anti-pattern sources. Do not put a secret in a label.

### Scanning sessions saved before v0.11.0

To clean up any secrets stored before this update, run:

```bash
loreconvo-scan-secrets
```

This command scans the sessions and memory items in your store (default:
`~/.loreconvo/sessions.db`) and reports any matches without changing anything. Add `--apply` to redact matches in place:

```bash
loreconvo-scan-secrets --apply
```

The apply mode is transactional and fails closed on any lock or row error. If matches
are found, rotate the credential -- redacting the value from the store does not
invalidate it elsewhere.

Pro users should run `loreconvo-rebuild-index` after `--apply` to remove any
redacted content from the semantic search index.

---

## Conversation text (v0.12.0+)

LoreConvo stores the text of your conversations (your messages and the
assistant's text replies) in the local database, so search can find details a
summary leaves out. Text is captured for sessions recorded by the Claude Code
and Cowork hooks and, from v0.13.1, for sessions saved from inside Codex: Codex
passes its thread id (`CODEX_THREAD_ID`) with the save, and LoreConvo reads that
conversation from `~/.codex/sessions`. Cursor, Hermes and Antigravity sessions
are stored as summaries only for now. Tool
calls, tool results, shell/slash-command output, the assistant's thinking and
system reminders are excluded. The text stays on your machine; team export, import and the
Anthropic export do not include it. Known secret formats (API keys, tokens,
private key blocks) are replaced with `[REDACTED]` before storage -- this is
pattern matching and does not recognize every sensitive thing you might
paste. Storage is on by default (roughly 50 to 70 KB per session).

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

**Backfill expectations.** `verbatim backfill --apply` restores text only from
transcripts still on disk, so sessions whose transcript is gone stay
summary-only; run the dry run first to see the counts. Cowork sessions are
eligible through the same reader, but only when their transcript is found; a
session with no known transcript is skipped. Sessions that already have stored
text are skipped entirely, so partly stored sessions are not topped up. Backfill
refuses to apply while capture is off. An explicit backfill restores text that
`verbatim delete` removed, if the transcript still exists.

## Security note for Pro users

When you enable the Pro tier and build the semantic index, LoreConvo creates a
`sessions.lance/` directory under your data root (default: `~/.loreconvo/`). This
directory stores vector representations (embeddings) of your session titles and
summaries. The directory is protected with mode 700 (owner-only access on POSIX
systems).

If you back up your data root, include this directory in your backup -- and treat
the backup with the same sensitivity as the source data, since the vectors encode
the semantic content of your session history.

### HuggingFace Hub network calls (Pro tier)

The Pro tier loads the BGE-small-en-v1.5 embedding model (~130 MB) from HuggingFace
on first use. This is a one-time download. After the download, inference runs entirely
locally -- no session data is transmitted to HuggingFace.

However, the `huggingface-hub` library (a dependency of `fastembed`) may
make occasional metadata checks to the HuggingFace API after the initial download --
for example, to verify model card updates. No session content is included in these
requests, but they are outbound network calls.

If you want to ensure LoreConvo makes no network calls after the initial model
download, set this environment variable:

```
HF_HUB_OFFLINE=1
```

Add it to your `claude mcp add` command:

```bash
claude mcp add --scope user \
  "--env=LORECONVO_PRO=<your-license-key>" \
  "--env=HF_HUB_OFFLINE=1" \
  loreconvo -- \
  uvx --from loreconvo[server]==<version> loreconvo
```

With `HF_HUB_OFFLINE=1`, the model loads from the local cache and all HuggingFace
API requests are blocked. Make sure the model has been downloaded at least once before
setting this flag, or semantic search initialization will fail.

---

## How LoreConvo Accesses Your Data

LoreConvo provides three ways to read and write your session memory:

**MCP tools** are the primary method. Claude uses these automatically during sessions -- tools
like `save_session`, `get_recent_sessions`, and `search_sessions` connect through the MCP server.

**CLI commands** let you manage sessions from your terminal independent of any Claude session.
After installation, run `loreconvo-cli --help` to see available commands.

**Bundled scripts** are the automatic fallback. If the MCP server is unavailable (for example,
after a startup timeout or a rejected tool call), LoreConvo switches to these scripts silently.
The plugin skill handles this; no action is needed on your part.

All three methods read and write the same database at `~/.loreconvo/sessions.db`. Switching
between them never causes data loss.

---

## LoreConvo + Claude Code Auto-Memory: How They Coexist

If you use Claude Code's built-in auto-memory alongside LoreConvo, you may wonder
whether they conflict. They do not. They answer different questions and serve different
purposes, and they are designed to work together without friction.

**Claude Code auto-memory (`MEMORY.md`)** is Claude's own mechanism for remembering
persistent facts about you and your project. The model updates a `MEMORY.md` file in your
project's memory directory (`~/.claude/projects/<project>/memory/`) with preferences, standing
decisions, environment details, and reminders. It answers: "What should the model remember
to stay effective in this project?"

**LoreConvo** stores cross-session narratives: what happened during a session, why decisions
were made, which questions are still open, and what artifacts were produced. Each session
summary is saved automatically when you close a Claude Code session (via the SessionEnd
hook), and the most relevant summaries are injected back at the start of your next session
(via the SessionStart hook). LoreConvo works across Claude Code, Cowork, and Chat. It
answers: "What happened last session, what was decided, and what is still unresolved?"

**How they relate:** LoreConvo reads your `MEMORY.md` once per session at startup—it
indexes the content as a searchable entry so you can find relevant project facts
alongside your session history. LoreConvo never modifies `MEMORY.md` and does not claim
ownership of it; Claude Code owns and manages that file. The result is that you can
search LoreConvo for both "what happened in my sessions" and "what conventions is my
project operating under" in a single query—your project facts become part of your
searchable session context.

LoreConvo's unique advantages over `MEMORY.md` alone:
- **Cross-surface:** your session history follows you from Claude Code to Cowork to Chat
- **Searchable history:** full-text search across all your sessions, not just today's snapshot
- **Team memory (Pro):** share session history with teammates -- export sessions to JSON, teammates import with `python -m loreconvo.cli merge` (no server required)
- **Session linking:** explicitly connect related sessions and decisions for audit trails

To run both:

- Install LoreConvo and set up the hooks (see above)
- Use Claude Code's auto-memory as Anthropic ships it -- no extra configuration

That is all. There is no integration step. They work together automatically. If your
`MEMORY.md` file grows large, Claude Code handles that. LoreConvo will continue to
index it at the start of each session.

---

## More Documentation

- [Quickstart Guide](docs/quickstart.md) -- get up and running in 5 minutes
- [CLI Reference](docs/cli_reference.md) -- manage sessions from the terminal
- [MCP Tool Catalog](docs/mcp_tool_catalog.md) -- all <!-- mcp-tool-count:user_facing -->43<!-- /mcp-tool-count --> tools explained in plain English
- [Changelog](docs/CHANGELOG.md) -- what changed in each release
