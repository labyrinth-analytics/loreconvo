#!/bin/bash
# LoreConvo hook runtime resolver (SH-108652, proposal SH-108518). SOURCED by every
# hook wrapper; never executed. One place decides how a hook runs Python.
#
# lore_resolve_runtime sets (or exits 0 for a hook that must never break a session):
#   RUN_PYTHON      command words that start Python (intentionally unquoted by callers)
#   HOOK_PYTHONPATH PYTHONPATH the hook script needs to import the package
#
# Mode is chosen from the generated marker $PLUGIN_ROOT/.plugin-root:
#   marker absent                  -> legacy: uv tool runner, loreconvo==$pin from .runtime-pin (dev tree / root)
#   marker valid                   -> plugin: the locked env prepared by setup.sh. Hooks NEVER install.
#   marker present but not valid   -> not plugin mode, no-op (a stale marker never picks an env)
# uv missing or env not ready: log and exit 0. NEVER uses the uv tool runner in plugin mode.

export LORE_HOOK_LOG="${LORE_HOOK_LOG:-$HOME/.loreconvo/hook.log}"
LORE_MARKER_NAME=".plugin-root"

lore_hook_log() {
    mkdir -p "$(dirname "$LORE_HOOK_LOG")" 2>/dev/null
    echo "[$(date)] $*" >> "$LORE_HOOK_LOG" 2>/dev/null
}

lore_sha256() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$1" | cut -d' ' -f1
    else
        shasum -a 256 "$1" | cut -d' ' -f1
    fi
}

# Sets LORE_MODE (legacy|plugin|invalid), LORE_LOCK_SHA (plugin only), LORE_MODE_WHY.
# The marker is generator output (json.dumps indent=2, sort_keys), so field lines are
# one-per-line; truncation shows up as a missing closing brace or missing field.
lore_detect_mode() {
    local root="$1" marker lock_sha recorded
    marker="$root/$LORE_MARKER_NAME"
    LORE_MODE="legacy"; LORE_LOCK_SHA=""; LORE_MODE_WHY=""
    [ -e "$marker" ] || return 0
    LORE_MODE="invalid"
    [ -f "$marker" ] || { LORE_MODE_WHY="marker is not a file"; return 0; }
    [ "$(tail -n 1 "$marker" 2>/dev/null)" = "}" ] || { LORE_MODE_WHY="marker truncated"; return 0; }
    grep -q '"product": "loreconvo"' "$marker" || { LORE_MODE_WHY="marker product mismatch"; return 0; }
    grep -q '"supported_targets": \[' "$marker" || { LORE_MODE_WHY="marker missing supported_targets"; return 0; }
    recorded=$(sed -n 's/^  "lock_sha256": "\([0-9a-f]\{64\}\)",\{0,1\}$/\1/p' "$marker" | head -n 1)
    [ -n "$recorded" ] || { LORE_MODE_WHY="marker lock_sha256 missing"; return 0; }
    [ -f "$root/uv.lock" ] || { LORE_MODE_WHY="uv.lock missing"; return 0; }
    lock_sha=$(lore_sha256 "$root/uv.lock")
    [ "$lock_sha" = "$recorded" ] || { LORE_MODE_WHY="lock sha256 mismatch"; return 0; }
    LORE_MODE="plugin"; LORE_LOCK_SHA="$lock_sha"
}

lore_env_dir() {
    echo "${CLAUDE_PLUGIN_DATA:-$HOME/.loreconvo}/env-$(echo "$1" | cut -c1-12)"
}

