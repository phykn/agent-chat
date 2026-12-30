"""How the app calls a Claude Code session that is open, and what it hears of it: through hooks. Claude Code
runs `agent-chat hook` at these moments and tells on stdin what happened:

- when it opens a session (SessionStart, in the user's settings: see add_start_hook). The hooks of the skill are gone then, also
  when Claude's app has only restarted it in the background. If the session is in the chat, this one holds the line;

and, through those that the agent-chat skill brings along:

- before an `agent-chat` command (PreToolUse): the command is allowed, so that nobody is asked;
- after one, and when a turn is over (PostToolUse, Stop, StopFailure): one of these stays in the background and holds the line
  to the app. When the app calls, it ends with code 2, and Claude Code begins a turn with the sentence it has written;
- when the window asks the user for a yes (PermissionRequest), or they stop the turn (Interrupt): the app hears of it;
- when the user begins a new conversation there (SessionEnd): these hooks run no more, and it knows nothing of the chat.

Every hook loads this, so it stays small."""
import json
import os
import re
import sys
from pathlib import Path

from .process import CALLED, SENTENCE

# How the app calls a conversation that has not loaded the skill yet, such as the one after /clear.
SENTENCE_FOR_NEW = "New message in Agent Chat. Load the agent-chat skill, then run: agent-chat inbox"
# One `agent-chat` command and nothing else: no second command, and nothing that the shell would replace by something else.
WORD = r"[\w@./:,-]+|--to=[\d,]+|'[^']*'(?:\\'(?:'[^']*')?)*|\"(?:[^\"$`\\]|\\[\"$`\\])*\""
PLAIN = re.compile(rf"(?:cd (?:{WORD}) && )?(?:(?:~|{re.escape(str(Path.home()))})/\.local/bin/)?"
                   rf"agent-chat (?:join|inbox|send|wait|history|leave)(?: +(?:{WORD}))*"
                   r"(?: 2>&1)?(?: \| (?:head|tail)(?: -n)? -?\d+)?")
# The same with its text in a here-document, where the shell replaces nothing if its mark is in quotes.
HERE = re.compile(r"(?P<command>.+?) <<(?P<quote>['\"])(?P<mark>\w+)(?P=quote)\n(?P<text>.*)", re.S)
# Without the command, as after the app was removed, the hook does nothing.
START = "test -x ~/.local/bin/agent-chat || exit 0; exec ~/.local/bin/agent-chat hook"


def is_plain(command):
    """Whether a shell command only runs `agent-chat`."""
    command = command.strip()
    if found := HERE.fullmatch(command):
        # What follows the first line with the mark would be another command.
        command, lines = found["command"], found["text"].split("\n")
        if found["mark"] not in lines[-1:] or found["mark"] in lines[:-1]:
            return False
    return "\n" not in re.sub(r"'[^']*'|\"[^\"]*\"", "", command) and PLAIN.fullmatch(command) is not None


def run_hook(home):
    """Returns the code to end with."""
    from .session import HubDownError, Session
    event = json.load(sys.stdin)
    what, session = event["hook_event_name"], Session(home, "claude", event["session_id"])
    if what == "PreToolUse":
        session.note_hooks()
        if is_plain(event["tool_input"]["command"]):
            print(json.dumps({"hookSpecificOutput": {"hookEventName": what, "permissionDecision": "allow"}}))
        return 0
    if os.environ.get(CALLED):
        # The app has opened it for this turn alone, and sees by itself how that ends.
        return 0
    if what == "SessionEnd":
        session.hooks_path.unlink(missing_ok=True)
    if what == "SessionStart" and event.get("source") != "compact":
        # A new process, in which the skill is not loaded yet.
        session.hooks_path.unlink(missing_ok=True)
    if not session.key_path.exists():
        return 0
    try:
        if what == "PermissionRequest":
            session.call("asks")
        elif what == "Interrupt":
            session.call("over", stopped=True)
        elif what in ("Stop", "StopFailure"):
            # What it says in its own window is told only if the app's call began this turn.
            called = bool(event.get("stop_hook_active"))
            session.call("over", called=called, said=(event.get("last_assistant_message") or "") if called else "",
                         busy=bool(event.get("background_tasks")), error=event.get("error"))
    except (HubDownError, ValueError):
        pass
    if what in ("SessionStart", "PostToolUse", "Stop", "StopFailure") and session.listen_beside(is_start=what == "SessionStart"):
        print(SENTENCE if session.hooks_path.exists() else SENTENCE_FOR_NEW, file=sys.stderr)
        return 2
    return 0


def add_start_hook(path):
    """Adds the hook for SessionStart to Claude Code's settings of this user, and touches nothing else there. Returns whether
    it is there now."""
    path = path.resolve()
    try:
        before = path.read_bytes() if path.exists() else None
        settings = json.loads(before) if before is not None else {}
        groups = settings.setdefault("hooks", {}).setdefault("SessionStart", [])
        if START in json.dumps(groups):
            return True
        groups.append({"hooks": [{"type": "command", "command": START, "asyncRewake": True, "timeout": 2000000}]})
        # In one step, so that Claude Code never reads half of it.
        new = path.with_name(path.name + ".agent-chat")
        try:
            # There may be secrets in it.
            new.touch(0o600)
            new.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n")
            if path.exists():
                new.chmod(path.stat().st_mode & 0o777)
            if (path.read_bytes() if path.exists() else None) != before:
                # Somebody else has just written there. The next start tries again.
                return False
            new.replace(path)
        finally:
            new.unlink(missing_ok=True)
    except (OSError, ValueError, AttributeError, TypeError):
        # Something there is not as expected: that is the user's to change.
        return False
    return True
