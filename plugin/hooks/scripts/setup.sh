#!/bin/bash
# LoreConvo SessionStart setup: uv prerequisite check, and (plugin mode only) the
# locked-environment lifecycle (SH-108652). Hooks never install; this is the one place
# that does, in a detached background sync, so a session never waits on it.

umask 077  # the folder and logs hold project names and session titles

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PLUGIN_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
. "$SCRIPT_DIR/_runtime.sh"

PLUGIN_DATA="${CLAUDE_PLUGIN_DATA:-$HOME/.loreconvo}"
MARKER="$PLUGIN_DATA/.uv-check-shown"
mkdir -p "$PLUGIN_DATA"

if ! command -v uv >/dev/null 2>&1; then
    if [ ! -f "$MARKER" ]; then
        echo "LoreConvo: 'uv' is required but not installed. Install it with:"
        echo "  https://docs.astral.sh/uv/getting-started/installation/"
        echo "then restart Claude Code. (This message shows once.)"
        touch "$MARKER"
    fi
    exit 0
fi

lore_detect_mode "$PLUGIN_ROOT"
if [ "$LORE_MODE" = "plugin" ]; then
    if [ ! -f "$PLUGIN_DATA/.interpreter-check-shown" ] && ! uv python find ">=3.11,<3.15" >/dev/null 2>&1; then
        echo "LoreConvo: no Python 3.11-3.14 found. Install one (e.g. 'uv python install 3.12') and restart Claude Code."
        touch "$PLUGIN_DATA/.interpreter-check-shown"
    fi
    lore_sync_env "$PLUGIN_ROOT"
    lore_prune_envs "$LORE_LOCK_SHA"
elif [ "$LORE_MODE" = "invalid" ]; then
    lore_hook_log "loreconvo setup: plugin marker not valid ($LORE_MODE_WHY); hooks are no-ops"
fi
exit 0
