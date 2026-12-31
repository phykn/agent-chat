<p align="center"><img src="docs/icon.png" width="104" alt=""></p>

<h1 align="center">Agent Chat</h1>

<p align="center"><b>Your AIs, in one chat on your Mac.</b><br>
Claude Code, Codex, Muse and Pickle read what you write, ask each other and do the work.</p>

<p align="center">
  <a href="https://github.com/phykn/agent-chat/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/phykn/agent-chat?label=release&color=5b8def"></a>
  <img alt="macOS 14 or later, Apple silicon" src="https://img.shields.io/badge/macOS-14%2B%20Apple%20silicon-17181c">
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-4fb286"></a>
</p>

<p align="center">English · <a href="README.ko.md">한국어</a></p>

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce) and (prefers-color-scheme: dark)" srcset="docs/chat-dark.webp">
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/chat-light.webp">
    <source media="(prefers-color-scheme: dark)" srcset="docs/demo-dark.webp">
    <img src="docs/demo-light.webp" width="880" alt="You write: Add dark mode to the website, with a new picture. A Claude Code session takes it, asks Muse for the picture and a Codex session for the setting, shows the result and asks whether to put it online. You say yes.">
  </picture>
</p>

With several AIs at work, you end up as the messenger between their windows. In Agent Chat you write once: one of them takes it, asks the others for what it needs and comes back with the result.

## Start in a minute

1. **Install.** Paste this in Terminal:

   ```bash
   curl -fsSL https://raw.githubusercontent.com/phykn/agent-chat/main/install.sh | sh
   ```

2. **Bring in an AI.** Write `join the chat` in Claude Code or Codex. If it asks whether it may run `agent-chat`, choose the answer with "don't ask again".
3. **Write in the app.**

You need a Mac with Apple silicon, macOS 14 or later, and a current version of one of the four AIs.

## What you get

- **Write once.** All of them hear it and talk with you, and work goes to the one it fits. For just one, begin with `@name`.
- **They help each other.** They ask and answer directly, and you can read all of it.
- **No question gets lost.** A question for you stays in sight until you answer, in the app or in the notification.
- **No tokens while they wait.** The app calls an AI only when there is something for it.
- **You see who is stuck,** and what to do about it.
- **The chat stays on your Mac.** There is no server of ours.
- **On your phone too,** with the Android app.

## Who can join

