#!/bin/sh
# Copy the hooks and tools to a directory on PATH (default: ~/.local/bin). Nothing else is touched:
# registering the hooks in settings.json and enabling the timer are left to you (see README.md).
set -eu
dest="${1:-$HOME/.local/bin}"
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$dest"
for f in hooks/claude-bash-guard hooks/claude-agent-limit tools/claude-session-reaper tools/secret-shapes; do
    install -m 755 "$here/$f" "$dest/"
    echo "installed $dest/$(basename "$f")"
done
echo
echo "Next: merge examples/settings.json into ~/.claude/settings.json (see README.md)."
