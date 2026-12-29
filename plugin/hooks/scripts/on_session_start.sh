#!/bin/bash
# LoreConvo SessionStart hook - auto-loads recent session context
# Receives JSON via stdin with session_id and cwd
# Outputs context summary to stdout (Claude Code injects it into the session)
#
# Production version: stdout goes to Claude, stderr goes to log

umask 077  # the folder and logs hold project names and session titles

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PLUGIN_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
# Runtime resolver (SH-108652): plugin mode (locked env) or legacy uvx, one place.
# Hooks must never break a session: it exits 0 when no runtime is available.
. "$SCRIPT_DIR/_runtime.sh"
lore_resolve_runtime "$PLUGIN_ROOT"

# Read stdin once, log session ID, pipe to Python loader
INPUT=$(cat)
echo "[$(date)] Session load: $(echo "$INPUT" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('session_id','?'))" 2>/dev/null)" >> ~/.loreconvo/hook.log 2>/dev/null

# stdout from auto_load.py goes to Claude Code (injected as context)
# stderr goes to hook.log for debugging
# $RUN_PYTHON is intentionally unquoted: it must word-split into command + args
echo "$INPUT" | PYTHONPATH="$HOOK_PYTHONPATH" $RUN_PYTHON "$PLUGIN_ROOT/hooks/scripts/auto_load.py" 2>> ~/.loreconvo/hook.log

exit 0