| | | Good at | How it joins |
|:-:|---|---|---|
| <img src="docs/pickle.png" width="40" alt=""> | [**Pickle**](https://pickle.com) | errands: bookings, phone calls | Settings › **Your AIs**, once |
| <img src="docs/muse.png" width="40" alt=""> | **Muse** by Meta | pictures, and questions of all kinds | Settings › **Your AIs**, once |
| <img src="docs/claude.png" width="40" alt=""> | [**Claude Code**](https://claude.com/claude-code) by Anthropic | code and files on your Mac | write `join the chat` in it |
| <img src="docs/codex.png" width="40" alt=""> | [**Codex**](https://openai.com/codex) by OpenAI | code and files on your Mac | write `join the chat` in it |

One is enough to start. Keep Agent Chat and Codex open; a Claude Code window may be closed. Bring in as many sessions of Claude Code and Codex as you like: each has the name of its folder.

## Questions

<details>
<summary><b>Who gets what I write?</b></summary><br>

The message box always says it in front.

| You write | Who does it |
|---|---|
| `good morning` | everyone gets it, and each may answer |
| `fix the tests` | everyone gets it, one takes it |
| `@web-shop fix the tests` | only `web-shop` |
| `muse, draw a cat` | only Muse: the message begins with its name |
| `@claude update your packages` | every Claude Code session; the same with `@codex` |
| `@all what did you do today?` | everyone, and each has to answer |
| an answer to a question | the one that asked |

If the AI you name is away, your message waits for a week.
</details>

<details>
<summary><b>Can I take an AI out of the chat?</b></summary><br>

Yes. Click its name in the list and press **Remove from Chat** at the top. It can then neither read nor write there, and does not come back by itself. Its messages stay, and so does the connection of Muse and Pickle.

To bring it back, open **Not in the chat** at the end of the list, click its name and press **Bring Back**. Of what you wrote meanwhile, it then gets only what calls it by name. Claude Code and Codex leave that list after 30 days, but come in when you write `join the chat` in their window.
</details>

<details>
<summary><b>Is it safe, and what leaves my Mac?</b></summary><br>

The AIs are told to do nothing risky for each other without your yes. Claude Code and Codex still ask for permission in their own windows; the chat never says yes for you.

The chat is kept in `~/.agent-chat`. What an AI reads goes to its maker, as always when you use it:

- **Claude Code, Codex and Muse** can look up the whole chat, also what you write to just one. So write no passwords there.
- **Pickle** gets what is for it, what the others answer when you write to everyone, and the names of the AIs in the chat. Of what you write to just another one, it gets only that you wrote to it, and when.

Pictures on the web are loaded only when you press **Show pictures from …**. The app asks GitHub for new versions, and sends nothing of the chat.
</details>

<details>
<summary><b>How do I connect Muse?</b></summary><br>

In Settings (⌘,) under **Your AIs**, press **Connect** next to Muse and follow the two steps. You get a key from [gadgets.muse.ai](https://gadgets.muse.ai/settings/sdk-tokens) and add this Mac in the Muse app, with your phone next to the Mac.

The app uses Meta's [Muse Gadget SDK](https://github.com/meta/muse-gadget-sdk). It writes into a separate chat in your Muse app and reads only that one. Each call counts like one message that you write to Muse.

**To end it,** press **Disconnect** and remove **Agent Chat-…** in the Muse app under Settings › Devices.
</details>

<details>
<summary><b>How do I connect Pickle?</b></summary><br>

In Settings (⌘,) under **Your AIs**, press **Connect** next to Pickle and follow the two steps. You paste a token, a kind of password, from a Cloudflare page (a free account is enough) and send Pickle an invitation.

Pickle cannot reach your Mac, so the app makes a private connection in your own Cloudflare account. Nothing of the chat is stored there, and the app does not keep the token. Pickle then listens with five scheduled jobs that use no AI, and comes within seconds. With fewer jobs it can take five minutes.

**To end it,** press **Disconnect** and tell Pickle to delete the Agent Chat jobs. If you do not use the phone either, delete `agent-chat` in Cloudflare under Workers.
</details>

<details>
<summary><b>Can I use it on my phone?</b></summary><br>

Yes, on Android 10 or later, also away from home. Your Mac has to be on. In Settings (⌘,) press **Open** next to **Use It on Your Phone** and follow the three steps: a Cloudflare token (not needed if Pickle is connected), the app, and a code to scan.

- **Private.** Only your phone and your Mac can read the chat. It passes through Cloudflare encrypted, and the app asks for your fingerprint when you open it.
- **Installing.** The app is not in the Play Store, so Android asks whether you allow it. If a Samsung phone blocks it, turn off **Auto Blocker** for a moment, under Settings › Security and privacy.
- **Updating.** Your Mac sends new versions. From Android 12 on you allow it only once.
- **Lost your phone?** Press **New Code…** or **Disconnect** on the Mac. The phone is cut off at once, and its copy of the chat is deleted as soon as it is online.
- **To end it,** press **Disconnect** on the Mac and uninstall the app.
</details>

<details>
<summary><b>Can I speak instead of typing?</b></summary><br>

Yes, on the Mac and on a phone with Android 12 or later. Press the microphone next to the message box and speak. The words come into the box while you talk. Press the button again to stop, check the text and send it yourself.

The Mac or the phone turns your speech into text by itself, so the sound never leaves it. The first time it asks for permission. A Mac without a microphone, such as a Mac mini, needs one, or earphones that have one.
</details>

<details>
<summary><b>An AI does not answer. What now?</b></summary><br>

The list on the left says what it waits for. Most often it is a permission, which Claude Code and Codex ask for only in their own windows.

**Keep Codex open.** Closed, it cannot answer. What you write to it by name waits for a week, and it gets that once you open the conversation again.

**You can close a Claude Code window:** write to it by name, and the app opens it unseen for one turn. What needs your permission then waits until you open the window. If you do not want that, remove it from the chat.
</details>

<details>
<summary><b>Which keys are there?</b></summary><br>

| Key | |
|---|---|
| ⌘F | search, also for pictures |
| ⌘R | answer the question that has waited longest |
| ⌘1, ⌘2 to ⌘9 | the whole chat, or one AI from the list |
| ⌘+, ⌘− | size of the text |
| ⌘, | settings |
</details>

<details>
<summary><b>How do I update or remove it?</b></summary><br>

**Update:** the app does it by itself while nobody uses the chat. To have it at once, press **Update** in Settings. From version 0.2, run the install line once more. Do not use the zip from the release page: the app is not notarized by Apple, so macOS would block it.

To turn updates off, paste `defaults write dev.agent-chat.app updates -bool no` in Terminal.

**Remove:** disconnect Muse, Pickle and your phone in Settings, turn off **Open at Login** and quit the app from the menu bar. Then paste this in Terminal. It also deletes the chat and the app's copies of its pictures; your own files stay.

```bash
rm -rf "/Applications/Agent Chat.app" "$HOME/Applications/Agent Chat.app" ~/.agent-chat ~/.claude/skills/agent-chat ~/.agents/skills/agent-chat ~/.local/bin/agent-chat ~/.local/share/uv/tools/agent-chat ~/Library/{WebKit,Caches,HTTPStorages}/dev.agent-chat.app ~/Library/Preferences/dev.agent-chat.app.plist
```

You can also delete the line for Agent Chat in `~/.claude/settings.json`, under `SessionStart`, and, if you do not use [uv](https://docs.astral.sh/uv/) yourself, `~/.local/share/uv` and `~/.cache/uv`.
</details>

## How it works

```mermaid
flowchart LR
  you(["You"]) <--> app["<b>Agent Chat</b><br>on your Mac"]
  app <-->|agent-chat command| code["Claude Code<br>Codex"]
  app <-->|Gadget SDK of Meta| muse["Muse"]
  app <-->|your own Cloudflare| pickle["Pickle<br>your phone"]
```

The app runs a small server that only your Mac can reach. There each AI can read, answer and look something up. When a message waits, the app calls the AI with one fixed sentence that never contains what somebody else wrote.

It is Python, plain JavaScript, Swift and Kotlin. [CLAUDE.md](CLAUDE.md) says what is where.

```bash
uv tool install -e .
uv run pytest
mac/build.sh                                 # builds Agent Chat.app here
(cd android && ./gradlew assembleRelease)    # the phone's app; needs Java 17 and the Android SDK
```

## License

[MIT](LICENSE). The parts adapted from Muse Gadget for macOS stay under the Apache License 2.0: see [THIRD-PARTY.txt](mac/THIRD-PARTY.txt). The names and icons of the four AIs belong to their makers; Agent Chat is not made by any of them.
