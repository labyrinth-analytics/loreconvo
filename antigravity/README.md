# LoreConvo for Antigravity

LoreConvo gives your AI agent persistent memory across sessions. When a session ends, you can save a summary of its decisions, artifacts, and open questions. When you start a new session, you can recall the relevant context instead of re-explaining it.

## Prerequisites

- **uv** must be installed. LoreConvo runs through `uvx`, which comes with uv. Install it with `curl -LsSf https://astral.sh/uv/install.sh | sh`, then check with `uvx --version`.
- Nothing else is needed. uvx downloads the latest published release from PyPI and manages its own Python.

## Install

From a clone of this bundle, install it as a local plugin:

```
agy plugin install ./antigravity
```

Then restart Antigravity. The LoreConvo MCP tools are available in your next session.

To check the connection, ask the agent to call `get_recent_sessions` with limit 5. An empty list is normal on first use.

## Free and Pro

- **Free:** works out of the box, up to 50 saved sessions.
- **Pro:** unlimited sessions, semantic search, and more. Pro is activated with the same flow as the other LoreConvo clients: set the `LORECONVO_PRO` environment variable to your license key, or use the existing license activation described in the LoreConvo INSTALL guide. Your key is emailed at checkout.

Design decision: the Pro key is not declared as a plugin variable. Antigravity installs a plugin with its variables disabled until they are configured, so declaring the key would block Free-tier users from installing. Pro users set the key through the existing activation flow instead.

## Permissions

LoreConvo needs two grants before the agent can use it without prompting. Set them in:

Settings -> General -> Advanced -> Tool permissions (global)

1. **MCP Tools:** allow `loreconvo/*`. Use the bare, lowercase form with no `mcp(...)` wrapper.
2. **File reads:** allow `/Users/<user>/.loreconvo` (the absolute path, with no trailing glob). Replace `<user>` with your macOS user name.

Grant only the Lore data directory. Allowing reads of other tools' config directories (such as `.claude` or `.cursor`) lets the agent discover API keys stored there. Do not broaden the file-read grant beyond `~/.loreconvo`.

## Privacy

Session data stays on your machine in `~/.loreconvo`, in a local SQLite database. Nothing is sent to a cloud service by default. The only network calls are the ones you opt into: Pro semantic search downloads its embedding model once from HuggingFace, and summarization calls go to a backend you configure.

## License

Business Source License 1.1 (BUSL-1.1). See the LoreConvo repository for terms.
