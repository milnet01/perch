#!/usr/bin/env bash
# python-post-edit.sh — PostToolUse hook for Edit/Write.
#
# When a .py file is edited or written, run ruff check (report-only, no --fix)
# so Claude sees any issues in the next tool result instead of discovering them
# later in CI. Silent on success.
#
# No-op outside the project root or outside Python files. Without jq it cannot
# read the payload, and without ruff it cannot check; it says which on stderr.

set -euo pipefail

cd "${CLAUDE_PROJECT_DIR:-.}" 2>/dev/null || exit 0

if ! command -v jq >/dev/null 2>&1; then
    echo "[python-post-edit] jq not installed; post-edit ruff check skipped" >&2
    exit 0
fi

# Parse the hook payload (JSON on stdin) for the edited file path.
file_path=$(jq -r '.tool_input.file_path // empty' 2>/dev/null || true)

[ -z "$file_path" ] && exit 0
[[ "$file_path" == *.py ]] || exit 0
[ -f "$file_path" ] || exit 0
[ -f pyproject.toml ] || exit 0

# The project's venv holds the pinned ruff; one on PATH is the fallback.
ruff=.venv/bin/ruff
if [ ! -x "$ruff" ]; then
    if ! ruff=$(command -v ruff); then
        echo "[python-post-edit] ruff not found; post-edit check skipped" >&2
        exit 0
    fi
fi

# Report-only. Don't --fix; mutating files mid-hook confuses the edit history.
# Keep output tight: if clean, say nothing.
if ! output=$("$ruff" check "$file_path" 2>&1); then
    echo "[python-post-edit] ruff flagged issues in $file_path:"
    printf '  %s\n' "${output//$'\n'/$'\n'  }"
fi

exit 0
