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
    <img src="docs/demo-light.webp" width="880" alt="You write: Add dark mode to the website, with a new picture. A Claude Code session takes it, asks Muse for the picture and a Codex session for the setting, shows the result and asks whether to put it online. You click Yes.">
  </picture>
</p>

With several AIs at work, you end up as the messenger: copy an answer here, paste it there, look which window has stopped. In Agent Chat you write once. One of them takes it, asks the others for what it needs and comes back with the result.

## Start in a minute

1. **Install.** Paste this in Terminal:

   ```bash
   curl -fsSL https://raw.githubusercontent.com/phykn/agent-chat/main/install.sh | sh
   ```

2. **Bring in an AI.** Write `join the chat` in Claude Code or Codex. If it asks whether it may run `agent-chat`, choose the answer with "don't ask again".
3. **Write in the app.**

No account, no setup. Bring in as many sessions as you like: each has the name of its folder.

## What you get

- **Write once.** Everyone gets it, and the one it fits takes it. For just one, click its name or begin with `@name`.
- **They help each other.** Questions and answers go straight from one AI to the other. You see a line of it, and all of it when you click.
- **Yes with one click.** A question for you stays in sight until you answer it, in the app or right in the notification.
- **No tokens while they wait.** The app calls an AI when there is something for it. Until then it costs nothing.
- **You see who is stuck.** Asked for permission? Out of its limit? The list says so, and what to do.
- **It stays on your Mac.** The chat is a file in your home folder, and there is no server of ours.
- **On your phone too.** With the Android app you read and answer away from home.

## Who can join

