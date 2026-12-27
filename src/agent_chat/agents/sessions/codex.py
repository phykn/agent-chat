"""How the app calls a Codex session, and what it sees of it. The call is one fixed sentence that `codex queue` puts into the
session: Codex begins a turn with it, in its own app and in the terminal alike, as soon as the session is free. How the turn
goes stands in the log that Codex keeps of each session. The app only reads there.

Every `agent-chat` command loads this, so it stays small."""
import contextlib
import fcntl
import json
import os
import struct
from datetime import UTC, datetime
from pathlib import Path

from .process import SENTENCE, alive

# Where `codex` may be, if the one that the session came with is gone after an update.
PLACES = ("/opt/homebrew/bin", "/usr/local/bin", "~/.local/bin", "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS")
# How much of a long log is read at first, and how many seconds a call may take.
TAIL, PATIENCE = 1_000_000, 20


def program(agent):
    """What the session told the app when it joined: the path of its Codex, and Codex's folder if that is not the usual one."""
    known = json.loads(agent["program"] or "{}")
    return known.get("path"), known.get("home")


def folder(agent):
    return Path(program(agent)[1] or "~/.codex").expanduser()


def is_held(path):
    """Whether a program holds the lock on this file, asked without touching the lock."""
    with open(path) as file:
        # struct flock of macOS: start, length, process, type, whence.
        found = fcntl.fcntl(file, fcntl.F_GETLK, struct.pack("qqihh", 0, 0, 0, fcntl.F_WRLCK, 0))
    return struct.unpack("qqihh", found)[3] != fcntl.F_UNLCK


def is_open(agent):
    """Whether some Codex has this session open: it keeps a lock for each. An older one is known by its process alone."""
    locks = folder(agent) / "thread-writer-locks"
    if not locks.is_dir():
        return bool(agent["pid"]) and alive(agent["pid"])
    try:
        return is_held(locks / f"{agent['session']}.lock")
    except OSError:
        return False


class Log:
    """What Codex writes down of one session."""

    def __init__(self, home, thread):
        self.home, self.thread = home, thread
        self.path, self.read_to = None, 0
        # Whether a turn runs, whether the app's call began it, and whether the owner stopped the last one: then what is
        # queued waits until they write there again.
        self.runs = self.was_called = self.is_paused = False
        # The commands that asked for the owner's yes and have no result yet, and since when.
        self.asking = {}

    def find(self):
        if self.path and self.path.exists():
            return self.path
        # The first half of the id is the time at which the session began, in milliseconds.
        began = datetime.fromtimestamp(int(self.thread.replace("-", "")[:12], 16) / 1000)
        name, days = f"rollout-*-{self.thread}.jsonl", self.home / "sessions"
        self.path = next(days.glob(f"{began:%Y/%m/%d}/{name}"), None) or next(days.glob(f"*/*/*/{name}"), None)
        return self.path

    def news(self):
        """How the turns ended that ended since the last look; None if the session did nothing at all."""
        path = self.find()
        size = path.stat().st_size if path else 0
        if size == self.read_to:
            return None
        is_first = not 0 < self.read_to <= size
        start = max(0, size - TAIL) if is_first else self.read_to
        with open(path, "rb") as file:
            file.seek(start)
            new = file.read()
        # The last line may still be written.
        new = new[:new.rfind(b"\n") + 1]
        self.read_to = start + len(new)
        ends, knows = [], False
        for line in new.splitlines():
            if any(word in line for word in (b'"task_', b'"turn_', b"require_escalated", b"Agent Chat")) or self.asking and b"_output" in line:
                with contextlib.suppress(ValueError):
                    entry = json.loads(line)
                    what = entry.get("payload")
                    knows |= isinstance(what, dict) and self.take(entry.get("timestamp"), what, ends)
        if is_first and start and not knows:
            # The turn began further up.
            self.runs = True
        return [] if is_first else ends

    def take(self, at, what, ends):
        """Takes one entry of the log; returns whether it tells how the turn stands."""
        kind = what.get("type") or ""
        if kind in ("task_started", "turn_started"):
            self.runs, self.is_paused, self.was_called = True, False, False
        elif kind in ("task_complete", "turn_complete"):
            self.runs, self.asking = False, {}
            error = what.get("error") or {}
            ends.append({"said": what.get("last_agent_message") or "", "called": self.was_called,
                         "error": error.get("codex_error_info") or "unknown" if error else None})
        elif kind == "turn_aborted":
            self.runs, self.is_paused, self.asking = False, True, {}
            ends.append({"stopped": True})
        else:
            if kind == "message" and what.get("role") == "user":
                self.was_called |= SENTENCE in json.dumps(what.get("content"))
            elif kind.endswith("_call") and "require_escalated" in json.dumps(what):
                self.asking[what.get("call_id")] = at
            elif kind.endswith("_output"):
                self.asking.pop(what.get("call_id"), None)
            return False
        return True


class CodexSessions:
    """The Codex sessions in the chat. on_end(name, **how) hears how a turn of one ended."""

    def __init__(self, on_end):
        self.on_end = on_end
        self.logs = {}

    def log(self, agent):
        thread = agent["session"]
        if thread not in self.logs:
            self.logs[thread] = Log(folder(agent), thread)
        return self.logs[thread]

    def look(self, agents):
        """Reads what is new in the logs of these agents. Returns the names of those that did something."""
        moved = []
        for agent in agents:
            if (ends := self.log(agent).news()) is not None:
                moved.append(agent["name"])
                for how in ends:
                    self.on_end(agent["name"], **how)
        return moved

    def is_running(self, agent):
        return self.log(agent).runs and is_open(agent)

    def is_paused(self, agent):
        return self.log(agent).is_paused

    def last_sign(self, agent):
        """When the session last did anything."""
        path = self.log(agent).find()
        return datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(timespec="seconds") if path else None

    def asked_at(self, agent):
        """When the session asked for a yes in its window, if nothing came of that yet."""
        return min((at for at in self.log(agent).asking.values() if at), default=None)

    def command(self, agent):
        import shutil
        path = program(agent)[0]
        if path and os.access(path, os.X_OK):
            return path
        return shutil.which("codex", path=os.pathsep.join([os.environ.get("PATH", ""), *map(os.path.expanduser, PLACES)]))

    async def wake(self, agent):
        """Puts the sentence into the session's queue; returns whether it got there."""
        import asyncio
        import logging
        log, command = logging.getLogger("agent_chat"), self.command(agent)
        if not command:
            log.warning("There is no codex command to call %s with", agent["name"])
            return False
        home = program(agent)[1]
        run = await asyncio.create_subprocess_exec(
            command, "queue", "--thread", agent["session"], "--message", SENTENCE, cwd=Path.home(),
            env=os.environ | ({"CODEX_HOME": home} if home else {}), stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        try:
            _, said = await asyncio.wait_for(run.communicate(), PATIENCE)
        except TimeoutError:
            run.kill()
            await run.wait()
            said = b"it took too long"
        if run.returncode:
            log.warning("Codex could not be called: %s", said.decode(errors="replace").strip()[-300:])
        return run.returncode == 0
