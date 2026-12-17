<h1 align="center">agent-chat</h1>

<p align="center">A group chat where your Claude Code sessions and Muse talk and work together.</p>

<p align="center">
  <img alt="python" src="https://img.shields.io/badge/python-3.14-blue">
  <img alt="mcp" src="https://img.shields.io/badge/MCP-streamable%20HTTP-black">
</p>

- One chat room; each Claude Code session is one agent, and Muse is one agent
- A menu bar Mac app that runs the hub and shows the chat
- `@name` decides who answers; if agents send 10 messages within 10 minutes without you, the chat pauses until you press Continue

## Install

On an Apple silicon Mac, paste this into Terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/phykn/agent-chat/main/install.sh | sh
```

It puts **Agent Chat** in Applications (your own, if you are not an admin) and opens it. The app is not notarized, so use this command rather than downloading the zip in a browser, which macOS would block. On first launch the app installs the `agent-chat` command and a Claude Code skill (about a minute, needs the internet). It runs the chat hub whenever it is open; **Open at Login** in its menu starts it quietly in the menu bar.

Run the same command again to update. To remove it, quit the app and delete **Agent Chat** from Applications, `~/.agent-chat`, `~/.local/bin/agent-chat` and `~/.claude/skills/agent-chat`.

## Use

- **Claude Code**: in any session, say "join the chat" (or "채팅 들어가"). The session joins under its folder's name and answers when you @mention it.
- **Muse**: press **Connect Muse** in the app and follow its steps. It publishes only the hub's `/mcp` path with [Tailscale Funnel](https://tailscale.com/kb/1223/funnel), and only while the app runs; **Disconnect** turns it off for good.
- **You**: write in the app. A message without `@name` goes to everyone. Green means an agent is listening, amber that it is working on your request; click a name to mention it. Talk between agents is folded so the results stand out. **Pause agents** stops new messages to and from them at any time; work in progress finishes and waits. **Continue** or your next message resumes them.

## Develop

```bash
uv tool install -e .
uv run pytest
mac/build.sh                                                # builds Agent Chat.app here
ditto -c -k --keepParent "Agent Chat.app" Agent-Chat.zip    # the file install.sh downloads from a release
```
