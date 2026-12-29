#!/bin/bash
# LoreConvo PostToolUse periodic-save hook.
# Saves a rolling snapshot every LORECONVO_CAPTURE_INTERVAL tool calls.
# Disabled by default (LORECONVO_CAPTURE_INTERVAL=0 or unset).

umask 077  # the folder and logs hold project names and session titles

# Fast exit when disabled -- avoids Python startup cost on every tool call
INTERVAL="${LORECONVO_CAPTURE_INTERVAL:-0}"
case "$INTERVAL" in
    *[!0-9]*) exit 0 ;;
esac
if [ "$INTERVAL" -le 0 ]; then
    exit 0
fi

LOG="$HOME/.loreconvo/hook.log"
mkdir -p "$(dirname "$LOG")"

# Log rotation -- keep log under 1 MB (rotate up to 3 copies)
MAX_LOG_BYTES=1048576
if [ -f "$LOG" ] && [ "$(wc -c < "$LOG")" -gt "$MAX_LOG_BYTES" ]; then
    [ -f "${LOG}.2" ] && mv "${LOG}.2" "${LOG}.3"
    [ -f "${LOG}.1" ] && mv "${LOG}.1" "${LOG}.2"
    mv "$LOG" "${LOG}.1"
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PLUGIN_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
# Runtime resolver (SH-108652): plugin mode (locked env) or legacy uvx, one place.
# Hooks must never break a session: it exits 0 when no runtime is available.
. "$SCRIPT_DIR/_runtime.sh"
lore_resolve_runtime "$PLUGIN_ROOT"

INPUT=$(cat)
# $RUN_PYTHON is intentionally unquoted: it must word-split into command + args
echo "$INPUT" | PYTHONPATH="$HOOK_PYTHONPATH" $RUN_PYTHON "$PLUGIN_ROOT/hooks/scripts/periodic_save.py" >> "$LOG" 2>&1

exit 0
