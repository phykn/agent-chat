#!/bin/sh
# Puts the version of pyproject.toml on GitHub: the Mac's app, signed, and the phone's. Raise it and commit first, then run
# this with a file that says what is new: mac/release.sh NOTES.md
set -e
cd "$(dirname "$0")/.."
notes=${1:?"Name the file that says what is new."}
version=$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml)
# Made once: ssh-keygen -t ed25519 -N "" -C agent-chat -f ~/.ssh/agent-chat-release. Its public half stands in install.sh, and
# without this one no installed app takes a new version any more: keep a copy.
key="$HOME/.ssh/agent-chat-release"
grep -qF "$(cut -d ' ' -f 1,2 "$key.pub")" install.sh || { echo "install.sh does not have the key of $key.pub."; exit 1; }
[ -z "$(git status --porcelain | grep -vxF "?? $notes")" ] || { echo "Commit first."; exit 1; }
[ -n "$ANDROID_HOME" ] || { echo "The phone's app needs the Android SDK (ANDROID_HOME) and Java 17."; exit 1; }
mac/build.sh
rm -f Agent-Chat.zip Agent-Chat.zip.sig
ditto -c -k --keepParent "Agent Chat.app" Agent-Chat.zip
ssh-keygen -q -Y sign -f "$key" -n agent-chat Agent-Chat.zip
cp android/app/build/outputs/apk/release/app-release.apk Agent-Chat.apk
# Run again after it broke off, it goes on with what is missing.
git tag "v$version" 2>/dev/null || [ "$(git rev-parse "v$version^{commit}")" = "$(git rev-parse HEAD)" ] ||
  { echo "v$version is another commit already. Raise the version."; exit 1; }
git push origin "v$version"
gh release create "v$version" --verify-tag --title "Agent Chat $version" --notes-file "$notes" \
  Agent-Chat.zip Agent-Chat.zip.sig Agent-Chat.apk
# Last: the README's line runs install.sh from main, and that needs the signature.
git push origin main
