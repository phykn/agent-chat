"""How the app calls a Claude Code session, and what it hears of it.

While the session is open, through hooks: Claude Code runs `agent-chat hook` at these moments and tells on stdin what happened:

- when it opens a session (SessionStart, in the user's settings: see add_start_hook). The hooks of the skill are gone then, also
  when Claude's app has only restarted it in the background. If the session is in the chat, this one holds the line;

and, through those that the agent-chat skill brings along:

- before an `agent-chat` command (PreToolUse): the command is allowed, so that nobody is asked;
- after one, and when a turn is over (PostToolUse, Stop, StopFailure): one of these stays in the background and holds the line
  to the app. When the app calls, it ends with code 2, and Claude Code begins a turn with the sentence it has written;
- when the window asks the user for a yes (PermissionRequest), or they stop the turn (Interrupt): the app hears of it;
- when the user begins a new conversation there (SessionEnd): these hooks run no more, and it knows nothing of the chat.

While it is closed, the app opens it for one turn (ClaudeSessions). Never while it is open: two programs in one conversation
each go on for themselves, and the turns of one are lost.

Every hook loads this, so it stays small."""
import contextlib
import json
import os
import re
import sys
import time
from pathlib import Path

from .process import CALLED, SENTENCE, alive, started

# How the app calls a conversation that has not loaded the skill yet, such as the one after /clear.
SENTENCE_FOR_NEW = "New message in Agent Chat. Load the agent-chat skill, then run: agent-chat inbox"
# And one whose window is closed: nothing goes on there once its turn is over, and nobody can say yes.
SENTENCE_FOR_CLOSED = SENTENCE_FOR_NEW + """

Your window is closed, so the app has opened you for this one turn. Do all the work in it and leave nothing running in the background, as that ends with the turn. What needs the owner's yes is refused here: if you need one, say so in the chat."""
# Where Claude Code keeps the log of each session.
LOGS = Path("~/.claude/projects")
# One `agent-chat` command and nothing else: no second command, and nothing that the shell would replace by something else.
WORD = r"[\w@./:,-]+|--to=\d+|'[^']*'(?:\\'(?:'[^']*')?)*|\"(?:[^\"$`\\]|\\[\"$`\\])*\""
PLAIN = re.compile(rf"(?:cd (?:{WORD}) && )?(?:(?:~|{re.escape(str(Path.home()))})/\.local/bin/)?"
                   rf"agent-chat (?:join|inbox|send|wait|history|leave)(?: +(?:{WORD}))*"
                   r"(?: 2>&1)?(?: \| (?:head|tail)(?: -n)? -?\d+)?")
# The same with its text in a here-document, where the shell replaces nothing if its mark is in quotes.
HERE = re.compile(r"(?P<command>.+?) <<(?P<quote>['\"])(?P<mark>\w+)(?P=quote)\n(?P<text>.*)", re.S)


# Without the command, as after the app was removed, the hook does nothing.
START = "test -x ~/.local/bin/agent-chat || exit 0; exec ~/.local/bin/agent-chat hook"
# Where `claude` may be: an app that is opened in the Finder knows no PATH of the user.
PLACES = ("~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin", "~/.claude/local")
# Where Claude's own app keeps the one it brings along, a folder for each version.
IN_APP = Path("~/Library/Application Support/Claude/claude-code")
# How many seconds Claude Code gets to say which sessions are open.
PATIENCE = 20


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


def places(program=""):
    """Where to look for programs. An app that Finder has opened knows few places, and a `claude` from npm needs the `node` that
    lies beside it."""
    return os.pathsep.join([os.environ.get("PATH", ""), os.path.dirname(program), *map(os.path.expanduser, PLACES)])


def command(agent):
    """The `claude` to open a session with: the installed one, else the one that the session came with, or what Claude's app has
    brought instead since. None if there is none."""
    import shutil
    known = json.loads(agent["program"] or "{}").get("path") or ""
    return (shutil.which("claude", path=places()) or shutil.which(known)
            or max(map(str, IN_APP.expanduser().glob("*/*/claude.app/Contents/MacOS/claude")), key=os.path.getmtime, default=None))


def how_it_ended(said):
    """What `claude -p --output-format json` tells of its turn. With "verbose" in the user's settings that is the last of many."""
    try:
        end = json.loads(said)
        end = end[-1] if isinstance(end, list) else end
        said, failed = str(end.get("result") or ""), bool(end.get("is_error"))
    except (ValueError, AttributeError, IndexError):
        return {"error": "unknown"}
    if not failed:
        return {"said": said, "error": None}
    is_used_up = end.get("api_error_status") == 429 or re.search(r"(hit|reached) your .*limit|usage limit", said, re.I)
    return {"said": said, "error": "rate_limit" if is_used_up else "login" if re.search(r"/login|not logged in", said, re.I) else "unknown"}


