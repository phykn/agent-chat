#!/bin/sh
# Installs Agent Chat (Apple silicon Macs) into /Applications from the latest GitHub release, then opens it.
set -e
[ "$(uname -m)" = arm64 ] || { echo "Agent Chat needs a Mac with Apple silicon."; exit 1; }
[ "$(sw_vers -productVersion | cut -d. -f1)" -ge 14 ] || { echo "Agent Chat needs macOS 14 or later."; exit 1; }
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
curl -fsSL https://github.com/phykn/agent-chat/releases/latest/download/Agent-Chat.zip -o "$tmp/app.zip"
ditto -x -k "$tmp/app.zip" "$tmp"
# A running copy would keep the old version open. It and its hub must be gone before the new one starts.
app_runs() { pgrep -u "$(id -u)" -x AgentChat >/dev/null; }
hub_runs() { pgrep -u "$(id -u)" -f 'agent-chat serve --stop-on-eof' >/dev/null; }
wait_while() { n=0; while "$1" && [ $n -lt 15 ]; do sleep 1; n=$((n + 1)); done; ! "$1"; }
if app_runs; then
  osascript -e 'with timeout of 15 seconds' -e 'quit app "Agent Chat"' -e 'end timeout' >/dev/null 2>&1 || true
  # An open dialog can hold up quitting; the hub also stops cleanly when the app is ended this way.
  wait_while app_runs || pkill -u "$(id -u)" -x AgentChat || true
  wait_while app_runs || { echo "Agent Chat is still running. Quit it from the menu bar and run this again."; exit 1; }
  wait_while hub_runs || true
fi
# Accounts that cannot write to /Applications get the app in their own Applications folder.
dest=/Applications
[ -w "$dest" ] || { dest="$HOME/Applications"; mkdir -p "$dest"; }
rm -rf "$dest/Agent Chat.app"
mv "$tmp/Agent Chat.app" "$dest/"
echo "Installed $dest/Agent Chat.app"
open "$dest/Agent Chat.app"