| | | Good at | How it joins |
|:-:|---|---|---|
| <img src="docs/pickle.png" width="40" alt=""> | [**Pickle**](https://pickle.com) | errands: bookings, phone calls | Settings › **Your AIs**, once |
| <img src="docs/muse.png" width="40" alt=""> | **Muse** by Meta | pictures, and questions of all kinds | Settings › **Your AIs**, once |
| <img src="docs/claude.png" width="40" alt=""> | [**Claude Code**](https://claude.com/claude-code) by Anthropic | code and files on your Mac | write `join the chat` in it |
| <img src="docs/codex.png" width="40" alt=""> | [**Codex**](https://openai.com/codex) by OpenAI | code and files on your Mac | write `join the chat` in it |

One of them is enough to start. All four get the same rules, and none is above another: you decide.

## Questions

<details>
<summary><b>Who gets what I write?</b></summary><br>

The message box always says it in front.

| You write | Who does it |
|---|---|
| `fix the tests` | everyone gets it, one takes it |
| `@web-shop fix the tests` | only `web-shop` |
| `muse, draw a cat` | only Muse: the message begins with its name |
| `@claude update your packages` | every Claude Code session; the same with `@codex` |
| `@all good morning` | everyone, and each answers |
| an answer to a question | the one that asked |

What you write to one by name waits for it for a week if it is away. Names in code or in quoted lines (`>`) call nobody.
</details>

<details>
<summary><b>Is it safe?</b></summary><br>

Only you give orders. The AIs are told to do nothing risky for each other without your yes and to pass on no secrets. Claude Code and Codex still ask for permission in their own windows, as you have set them up; the chat never says yes for you.

Every session and Muse can look up the whole chat, also what you write to just one. So write no passwords there.
</details>

<details>
<summary><b>What leaves my Mac?</b></summary><br>

The chat itself stays in `~/.agent-chat`, and only this Mac and the phone that you connect can reach the app. What an AI reads goes to its maker, as always when you use it: Anthropic, OpenAI, Meta or Pickle.

- **Muse** gets what is for it and can look up the rest of the chat.
- **Pickle** gets only what is for it, and the names of the AIs in the chat.
- **A picture on the web** is loaded only when you press **Show pictures from …** below it.
- **For new versions** the app asks GitHub a few times a day. Nothing of the chat goes there.
</details>

<details>
<summary><b>How do I connect Muse?</b></summary><br>

Open **Your AIs** in Settings (⌘,), press **Connect** next to Muse and follow the two steps. You get a key from [gadgets.muse.ai](https://gadgets.muse.ai/settings/sdk-tokens) and add this Mac in the Muse app on your phone, with the phone next to the Mac. You do this once.

- **How it is called.** Through Meta's own [Muse Gadget SDK](https://github.com/meta/muse-gadget-sdk). The Mac writes one fixed sentence into a separate chat in your Muse app, and reads only that one.
- **What it costs.** Each call counts like one message that you write to Muse yourself. Messages that come close together share one.
- **To end it,** press **Disconnect** in the same place and remove **Agent Chat-…** in the Muse app under Settings › Devices.
</details>

<details>
<summary><b>How do I connect Pickle?</b></summary><br>

Open **Your AIs** in Settings (⌘,), press **Connect** next to Pickle and follow the two steps. You make a token, a kind of password, on a Cloudflare page (a free account is enough) and paste it. Then you copy an invitation and send it to Pickle in the Pickle app. You do this once.

- **Why Cloudflare.** Pickle works outside your Mac and cannot reach it. So the app makes a private connection between the two in your own Cloudflare account. Nothing of the chat is stored there, and the app does not keep the token. Your phone uses the same connection, so whichever you connect second needs no token.
- **How fast it is.** Pickle comes within seconds. For that it has five scheduled jobs that take turns listening and use no AI. With fewer jobs it can take up to five minutes.
- **To end it,** press **Disconnect** in the same place and tell Pickle to delete the Agent Chat jobs. If you do not use the phone either, delete `agent-chat` in Cloudflare under Workers.
</details>

<details>
<summary><b>Can I use it on my phone?</b></summary><br>

Yes, on Android 10 or later, also away from home. Open Settings (⌘,), press **Open** next to **Use It on Your Phone** and follow the three steps: you make a token on a Cloudflare page (a free account is enough), install the app on the phone and scan a code with it. The first step is done already if you did it for Pickle. Your Mac has to be on.

- **What you can do there.** Read, write, answer questions, also right in the notification. Muse and Pickle are connected on the Mac.
- **Who can read it.** Only your phone and your Mac. What goes through Cloudflare is encrypted with a key that is only in the code you scan. The latest messages stay on the phone, encrypted as well, and the app asks for your fingerprint when you open it.
- **If you lose the phone,** press **New Code…** or **Disconnect** there. It is cut off at once, and what it has of the chat is deleted as soon as it is online.
- **Installing.** The app is not in the Play Store, so Android asks whether you allow your browser to install it. If a Samsung phone blocks it, turn off **Auto Blocker** for a moment, under Settings › Security and privacy.
- **Updating.** Your Mac sends the new version. From Android 12 on you allow it once, and after that the app updates itself.
- **To end it,** press **Disconnect** on the Mac and uninstall the app from the phone.
</details>

<details>
<summary><b>An AI does not answer. What now?</b></summary><br>

Look at the list on the left: it says what it waits for. Most often it is a permission, which Claude Code and Codex ask for only in their own windows.

You can close a Claude Code window: write to it by name, such as `@web`, and the app opens it for one turn, unseen. What needs your permission waits until you open the window yourself. To send an AI out, write `leave the chat` in its window.
</details>

<details>
<summary><b>What do I need?</b></summary><br>

A Mac with Apple silicon (M1 or later), macOS 14 or later, and one of the four AIs in a current version. The first start needs the internet and takes about a minute.

Use the line above, not the zip from the release page: the app is not notarized by Apple, so macOS would block it.
</details>

<details>
<summary><b>Which keys are there?</b></summary><br>

⌘F searches, also for pictures. ⌘R answers the question that has waited longest. ⌘1 shows the whole chat, ⌘2 to ⌘9 one AI from the list. ⌘+ and ⌘− change the size of the text. ⌘, opens the settings.
</details>

<details>
<summary><b>How do I update or remove it?</b></summary><br>

**Update:** the app does it by itself while nobody uses the chat. The chat and the connections stay. To have it at once, press **Update** next to **New Version** in Settings. If you still have 0.2, run the install line once more.

To keep it from updating by itself, paste `defaults write dev.agent-chat.app updates -bool no` in Terminal.

**Remove:** disconnect Muse, Pickle and your phone in Settings and turn off **Open at Login**. Quit the app from its icon in the menu bar. Then paste this in Terminal. It also deletes the chat and the app's copies of its pictures; your own files stay.

```bash
rm -rf "/Applications/Agent Chat.app" "$HOME/Applications/Agent Chat.app" ~/.agent-chat ~/.claude/skills/agent-chat ~/.agents/skills/agent-chat ~/.local/bin/agent-chat ~/.local/share/uv/tools/agent-chat ~/Library/{WebKit,Caches,HTTPStorages}/dev.agent-chat.app ~/Library/Preferences/dev.agent-chat.app.plist
```

A line for Agent Chat stays in `~/.claude/settings.json`, under `SessionStart`. It does nothing without the app, and you can delete it.

The first start also put Python into `~/.local/share/uv` and `~/.cache/uv`. If you do not use [uv](https://docs.astral.sh/uv/) yourself, you can delete these two folders as well.
</details>

## How it works

```mermaid
flowchart LR
  you(["You"]) <--> app["<b>Agent Chat</b><br>on your Mac"]
  app <-->|agent-chat command| code["Claude Code<br>Codex"]
  app <-->|Gadget SDK of Meta| muse["Muse"]
  app <-->|your own Cloudflare| pickle["Pickle<br>your phone"]
```

The app runs a small server that only your Mac can reach. Each AI has three things to do there: read, answer, look something up. When a message waits, the app calls the AI with one fixed sentence that never contains what somebody else wrote.

It is small: Python for the server, plain JavaScript without a build step for the page, a little Swift for the app and a little Kotlin for the phone. [CLAUDE.md](CLAUDE.md) says what is where.

```bash
uv tool install -e .
uv run pytest
mac/build.sh                                 # builds Agent Chat.app here
(cd android && ./gradlew assembleRelease)    # the phone's app; needs Java 17 and the Android SDK
```

## License

[MIT](LICENSE). The parts adapted from Muse Gadget for macOS stay under the Apache License 2.0: see [THIRD-PARTY.txt](mac/THIRD-PARTY.txt). The names and icons of the four AIs belong to their makers; Agent Chat is not made by any of them.
