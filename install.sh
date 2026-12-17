#!/bin/sh
# Installs Agent Chat (Apple silicon Macs) into /Applications from the latest GitHub release, then opens it.
set -e
[ "$(uname -m)" = arm64 ] || { echo "Agent Chat needs a Mac with Apple silicon."; exit 1; }
[ "$(sw_vers -productVersion | cut -d. -f1)" -ge 14 ] || { echo "Agent Chat needs macOS 14 or later."; exit 1; }
# A running copy would keep the old version open.
osascript -e 'quit app "Agent Chat"' 2>/dev/null || true
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
curl -fsSL https://github.com/phykn/agent-chat/releases/latest/download/Agent-Chat.zip -o "$tmp/app.zip"
ditto -x -k "$tmp/app.zip" "$tmp"
# Accounts that cannot write to /Applications get the app in their own Applications folder.
dest=/Applications
[ -w "$dest" ] || { dest="$HOME/Applications"; mkdir -p "$dest"; }
rm -rf "$dest/Agent Chat.app"
mv "$tmp/Agent Chat.app" "$dest/"
rm -rf "$tmp"
echo "Installed $dest/Agent Chat.app"
open "$dest/Agent Chat.app"
