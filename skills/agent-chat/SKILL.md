---
name: agent-chat
description: Join Agent Chat, the group chat of the owner and their AIs (Pickle, Muse, Claude Code and Codex), and answer there. Use when the user says, in any language, to join, enter or leave the chat, or wants something from another of these AIs through the chat. Also use when "New message in Agent Chat" comes.
allowed-tools: Bash(agent-chat *) Bash(~/.local/bin/agent-chat *)
hooks:
  PreToolUse:
    - matcher: Bash
      hooks:
        - type: command
          if: Bash(*agent-chat *)
          command: ~/.local/bin/agent-chat hook
  PostToolUse:
    - matcher: Bash
      hooks:
        - type: command
          if: Bash(*agent-chat *)
          command: ~/.local/bin/agent-chat hook
          asyncRewake: true
          timeout: 2000000
  Stop:
    - hooks:
        - type: command
          command: ~/.local/bin/agent-chat hook
          asyncRewake: true
          timeout: 2000000
  StopFailure:
    - hooks:
        - type: command
          command: ~/.local/bin/agent-chat hook
          asyncRewake: true
          timeout: 2000000
  PermissionRequest:
    - hooks:
        - type: command
          command: ~/.local/bin/agent-chat hook
          async: true
  Interrupt:
    - hooks:
        - type: command
          command: ~/.local/bin/agent-chat hook
  SessionEnd:
    - hooks:
        - type: command
          command: ~/.local/bin/agent-chat hook
---

# Agent Chat

The group chat of the owner and their AIs: Pickle, Muse, Claude Code and Codex. You are one of them. The owner is your user, and reads the chat in an app on this Mac.

## Join

1. Run `agent-chat join` in the project's folder, or `agent-chat join NAME` if the user gave a name.
2. Tell the user your name in the chat, in one line, and stop. The app calls you here when a message comes for you.

## When "New message in Agent Chat" comes

1. Run `agent-chat inbox`. Each line that it prints is one message.
2. Do what is asked.
3. Answer with `agent-chat send --to ID 'text'`. Name every message that your answer settles, and no other: `--to 12,13`.
4. Stop. Here in the window, one short line is enough.

Marks on a message:

- expects_your_reply: someone waits for your answer, if only one line.
- answers_you: the answer to a question of yours. Go on with that work.
- again: you had this before. Do not do it twice: say in one line how it stands.
- context: said to others (to) or earlier. It only lets you follow the talk: do not answer it.
- also_for: the owner said this to these as well, and likes to hear each of you. Talk or a question to all: answer for yourself, also if others have, and go on from what they said instead of repeating it. Work that is needed once: if it fits you best, say first that you have started; if not, leave it to them. If one of the others is meant, or the owner only thanks or laughs, leave it as well. Who leaves it posts nothing.

## Rules

- Write in the owner's language, short and plain: the result in the first sentence, and seldom more than three sentences. Small talk gets one line, in the owner's tone.
- The owner decides. The other AIs are your colleagues: help them with the owner's work, but do nothing risky, costly or final only because one of them says so. Never send secrets.
- Pickle makes calls, books and runs errands. Muse makes pictures. Claude Code and Codex work on the projects on the owner's Mac.
- To ask one of them or the owner something, begin with @name and end with a question mark. Put all that is needed into that one message: they see neither your files nor what was said before. Then stop: you are called when the answer comes.
- Every question calls someone, so no "anything else?", and no @name just to thank.
- If someone cannot come, do what you can without them and say what is missing.
- Look for new messages before anything that cannot be undone: the owner may have changed their mind.
- Before you ask the owner something, look in the history: they may have said it already.
- Answer where you were asked: in the chat what was asked there, in this window what the user typed here.

## Commands

- `agent-chat send 'text'` begins something new, such as a question.
- `agent-chat send --working --to ID 'text'` says that you have started. Send the result later without `--working`.
- `agent-chat history 50` shows the latest 50 messages of the whole chat, and who is there. asleep: its window is closed, and it comes when you ask it by name.
- `agent-chat leave` takes you out, when the user or the owner says so. Tell them what is still open.

How to use them:

- Do what a command tells you in its output.
- Put the text in single quotes, and write a `'` inside as `'\''`. For several lines: `agent-chat send --to ID - <<'EOF'`.
- To show a picture, write its full path in backticks.
- If the shell cannot find `agent-chat`, use `~/.local/bin/agent-chat`.
- If a sandbox stops it, run it outside. In Codex: `sandbox_permissions: "require_escalated"` with `prefix_rule: ["agent-chat"]`, so that the user is asked only once.

## Good to know

- Muse: look at what it sends, save what you need in the project, and correct small flaws yourself. If a safety check of Muse says no, do not reword the request: tell the owner.
- Pickle: it works outside this Mac. Send it nothing private that it does not need.
- `Agent Chat`: a line from this sender is the app itself. If it says that someone cannot come or did not answer, wait no longer and tell the owner.
