#!/bin/bash
# LoreConvo Stop hook auto-capture.
# Saves session state when the user halts execution mid-session.
# Provides feature parity with claude-mem auto-capture.

umask 077  # the folder and logs hold project names and session titles

LOG="$HOME/.loreconvo/hook.log"
mkdir -p "$(dirname "$LOG")"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PLUGIN_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
# Runtime resolver (SH-108652): plugin mode (locked env) or legacy uvx, one place.
# Hooks must never break a session: it exits 0 when no runtime is available.
. "$SCRIPT_DIR/_runtime.sh"
lore_resolve_runtime "$PLUGIN_ROOT"

INPUT=$(cat)
# SH-100629: timestamp before launch so the breadcrumb fallback can tell
# whether the hook's own handler already wrote a fresher one.
SINCE_EPOCH=$(date +%s)
# $RUN_PYTHON is intentionally unquoted: it must word-split into command + args
echo "$INPUT" | PYTHONPATH="$HOOK_PYTHONPATH" $RUN_PYTHON "$PLUGIN_ROOT/hooks/scripts/stop_save.py" >> "$LOG" 2>&1
EXIT_CODE=$?

if [ "$EXIT_CODE" -ne 0 ]; then
    echo "[$(date)] status: failed (exit $EXIT_CODE)" >> "$LOG"
    # A failure this early could be a module-scope import error that died
    # before stop_save.py's own BootstrapError handler ever ran -- fall back
    # to a generic breadcrumb via plain python3 (no package import needed).
    # No-ops if a richer breadcrumb was already written this run.
    python3 "$PLUGIN_ROOT/hooks/scripts/_write_generic_failure_breadcrumb.py" \
        "stop_save" "$EXIT_CODE" "$SINCE_EPOCH" >> "$LOG" 2>&1
fi

exit 0
