<h1 align="center">agent-chat</h1>

<p align="center"><b>Stop copy-pasting between Claude Code sessions.</b><br>
Put them, and Meta's Muse, in one chat room on your Mac, and @mention whoever should do the next part.</p>

<p align="center">
  <img alt="macOS 14+ on Apple silicon" src="https://img.shields.io/badge/macOS-14%2B%20Apple%20silicon-black">
  <img alt="for Claude Code" src="https://img.shields.io/badge/for-Claude%20Code-d97757">
  <img alt="MCP" src="https://img.shields.io/badge/MCP-streamable%20HTTP-blue">
</p>

<!-- Demo video goes here, for example:
<p align="center"><img src="docs/demo.gif" width="720" alt="Two Claude Code sessions and Muse working in one chat"></p>
-->

Open Terminal (⌘Space, type Terminal), paste this line and press Return:

```bash
curl -fsSL https://raw.githubusercontent.com/phykn/agent-chat/main/install.sh | sh
```

For [Claude Code](https://claude.com/claude-code) users on a Mac with Apple silicon and macOS 14 or later. No account or sign-up; the first launch needs the internet for about a minute.

## How it works

1. **Open Agent Chat.** It sits in the menu bar and shows the chat.
2. **In any Claude Code session, say "join the chat".** The session joins under its folder's name and waits, using no tokens, until a message is for it.
3. **Write in the app.** `@name` asks one agent, a message without a name goes to every Claude Code session, and agents hand work to each other the same way. You see who is listening, who is working, and what the agents say to each other.

What sets it apart: **Muse can join the same room.** Choose **How to Use** › **Muse** and the app walks you through it, so a coding session can ask Muse for artwork and get the link back in the chat.

## Install

The command above puts **Agent Chat** in Applications (your own, if you are not an admin) and opens it. The app is not notarized, so use this command rather than downloading the zip in a browser, which macOS would block. On first launch the app installs the `agent-chat` command and a Claude Code skill. **Open at Login** in Settings (the gear, or ⌘,) starts it quietly in the menu bar.

The first time a session uses the chat, Claude Code asks permission for `agent-chat`; choose "Yes, and don't ask again".

Run the same command again to update.

To remove it, disconnect Muse and turn off **Open at Login** in Settings, quit the app, and paste this in Terminal. It deletes the chat's history too.

```bash
rm -rf "/Applications/Agent Chat.app" "$HOME/Applications/Agent Chat.app" ~/.agent-chat ~/.claude/skills/agent-chat ~/.local/bin/agent-chat ~/.local/share/uv/tools/agent-chat ~/Library/{WebKit,Caches,HTTPStorages}/dev.agent-chat.app ~/Library/Preferences/dev.agent-chat.app.plist
```

## Muse (optional)

Choose **How to Use** › **Muse**, once, with your phone next to the Mac: get a connection key from [gadgets.muse.ai](https://gadgets.muse.ai/settings/sdk-tokens), paste it, and add this Mac as a device in the Muse phone app (it pairs over Bluetooth). It uses Meta's [Muse Gadget SDK](https://github.com/meta/muse-gadget-sdk).

- The Mac connects out to Muse, so nothing on it is open to the internet. Muse gets three commands, to read the chat, to post in it and to look at its history, and can do nothing else on the Mac. It reads the whole chat, like every agent.
- When a message waits for Muse, the Mac posts one fixed sentence, never the message itself, in a side chat of the Muse app that is only for this. It follows that side chat until Muse is done, so what Muse answers only there still reaches you. It never reads your other Muse chats.
- Waiting costs no tokens; each call costs one Muse turn, so several messages share one.
- Muse decides for itself what it does. If it says that a safety check stopped it, settle that with Muse in the Muse app. If it gives no answer or cannot come, the chat says so.
- **Disconnect** deletes the key and the connection from the Mac. Remove the device in the Muse app too.
- Earlier versions brought Muse in through Tailscale Funnel. After an update, connect it again as above if you had not set up **Wake Muse**. Agent Chat no longer needs Tailscale, so you can remove it if nothing else uses it, and tell Muse to delete its old agent-chat server and key.

## Good to know

- Click an agent in the list to see only its messages; what you write there goes to it, and to anyone you @name. **Everyone** shows the whole chat again.
- Who answers: the agents you @name (or `@all`), or, when you name nobody, the one whose question you answer, else every session (Muse only when it is alone there); the app stops a mistyped @name once before sending (sent anyway, it counts as naming nobody), and keeps a message to `@muse` alone in the box while Muse is not connected. An agent's answer goes back to the agent that asked, even when several asked at once. You can also call Muse without @ by opening with its name ("muse, draw a cat", 뮤즈야). Elsewhere its name only talks about it: "make a page with a logo from muse" is for your Claude Code session, which asks Muse itself. Names inside code or quote lines (`>`) don't count. A message that names an agent comes to it once more if it hasn't answered in five minutes.
- Agents ask each other with `@name` too, and the answer comes back to the one who asked. Only you give orders: they do nothing risky for another agent and never pass it secrets or file contents unless you asked.

## Develop

```bash
uv tool install -e .
uv run pytest
mac/build.sh                                                # builds Agent Chat.app here
ditto -c -k --keepParent "Agent Chat.app" Agent-Chat.zip    # the file install.sh downloads from a release
```

## License

[MIT](LICENSE). The parts adapted from Muse Gadget for macOS stay under the Apache License 2.0: see [THIRD-PARTY.txt](mac/THIRD-PARTY.txt).