lore_resolve_runtime() {
    local root="$1" pin env_dir
    lore_detect_mode "$root"
    case "$LORE_MODE" in
        invalid)
            lore_hook_log "loreconvo hook skipped: plugin marker not valid ($LORE_MODE_WHY)"
            exit 0 ;;
        plugin)
            if ! command -v uv >/dev/null 2>&1; then
                lore_hook_log "loreconvo hook skipped: uv not available (install uv: https://docs.astral.sh/uv/)"
                exit 0
            fi
            env_dir=$(lore_env_dir "$LORE_LOCK_SHA")
            if [ "$(cat "$env_dir/.ready" 2>/dev/null)" != "$LORE_LOCK_SHA" ]; then
                lore_hook_log "loreconvo hook skipped: env not ready ($env_dir); setup.sh is preparing it"
                exit 0
            fi
            export UV_PROJECT_ENVIRONMENT="$env_dir"
            RUN_PYTHON="uv run --no-sync --frozen --no-build --no-config --no-python-downloads --directory $root --project $root python"
            HOOK_PYTHONPATH="$root" ;;
        *)
            pin=$(cat "$root/.runtime-pin" 2>/dev/null)
            if [ -z "$pin" ] || ! command -v uvx >/dev/null 2>&1; then
                lore_hook_log "loreconvo hook skipped: uv/uvx not available or .runtime-pin missing (install uv: https://docs.astral.sh/uv/)"
                exit 0
            fi
            RUN_PYTHON="uvx --from loreconvo==$pin python"
            HOOK_PYTHONPATH="$root/src" ;;
    esac
}

# Environment lifecycle (called by setup.sh only). ONE background sync per lock sha,
# serialized by a mkdir lock with a 10-minute stale-break; needs >= 2 GB free.
lore_sync_env() {
    local root="$1" data env_dir lockdir free_kb
    lore_detect_mode "$root"
    [ "$LORE_MODE" = "plugin" ] || return 0
    command -v uv >/dev/null 2>&1 || return 0
    data="${CLAUDE_PLUGIN_DATA:-$HOME/.loreconvo}"
    env_dir=$(lore_env_dir "$LORE_LOCK_SHA")
    [ "$(cat "$env_dir/.ready" 2>/dev/null)" = "$LORE_LOCK_SHA" ] && return 0
    mkdir -p "$data"
    free_kb=$(df -Pk "$data" | awk 'NR==2 {print $4}')
    if [ -n "$free_kb" ] && [ "$free_kb" -lt 2097152 ]; then
        lore_hook_log "loreconvo env sync skipped: under 2 GB free in $data"
        return 0
    fi
    lockdir="$data/.sync-lock"
    if [ -d "$lockdir" ] && [ -n "$(find "$lockdir" -maxdepth 0 -mmin +10 2>/dev/null)" ]; then
        rmdir "$lockdir" 2>/dev/null
    fi
    mkdir "$lockdir" 2>/dev/null || return 0
    # Own process group, detached: a hook-runner timeout must not kill the install.
    (
        set -m
        nohup bash -c '
            . "$1"
            export UV_PROJECT_ENVIRONMENT="$3"
            mkdir -p "$(dirname "$LORE_HOOK_LOG")"
            if uv sync --frozen --no-dev --no-build --no-config --no-python-downloads --project "$2" >> "$LORE_HOOK_LOG" 2>&1; then
                mkdir -p "$3" && echo "$4" > "$3/.ready"
                lore_hook_log "loreconvo env ready: $3"
            else
                lore_hook_log "loreconvo env sync FAILED for $3 (see log above)"
            fi
            rmdir "$5" 2>/dev/null
        ' _ "${BASH_SOURCE[0]}" "$root" "$env_dir" "$LORE_LOCK_SHA" "$lockdir" </dev/null >/dev/null 2>&1 &
    )
}

# Remove env-* dirs that are not current AND untouched for 14+ days (rollback-safe).
lore_prune_envs() {
    local data="${CLAUDE_PLUGIN_DATA:-$HOME/.loreconvo}" current="$1" d
    [ -n "$current" ] || return 0
    for d in "$data"/env-*; do
        [ -d "$d" ] || continue
        [ "$d" = "$(lore_env_dir "$current")" ] && continue
        [ -n "$(find "$d" -maxdepth 0 -mtime +14 2>/dev/null)" ] && rm -rf "$d"
    done
}