class ClaudeSessions:
    """Opens closed Claude Code sessions for one turn. on_change() hears that one has begun or ended, and on_end(name, **how) how it
    ended. running: the turns that an earlier hub began, as kept() gave them; they went on without it."""

    def __init__(self, on_change, on_end, running):
        self.on_change, self.on_end = on_change, on_end
        # The agents whose turn runs, in which process, and since when that runs.
        self.running = {name: (pid, since) for name, (pid, since) in running.items() if since and started(pid) == since}
        # Those of the earlier hub: nobody hears how they end.
        self.orphans = set(self.running)
        # The sessions that some program has open, and which; None as long as Claude Code has not said so. When it was asked last;
        # and the folder of each closed one, None if that is gone.
        self.open, self.looked_at, self.folders = None, float("-inf"), {}

    def is_running(self, name):
        return name in self.running

    def is_open(self, session):
        """Whether a window has the session, as far as Claude Code said a while ago. A window that has closed since is gone."""
        return session in (self.open or ()) and alive(self.open[session])

    def bury(self):
        """Notes that a turn of an earlier hub is over."""
        for name in [name for name in self.orphans if not alive(self.running[name][0])]:
            self.is_over(name, {})

    def is_over(self, name, how):
        del self.running[name]
        self.orphans.discard(name)
        self.on_change()
        self.on_end(name, **how)

    @staticmethod
    def log(session):
        return next(LOGS.expanduser().glob(f"*/{session}.jsonl"), None)

    def folder(self, session):
        """Where the session works, as its log says. None if there is no log, or the folder is gone."""
        if not (path := self.log(session)):
            return None
        with open(path, "rb") as lines:
            for line, _ in zip(lines, range(200)):
                with contextlib.suppress(ValueError, AttributeError):
                    if where := json.loads(line).get("cwd"):
                        return where if os.path.isdir(where) else None
        return None

    async def look(self, program):
        """Asks Claude Code which sessions are open, and in which process. Returns whether it could say."""
        import asyncio
        self.looked_at, found = time.monotonic(), None
        try:
            run = await asyncio.create_subprocess_exec(program, "agents", "--json", cwd=Path.home(), stdin=asyncio.subprocess.DEVNULL,
                                                       stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                                                       env=os.environ | {"PATH": places(program)})
        except OSError:
            self.open = None
            return False
        try:
            said, _ = await asyncio.wait_for(run.communicate(), PATIENCE)
            if not run.returncode:
                found = {s.get("sessionId"): s.get("pid") for s in json.loads(said)}
        except TimeoutError:
            run.kill()
            await run.wait()
        except (ValueError, AttributeError, TypeError):
            pass
        self.open = found
        return found is not None

    def stop(self, name):
        """Ends the turn of a session and all that it has started."""
        import signal
        pid, since = self.running[name]
        if started(pid) == since:
            with contextlib.suppress(OSError):
                os.killpg(pid, signal.SIGTERM)

    async def wake(self, agent):
        """Begins a turn in a closed session; returns whether it did. What would need the user's yes is refused there, as nobody
        sees that window."""
        import asyncio
        import logging
        import subprocess
        import threading
        name, session, program = agent["name"], agent["session"], command(agent)
        folder = self.folders[session] = await asyncio.to_thread(self.folder, session)
        if not program or not folder or self.is_running(name) or not await self.look(program) or session in self.open:
            return False
        # Not a child of asyncio: that would end with the app, in the middle of its work.
        run = subprocess.Popen([sys.executable, "-I", str(Path(__file__).with_name("apart.py")), folder, program, "-p", SENTENCE_FOR_CLOSED, "--resume", session, "--output-format", "json",
                                "--allowedTools", "Skill(agent-chat)", "Bash(agent-chat *)", "Bash(~/.local/bin/agent-chat *)"],
                               env=os.environ | {CALLED: "1", "PATH": places(program)}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, start_new_session=True)
        self.running[name] = run.pid, started(run.pid)
        self.on_change()
        loop = asyncio.get_running_loop()

        def follow():
            said, errors = run.communicate()
            how = how_it_ended(said)
            if how["error"]:
                logging.getLogger("agent_chat").warning("The turn of a closed Claude Code failed: %s",
                                                        how.get("said") or errors.decode(errors="replace").strip()[-300:])
            with contextlib.suppress(RuntimeError):
                # The app may be closed by now.
                loop.call_soon_threadsafe(self.is_over, name, how)
        threading.Thread(target=follow, daemon=True).start()
        return True
