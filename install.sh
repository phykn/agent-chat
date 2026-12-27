#!/bin/sh
# Installs Agent Chat (Apple silicon Macs) into /Applications from the latest GitHub release, then opens it. The app brings its
# new versions with this script too: "get" fetches one, and "change" opens it once the app has put it in its place and quit.
set -e
# Read to its end before anything runs, so a download that breaks off does nothing.
main() {
app="Agent Chat.app"
# Tests have a release of their own.
from=${AGENT_CHAT_RELEASES:-https://github.com/phykn/agent-chat/releases}/latest/download
# Each release is signed with the other half of this key (mac/release.sh). What is not signed so is not installed.
key="ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIL4kh7SHdwQBpUOLdMEKstTfdqJkdsX/M7PKrV//zJoO"

app_runs() { pgrep -u "$(id -u)" -x AgentChat >/dev/null; }
# $2 says how its window was before an update: only one that was in front comes to the front again.
# $3 is "failed" for the version that comes back.
start() {
  case "${2:-front}$3" in
  front) open "$1/$app" ;;
  front*) open "$1/$app" --args "$3" "$2" ;;
  *) open -g "$1/$app" --args ${3:+"$3"} "$2" ;;
  esac
}
hub_runs() { pgrep -u "$(id -u)" -f 'agent-chat serve --stop-on-eof' >/dev/null; }
is_there() { kill -0 "$1" 2>/dev/null; }
# The new app leaves this file in the folder $1 once its chat answers.
works() { [ -e "$1/works" ]; }
is_opening() { ! app_runs && ! works "$1"; }
is_starting() { app_runs && ! works "$1"; }
# While what follows is so, for that many seconds at most; fails if it still is.
wait_while() { n=$(($1 * 5)); shift; while "$@" && [ $n -gt 0 ]; do sleep 0.2; n=$((n - 1)); done; ! "$@"; }

# Fetches the latest version into the folder $1.
get() {
  curl -fsSL "$from/Agent-Chat.zip" -o "$1/app.zip" && curl -fsSL "$from/Agent-Chat.zip.sig" -o "$1/app.zip.sig" ||
    { echo "The download did not work. Check the internet and run this again."; exit 1; }
  echo "agent-chat $key" > "$1/signers"
  ssh-keygen -Y verify -f "$1/signers" -I agent-chat -n agent-chat -s "$1/app.zip.sig" < "$1/app.zip" >/dev/null 2>&1 ||
    { echo "This download is not signed by the maker of Agent Chat, so it is not installed."; exit 3; }
  ditto -x -k "$1/app.zip" "$1" && [ -x "$1/$app/Contents/MacOS/AgentChat" ] ||
    { echo "The download cannot be opened. Run this again."; exit 1; }
}

# Puts the version in the folder $1 into the folder $2. The one there gives way only once the new one is whole, and is kept; if
# macOS lets neither of them move, all stays as it was.
put() {
  rm -rf "$2/.$app.new" "$2/.$app.old"
  if mv "$1/$app" "$2/.$app.new" && { [ ! -e "$2/$app" ] || mv "$2/$app" "$2/.$app.old"; }; then
    mv "$2/.$app.new" "$2/$app" && return
    [ ! -e "$2/.$app.old" ] || mv "$2/.$app.old" "$2/$app"
  fi
  rm -rf "$2/.$app.new"
  return 1
}

case "$1" in
get) get "$2" ;;
change) # For the app, which has put the new version in its place, keeps the one before beside it as .old, and quits now: the
  # folder of the update, that of the app, its process, and how its window is
  wait_while 600 is_there "$4" || { echo "Agent Chat did not quit. The new version opens the next time."; exit 1; }
  start "$3" "$5" || true
  # A version whose chat does not come gives way to the one before. It sets itself up first, which may take a minute.
  wait_while 30 is_opening "$2" || true
  wait_while 180 is_starting "$2" || true
  if ! works "$2" && [ -e "$3/.$app.old" ]; then
    echo "The new version did not start, so the one before is back."
    pkill -u "$(id -u)" -x AgentChat || true
    wait_while 20 app_runs || pkill -9 -u "$(id -u)" -x AgentChat || true
    rm -rf "$3/$app"
    mv "$3/.$app.old" "$3/$app"
    start "$3" "$5" failed
  fi
  rm -rf "$2" "$3/.$app.old" ;;
*)
  [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ] || { echo "Agent Chat needs a Mac with Apple silicon."; exit 1; }
  [ "$(sw_vers -productVersion | cut -d. -f1)" -ge 14 ] || { echo "Agent Chat needs macOS 14 or later."; exit 1; }
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  echo "Downloading Agent Chat..."
  get "$tmp"
  # A running copy would keep the old version open. It and its hub must be gone before the new one starts.
  if app_runs; then
    echo "Closing the running Agent Chat..."
    osascript -e 'with timeout of 15 seconds' -e 'quit app "Agent Chat"' -e 'end timeout' >/dev/null 2>&1 || true
    # An open dialog can hold up quitting; the hub also stops cleanly when the app is ended this way.
    wait_while 15 app_runs || pkill -u "$(id -u)" -x AgentChat || true
    wait_while 15 app_runs || { echo "Agent Chat is still running. Quit it from the menu bar and run this again."; exit 1; }
    wait_while 15 hub_runs || true
  fi
  # Accounts that cannot write to /Applications get the app in their own Applications folder.
  dest=/Applications
  [ -w "$dest" ] || { dest="$HOME/Applications"; mkdir -p "$dest"; }
  put "$tmp" "$dest" || { echo "The new version could not take its place in $dest."; exit 1; }
  rm -rf "$dest/.$app.old"
  echo "Installed $dest/$app"
  start "$dest" ;;
esac
}
main "$@"
