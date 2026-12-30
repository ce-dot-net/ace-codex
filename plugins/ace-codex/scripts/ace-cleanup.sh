#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="${1:-$(pwd)}"
MODE="${2:-dry-run}"  # dry-run | delete-sessions | delete-all
LOCAL_STATE="$REPO_ROOT/.codex/.ace-codex"  # old location (before state moved out of the repo)

# Per-user state folder for this project (outside the repo).
RUNTIME_DIR="$(cd "$(dirname "$0")/../runtime" && pwd)"
STATE_DIR="$(python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path; from ace_codex import runtime_state_dir; print(runtime_state_dir(Path(sys.argv[2])))' "$RUNTIME_DIR" "$REPO_ROOT")"
HOME_STATE="$STATE_DIR"

scope() {
    local path="$1"
    [ -d "$path" ] || { echo "  $path: (absent)"; return; }
    local count
    count=$(find "$path" -type f 2>/dev/null | wc -l | tr -d ' ')
    local size
    size=$(du -sh "$path" 2>/dev/null | awk '{print $1}')
    echo "  $path: $count files, $size"
}

echo "ACE local state scopes:"
scope "$LOCAL_STATE"
scope "$HOME_STATE"
echo ""

case "$MODE" in
    dry-run)
        echo "Mode: dry-run (no changes). Re-run with mode = delete-sessions or delete-all to act."
        ;;
    delete-sessions)
        for path in "$LOCAL_STATE/sessions" "$HOME_STATE/sessions"; do
            [ -d "$path" ] || continue
            echo "Removing $path"
            rm -rf "$path"
        done
        echo "Removed sessions/ from local + CODEX_HOME state. workspace/ and ace.json untouched."
        ;;
    delete-all)
        for path in "$LOCAL_STATE" "$HOME_STATE"; do
            [ -d "$path" ] || continue
            echo "Removing $path"
            rm -rf "$path"
        done
        echo "Full local + CODEX_HOME ACE state removed. .codex/ace.json (repo binding) is left intact."
        ;;
    *)
        echo "Unknown mode: $MODE. Use dry-run, delete-sessions, or delete-all." >&2
        exit 2
        ;;
esac
