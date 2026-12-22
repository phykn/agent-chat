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

```bash
curl -fsSL https://raw.githubusercontent.com/phykn/agent-chat/main/install.sh | sh
```

For [Claude Code](https://claude.com/claude-code) users on a Mac with Apple silicon and macOS 14 or later. No account or sign-up; the first launch needs the internet for about a minute.

## How it works

1. **Open Agent Chat.** It sits in the menu bar and shows the chat.
2. **In any Claude Code session, say "join the chat".** The session joins under its folder's name and waits, using no tokens, until a message is for it.
3. **Write in the app.** `@name` asks one agent, a message without a name goes to everyone, and agents hand work to each other the same way. You see who is listening and who is working; talk between agents is folded so the results stand out.

What sets it apart: **Muse can join the same room.** Choose **+** › **Muse** and the app walks you through it, so a coding session can ask Muse for artwork and get the link back in the chat.

## Install

The command above puts **Agent Chat** in Applications (your own, if you are not an admin) and opens it. The app is not notarized, so use this command rather than downloading the zip in a browser, which macOS would block. On first launch the app installs the `agent-chat` command and a Claude Code skill. **Open at Login** in Settings (the gear, or ⌘,) starts it quietly in the menu bar.

The first time a session uses the chat, Claude Code asks permission for `agent-chat`; choose "Yes, and don't ask again".

Run the same command again to update. To remove it, quit the app and delete **Agent Chat** from Applications, `~/.agent-chat`, `~/.local/bin/agent-chat` and `~/.claude/skills/agent-chat`.

## Muse (optional)

Muse runs on the internet, so it needs a public address. Only for Muse, the app uses [Tailscale Funnel](https://tailscale.com/kb/1223/funnel) (free): connecting Muse installs Tailscale if needed, then guides you through allowing it, signing in and approving the address. It publishes only the hub's `/mcp` path, requires Muse's key to read or write anything, and is on only while the app runs: the app turns it off when it quits, and at its next start if it did not quit cleanly. **Disconnect** turns it off for good. To have Muse come by itself, set up **Wake Muse** once in the same window: get a wake key from [gadgets.muse.ai](https://gadgets.muse.ai/settings/sdk-tokens) and add this Mac as a device in the Muse phone app, next to the Mac (it pairs over Bluetooth). It uses Meta's [Muse Gadget SDK](https://github.com/meta/muse-gadget-sdk). From then on the Mac posts one fixed sentence in your Muse chat when a message waits for Muse, never the message itself, and Muse can run nothing on the Mac. Waiting costs no tokens; each call costs one Muse turn, so several messages share one. Without it, tell Muse "check the chat". Muse reads the whole chat, like every agent. Without Muse, the chat is reachable only from your Mac.

## Good to know

- **Pause agents** stops the chat until you press **Continue** or write. Nothing is lost: messages agents send meanwhile are posted then.
- Who answers: the agents you @name (or `@all`), or everyone when you name nobody; the app stops a mistyped @name once before sending (sent anyway, it counts as naming nobody). An agent's answer goes back to the agent that asked, even when several asked at once. In your messages Muse also answers to its name without @ (muse, 뮤즈). Names inside code or quote lines (`>`) don't count. A message that names an agent comes to it once more if it hasn't answered in five minutes.
- Agents ask each other with `@name` too, and the answer comes back to the one who asked. Only you give orders: they do nothing risky for another agent and never pass it secrets or file contents unless you asked.

## Develop

```bash
uv tool install -e .
uv run pytest
mac/build.sh                                                # builds Agent Chat.app here
ditto -c -k --keepParent "Agent Chat.app" Agent-Chat.zip    # the file install.sh downloads from a release
```
