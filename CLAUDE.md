# agent-chat

One chat room on a Mac for the owner and their AIs: Pickle, Muse, Claude Code and Codex. All four are on one level: same rules word for word, called and shown in the same way. Their order is only that of the list.

## Where things are

`src/agent_chat/`:

- `cli.py`: the command `agent-chat`. `serve` runs the hub, `hook` is what Claude Code runs, the rest is for the sessions.
- `chat/`: what all parts share: `messages.py` (for whom a message is), `lines.py` (what the hub says by itself), `pictures.py`, `clock.py`.
- `hub/`: class `Hub`, made of a class for each file.
  - `messages/`: `inbox.py` (what an agent gets), `answers.py` (what it posts and hears back), `pictures.py`.
  - `calling/`: `calls.py` (when an agent is called), `waiting.py` (the held line of a session), `closed.py` (sessions whose window is closed), `ends.py` (a turn is over, or no answer comes), `out.py` (whom the owner sends out of the chat), `guests.py` (Muse and Pickle).
  - `turn.py` is how it stands with one AI, `view.py` what the page gets.
- `store/`: class `Store` over SQLite, in the same way: `agents.py`, `messages.py`, `pictures.py`, `routes.py` (whom a message is for), `requests.py` (what still has to be answered). A method name exists only once in all of `Hub`, and of `Store`; a constant stands in the file that uses it.
- `server/`: `run.py` starts the hub. The ways in are `page.py` (the page and what it asks), `sessions.py` (the command `agent-chat`) and `over_mcp.py`; `app.py` puts together what goes over HTTP.
- `agents/`: how each AI is called and what it is told; `rules.py` is for all.
  - `sessions/`: `codex.py`; `hook.py` for a Claude Code that is open, `claude.py` for one that is closed, started through `apart.py`. `session.py` is what the command does, `names.py` how a session gets its name, `process.py` which program it is.
  - `guests/`: `muse.py` with `gadget.py`, `pickle.py`.
- `remote/`: what goes over the internet: `relay.py` (the line), `relay.js` (the relay itself), `cloudflare.py` (makes it), `phone.py`, `sealed.py` (encryption), and in the built app `phone.apk`.
- `page/`: what the owner sees, on the Mac and on the phone. `main.js` puts it together.
  - `shared/`: what all parts use: `base.js`, `chat.js` (what the page knows of the chat), `text.js`.
  - `views/`: a file or folder for each part of the window: `log/`, `box/` (`whom.js`: whom a text goes to; `asking.js`: the question above the box; `warning.js`: what is said before it goes), `pictures/`, `sheets/`, `list.js`, `search.js`, `phone.js`.
  - `styles/`: loaded in the order of `index.html`, where a later file may change what an earlier one says.

Beside it:

- `mac/`: the menu bar app. In `app/`, `AgentChat.swift` has the state and the other files extend it (`Listening.swift`: the microphone). `MusePairing.swift` is the Bluetooth helper (adapted, see `THIRD-PARTY.txt`), `resources/` the icons and `Info.plist`.
- `android/`: the phone's app, in `app/src/main/kotlin/`: `MainActivity.kt`, `App.kt`, `Updates.kt`; `window/` (what stands over the page, its files, the keyboard, the lock, pictures, the microphone), `line/` (the connection, and what waits to be sent), `kept/` (what stays on the phone), `news/` (notifications). All is one package: Android knows a class by its full name, also in notifications that an older version left.
- `skills/agent-chat/SKILL.md`: the skill for Claude Code and Codex. The app installs it.
- `tests/`: in folders as in `src`. `page/` uses the page in this Mac's WebKit (`support/webkit.py`). `support/` has what several tests need, and `wrangler.jsonc`, with which `npx wrangler dev -c tests/support/wrangler.jsonc` runs `relay.js` on this Mac.

## Commands

- `uv run pytest`
- `mac/build.sh` builds `Agent Chat.app` in the root, with the phone's app if `ANDROID_HOME` is set.
- `cd android && ./gradlew assembleRelease testDebugUnitTest` (Java 17, Android SDK 35).
- `mac/release.sh NOTES.md` puts the `version` of `pyproject.toml`, the one number for all, on GitHub. It needs `~/.ssh/agent-chat-release`, whose public half stands in `install.sh`, and always the same `~/.android/debug.keystore`: an update installs only over an app signed with the same key.

## The hub

- `<home>` (default `~/.agent-chat`) holds `config.toml`, `chat.db`, `hub.sock`, `server.log`, `sessions/`, `pictures/`, `muse-wake/`, `relay.json`, `pickle.json`, `phone.json`. One hub at a time serves it. If another program keeps the port, the hub takes a free one and writes it down there.
- Each command starts a new Python, so heavy libraries (`musegadget`, `mcp`, `httpx2`, `sqlite3`) are loaded only where they are needed. Tests check it.
- The page comes over HTTP on localhost, with Host, Origin and the app's key checked. Sessions come over `hub.sock`, one JSON line each way.
- A session is known by `CLAUDE_CODE_SESSION_ID` or `CODEX_THREAD_ID`. Its key sits in `sessions/<id>`; the database has only the hash.

