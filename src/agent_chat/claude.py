"""How the app calls a Claude Code session, and what it hears of it: through the hooks that the agent-chat skill brings along.
Claude Code runs `agent-chat hook` at these moments and tells on stdin what happened:

- before an `agent-chat` command (PreToolUse): the command is allowed, so that nobody is asked;
- after one, and when a turn is over (PostToolUse, Stop, StopFailure): one of these stays in the background and holds the line
  to the app. When the app calls, it ends with code 2, and Claude Code begins a turn with the sentence it has written;
- when the window asks the user for a yes (PermissionRequest), or they stop the turn (Interrupt): the app hears of it;
- when the user begins a new conversation there (SessionEnd): these hooks run no more, and it knows nothing of the chat."""
import json
import re
import sys
from pathlib import Path

from .process import SENTENCE

# How the app calls a conversation that has not loaded the skill yet, such as the one after /clear.
SENTENCE_FOR_NEW = "New message in Agent Chat. Load the agent-chat skill, then run: agent-chat inbox"
# Where Claude Code keeps the log of each session.
LOGS = Path("~/.claude/projects")
# One `agent-chat` command and nothing else: no second command, and nothing that the shell would replace by something else.
WORD = r"[\w@./:,-]+|--to=\d+|'[^']*'(?:\\'(?:'[^']*')?)*|\"(?:[^\"$`\\]|\\[\"$`\\])*\""
PLAIN = re.compile(rf"(?:cd (?:{WORD}) && )?(?:(?:~|{re.escape(str(Path.home()))})/\.local/bin/)?"
                   rf"agent-chat (?:join|inbox|send|wait|history|leave)(?: +(?:{WORD}))*"
                   r"(?: 2>&1)?(?: \| (?:head|tail)(?: -n)? -?\d+)?")
# The same with its text in a here-document, where the shell replaces nothing if its mark is in quotes.
HERE = re.compile(r"(?P<command>.+?) <<(?P<quote>['\"])(?P<mark>\w+)(?P=quote)\n(?P<text>.*)", re.S)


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
    if what == "SessionEnd":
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
    if what in ("PostToolUse", "Stop", "StopFailure") and session.listen_beside():
        print(SENTENCE if session.hooks_path.exists() else SENTENCE_FOR_NEW, file=sys.stderr)
        return 2
    return 0
