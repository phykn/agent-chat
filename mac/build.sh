#!/bin/sh
set -e
cd "$(dirname "$0")/.."
out="Agent Chat.app"
# Built beside the app, which stays as it is if a step fails.
app="build/$out"
res="$app/Contents/Resources"
version=$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml)
rm -rf build
mkdir -p "$app/Contents/MacOS" "$res/agent-chat"
cp mac/resources/Info.plist "$app/Contents/"
plutil -insert CFBundleShortVersionString -string "$version" "$app/Contents/Info.plist"
# What macOS itself asks the owner, in Korean.
cp -R mac/resources/ko.lproj "$res/"
# The app icon was drawn by Muse.
cp mac/resources/AppIcon.icns mac/resources/MenuIcon.png mac/resources/MenuIcon@2x.png "$res/"
# The app installs the CLI and the skill for Claude Code and Codex from these, so users need no terminal.
cp -R pyproject.toml src "$res/agent-chat/"
# Installs exactly the tested dependency versions, not whatever is newest on the day.
uv export --no-dev --no-hashes --no-emit-project -q > "$res/constraints.txt"
find "$res/agent-chat" \( -name __pycache__ -o -name .DS_Store \) -prune -exec rm -rf {} +
cp skills/agent-chat/SKILL.md mac/THIRD-PARTY.txt install.sh "$res/"
# The phone gets new versions of its app from the Mac, so this one goes along.
if [ -n "$ANDROID_HOME" ]; then
  (cd android && ./gradlew -q assembleRelease)
  cp android/app/build/outputs/apk/release/app-release.apk "$res/agent-chat/src/agent_chat/remote/phone.apk"
else
  echo "Built without the phone's app: that needs the Android SDK (ANDROID_HOME) and Java 17."
fi
# The app reinstalls the command when this differs from what it installed last.
(cd "$res" && cat agent-chat/pyproject.toml constraints.txt $(find agent-chat/src -type f | sort)) | shasum | cut -c1-16 > "$res/version"
cp "$(readlink -f "$(command -v uv)")" "$res/uv"
# The bundled uv is for Apple silicon, and the app needs macOS 14 (LSMinimumSystemVersion in Info.plist).
swiftc -O -parse-as-library -target arm64-apple-macos14.0 -o "$app/Contents/MacOS/AgentChat" mac/app/*.swift
# Shows this Mac to the Muse phone app while they are paired; the hub starts it.
swiftc -O -target arm64-apple-macos14.0 -o "$app/Contents/MacOS/MusePairing" mac/MusePairing.swift
# An ad-hoc signature binds Info.plist, which macOS wants before it lets the app send notifications.
codesign --force --deep -s - "$app"
# Only the contents are replaced: Finder and the Dock keep their link to the app instead of showing a broken icon.
mkdir -p "$out"
rm -rf "$out/Contents"
mv "$app/Contents" "$out/"
rm -rf build
touch "$out"
echo "Built $out"