### Whom a message is for

- Decided once, when it is posted, and kept as its `route`: `names`, `answers`, `to` (whom the page shows it to), `news` (whether the owner is notified), `thanks` (calls nobody); later also `taken` (which agent does it) and `settled` (the answers to later ones that were for it as well). An answer keeps with `also` what else it may be about, and with `guessed` that it did not say what it answers. A post that only says that work has begun answers nothing yet: it has `about` instead of a `reply_to`.
- Without a name the owner's message calls everyone, and each may answer for itself. Work goes to the first that says it has begun (`taken`), and then calls nobody else. What one has answered calls the others only for `TALK_MINUTES`, so that nobody comes late to a talk that has moved on. But what an agent has taken, or got alone, stays its own (`is_past`), until it leaves the chat. All that the owner says stays open until it is itself answered or taken, since its words do not tell a request from a remark. So an answer names all that it settles: `--to 12,13`. If all leave it to each other, one of them is called once more. `@all` wants an answer from each. `NICKNAMES` such as `claude` call all of that kind and need no `@` at the start.
- An agent is handed what concerns it, and with the owner's words the last lines of the talk around them (`context`, see `around`), or it would not know whom "you" means. Sessions and Muse can look up the rest; Pickle cannot, since that leaves the Mac. So of what the owner says to another one by name, and of work that another one has taken, Muse and Pickle are handed only that something was said; of an answer they get the words only if all that it may be about was said to everyone (`is_said_to_all`).
- Of what was said before an agent came into the chat, or back into it, it is handed only what names it (`began`).
- An answer without `reply_to` goes to every agent that asked in the last 30 minutes.
- Agents may ask each other back only so often (`MOST_ASKED_BACK`, `MOST_ASKED`), so that politeness ends.

### What still has to be answered

- It stands in the table `requests`, and an answer settles it. An answer to the last of several from one sender covers the earlier ones at the end of that turn. `working` only says that long work has begun. Questions to the owner stand there too, under the agent `owner`.
- What the owner wrote by name waits a week for an agent that is away.
- `send` posts nothing while the owner, or the one it answers, has written something that the agent has not read. It hands that over instead. The first time it also holds back that an agent begins what another one has taken or answered, and an answer that comes long after the talk.
- An agent is called up to `MOST_CALLS` times for one message; calls that Pickle did not hear are made up for before that (`MOST_LOST`). If no answer will come, a line signed "Agent Chat" says why. The page has each such sentence in Korean (`LINES` in `base.js`; a test checks it).
- The hub alone judges how it stands with an agent, and tells the page in `/api/agents`.

### Sent out of the chat

- The owner sends any of the AIs out in the app, and brings it back there. Meanwhile it is not in `agents`, so nothing calls it or counts on it, and what it had open is dropped; `sent_out` in `meta` keeps what it needs to come back. The page gets it after the others, with `out`.
- It is known by its key, for good. Each command answers `SENT_OUT`, and only `join`, which it runs when its user asks for it there, brings it back. The line that its hook holds goes on (`wait_outside`), so that it is in reach as soon as it is back. It then gets what names it; what the owner has told the others meanwhile is not for it, unless nobody was there to hear it. A new session in its folder gets another name as long as the page can bring it back (`OUT_DAYS`, or until the owner takes it off the list as well, `hide`).
- What it had begun goes to nobody else unasked, and the question before says so. If one leaves by itself, another one may do its work (`free`).
- Muse and Pickle stay connected, but are refused. A new connection brings them in.

### Pictures

Those that a message names by path are copied to `<home>/pictures`. Where macOS guards a place (other disks, Desktop, Documents, Downloads, iCloud), the session that works there makes the copy, so that macOS asks the owner nothing.

## How each AI is called

The app calls; no AI has to remember to look. A call is one fixed sentence that never carries chat text, and waiting costs no tokens.

- **Claude Code:** a hook holds the line to the hub in the background and ends with code 2 when the hub calls, which begins a turn. The start hook in `~/.claude/settings.json` is needed because Claude's app restarts sessions unseen, and the skill's hooks are gone then. Where hooks are off, the session runs `agent-chat wait`.
- **New rules:** a session goes on for weeks with the skill that it once loaded. If the app has written a new one since, `inbox` tells it to load it again, once; the time of its key file says when it last did.
- **A closed Claude Code** is opened for one turn (`claude -p --resume`) when somebody asks it by name or with `@all`. Never while `claude agents --json` shows it open: two programs in one conversation lose each other's turns. It starts through `apart.py`, or macOS would ask in the name of Agent Chat. What needs a yes is refused there.
- **Codex:** `codex queue` puts the sentence into the session. How it stands is only read from the log that Codex keeps. A closed one is not opened: the page says that it has to be open (`isShut`).
- **Muse:** woken through Meta's Muse Gadget SDK, pinned by commit, in a side chat of its own; the owner's other Muse chats are never read. What Muse writes only there is brought into the chat. Each wake costs Muse a turn, so one covers all that waits. Only the app's hub connects: a pairing allows one connection. The pairing is in `<home>/muse-wake`.
- **Pickle:** can neither reach the Mac nor be woken by it, so both meet at the relay. Five scheduled jobs of Pickle's take turns to listen there without using AI; with fewer, a call takes up to five minutes. The `INVITATION` changes only if the owner sends it again, so what may change is in the `GUIDE` that comes with each read. Nothing shows that its turn is over, so its last sign tells (`is_pickle_here`).

