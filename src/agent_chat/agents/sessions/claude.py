"""How the app opens a closed Claude Code session for one turn. Never while it is open: two programs in one conversation each go on
for themselves, and the turns of one are lost. What an open one hears and tells is in hook.py."""
import contextlib
import json
import os
import re
import sys
import time
from pathlib import Path

from .hook import SENTENCE_FOR_NEW
from .process import CALLED, alive, started

# How the app calls one whose window is closed: nothing goes on there once its turn is over, and nobody can say yes.
SENTENCE_FOR_CLOSED = SENTENCE_FOR_NEW + """

Your window is closed, so the app has opened you for this one turn. Do all the work in it and leave nothing running in the background, as that ends with the turn. What needs the owner's yes is refused here: if you need one, say so in the chat."""
# Where Claude Code keeps the log of each session.
LOGS = Path("~/.claude/projects")
# Where `claude` may be: an app that is opened in the Finder knows no PATH of the user.
PLACES = ("~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin", "~/.claude/local")
# Where Claude's own app keeps the one it brings along, a folder for each version.
IN_APP = Path("~/Library/Application Support/Claude/claude-code")
# How many seconds Claude Code gets to say which sessions are open.
PATIENCE = 20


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
