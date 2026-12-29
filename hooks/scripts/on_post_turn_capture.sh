#!/bin/bash
# LoreConvo opt-in PostToolUse capture hook.

umask 077  # the folder and logs hold project names and session titles

# Fast exit before runtime startup or filesystem access when disabled.
if [ "${LORECONVO_POST_TURN_CAPTURE:-0}" != "1" ]; then
    exit 0
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PLUGIN_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
. "$SCRIPT_DIR/_runtime.sh"
lore_resolve_runtime "$PLUGIN_ROOT"
LOG="$HOME/.loreconvo/hook.log"
mkdir -p "$(dirname "$LOG")"
INPUT=$(cat)
# $RUN_PYTHON is intentionally unquoted: it must word-split into command + args.
printf '%s' "$INPUT" | PYTHONPATH="$HOOK_PYTHONPATH" $RUN_PYTHON \
    "$PLUGIN_ROOT/hooks/scripts/post_turn_capture.py" >> "$LOG" 2>&1

exit 0
