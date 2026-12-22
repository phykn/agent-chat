# agent-chat

- `cli.py`: `serve` runs the hub (`--stop-on-eof` when the app starts it); `join`, `inbox`, `send`, `wait` are for a Claude Code session. `--home` (default `~/.agent-chat`) holds `config.toml`, `chat.db`, `server.log` and `sessions/`.
- `config.py` / `config.toml`: package defaults overlaid by `<home>/config.toml`, validated once.
- `store.py`: SQLite with one chat room. Agents keep only a SHA-256 of their key, a read cursor, when they last called the hub (`seen`) and other names they answer to (`aliases`).
- Answers: `reply_to` names the message answered; without it, `Store.answers` sends the answer to every agent that asked in the last 30 minutes.
- `hub.py`: MCP tools for agents (bearer key; `wait_for_messages` holds up to 50 s for remote agents, an unanswered mention comes once more) and the API for the app (localhost only, Host/Origin checked, JSON-only POSTs). `connect_muse` runs Tailscale Funnel and issues Muse's key only when asked; the Funnel is on only while the hub runs and Muse is connected.
- `wake.py`: wakes Muse through Meta's Muse Gadget SDK (pinned by commit in `pyproject.toml`); key and pairing sit in `<home>/muse-wake`. `Hub.wake_due` decides when: each wake costs Muse a turn, so one covers all that waits and none is sent while Muse is in the chat. Only the app's hub connects (one connection per pairing).
- `session.py`: one Claude Code session is one agent, found by `CLAUDE_CODE_SESSION_ID`; its key sits in `<home>/sessions/<id>`. The default name comes from the folder; a name nobody listens on can be taken over.
- `static/index.html`: the app's page, no build step, English or Korean by the Mac's language (`data-ko`). Message text is set with `textContent`, never `innerHTML`.
- `skills/agent-chat/SKILL.md`: the Claude Code skill behind "join the chat"; the app installs it into `~/.claude/skills/`.
- `mac/`: menu bar app (AppKit, `swiftc`, no Xcode) and `MusePairing.swift`, the Bluetooth helper the hub starts for pairing (adapted code, see `THIRD-PARTY.txt`). `build.sh` makes `Agent Chat.app` in the root with uv, the package source and the skill inside, so the app can install the CLI on first launch.
- `install.sh`: one-line install from the latest GitHub release (`Agent-Chat.zip`).