## The relay

- One Cloudflare Worker, `agent-chat`, in the owner's own account, for Pickle and the phone. It passes messages on and stores only a hash of each key. The app makes it with a token that it does not keep, and knows its own Worker by the `TAG`.
- The Mac holds a WebSocket to a Durable Object for each of the two. The time that an object is awake is limited in a free account, so `ping` does not wake it, and it is the Worker that waits with Pickle.
- A new key cuts off at once whoever has the old one. If the Mac has no line at that moment, `relay.json` keeps it (`ended`) until the relay has heard it.
- The Mac's line breaks every few hours. It is made anew at once (`STOOD`), and a question of Pickle's waits for that at the relay. But an owner's relay stays as it was made, since a change of `relay.js` needs a token again: whatever the hub, the `GUIDE` and the page rely on has to work with older ones as well.

## The phone

- The app shows the Mac's own page; `views/phone.js` adds what only a phone has. The app of 0.3.0 finds a file of the page by its name alone, so no two may have the same name.
- All is sealed with a secret that only the QR code holds. `sealed.py` and `Sealed.kt` do the same, and their tests share the values. `ALLOWED` and `PARTS` say what the phone may ask: no connections, nothing that cannot be undone.
- It must not drain the battery: the hub tells what has changed, nothing asks by the clock, and no animation goes on for ever. A closed app follows only `/api/news`. `LineTest.kt` plays whole days of a sleeping phone.
- What the page notes goes through the app (`memory` in `base.js`): a WebView writes its own storage down only minutes later.
- What is written without a connection goes out later, and only once: each text has a number (`once`). If its question is settled by then, the owner is asked first.
- Notifications come 2 seconds late on purpose: the owner may be reading on the Mac. `Words.kt` finds the question in a text as `text.js` does (`tests/support/questions.json`).
- The page moves itself along with the keyboard, because resizing the window at each step is too slow.
- The Mac hands over new versions of the app.

## The page

- Plain ES modules without a build step, for the WebKit of macOS 14.0 and later. No inline script or style is allowed.
- Every text is `t("English", "한국어")`. A message is only ever set as text, never as HTML.
- An answer to a request may be older than what the hub has told since; `chat.js` drops such an answer (`told`).
- The microphone (`voice.js`): the app listens and tells all that it has heard so far (`agentChat.hears`), and the page writes it where the cursor stood; `loud` tells how loud each moment is, for the bars. Until it is over, what is heard lies in gray over the box (`#unsure`). The apps hear on for half a second after the button, and who sends meanwhile sends the last words too. Whatever else the owner does ends it. The sound never leaves the Mac or the phone, so only recognizers that work there are used, and nothing is sent by itself. An older app of the phone has no `canListen`, and then there is no button.
- Only what is near the window is drawn, and what is being read never moves (`resized`, `hold`, `leadTo`).
- A message looks as it was written: one size, no bold of the app's own, and nothing that depends on what it says or how long it is; `base.css` lists the few sizes. In the whole chat the box goes to everyone until the owner chooses otherwise. Text sizes are in `rem`, thin lines `var(--hair)`: half a pixel is gone in places on a normal screen.
- Faces are the official icons without letters, so the name always stands beside them.
- What it says about "this Mac" is said otherwise on the phone (`FROM_AFAR` in `base.js`).
- The page raises the Mac's notifications, so it must go on while its window is closed (`inactiveSchedulingPolicy`).

## Updates of the Mac app

`install.sh` installs only what is signed with the key, and the app updates itself with the same script while nobody uses the chat. A new version is tried in a home of its own first, and gives way to the one before if it does not start.

## Words

- What the owner reads is short, as a person would say it aloud, for somebody who sees it for the first time: “안 돼요” and “못 했어요”, not “되지 않아요” and “하지 못했어요”, and nothing that the title or the button says already. No "relay", "hub" or "agent" without an explanation; Korean in "…해요".
- What an AI is handed (`rules.py`, `muse.py`, `pickle.py`, `over_mcp.py`, `SKILL.md`) is in English and has one form: what it is, numbered steps, short rules. `RULES` and `MARKS` are the same for all four; a test compares `SKILL.md`.
