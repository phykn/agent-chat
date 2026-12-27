"""One session of Claude Code or Codex in the chat. Every command starts a new Python, so this loads only what is quick to load."""
import contextlib
import fcntl
import json
import os
import re
import socket
import time
import unicodedata
from pathlib import Path

from .process import CALLED, alive, boot_id, host

# How many seconds the hub gets to answer. It holds the call of a waiting session for less than that.
PATIENCE = 45
# Hangul in Latin letters: a syllable begins with one of the first, goes on with one of the second and ends with one of the third.
FIRST = "g kk n d tt r m b pp s ss  j jj ch k t p h".split(" ")
SECOND = "a ae ya yae eo e yeo ye o wa wae oe yo u wo we wi yu eu ui i".split(" ")
THIRD = " k k k n n n t l k m l l l p l m p p t t ng t t k t p t".split(" ")
# Where each program tells a command which session it runs in.
IDS = {"claude": "CLAUDE_CODE_SESSION_ID", "codex": "CODEX_THREAD_ID"}
# How many seconds after a sign of the hooks they are sure to run still.
HOOKS_RUN = 20
NOT_JOINED = "This session has not joined the chat. Run: agent-chat join"
# For a Claude Code in which the hooks of the skill do not run: it is not loaded, or its hooks are switched off.
DEAF = ("The app cannot call this session yet. Load the agent-chat skill, then run: agent-chat inbox. If this line comes again, run "
        "`agent-chat wait` as a background command instead, now and after each answer.")
NEW_HERE = "This conversation is new to the chat. Load the agent-chat skill before you answer: it has the rules, and with it the app can call you."


class HubDownError(ValueError):
    pass


def in_latin(text):
    def spell(char):
        n = ord(char) - ord("가")
        return FIRST[n // 588] + SECOND[n % 588 // 28] + THIRD[n % 28] if 0 <= n < 11172 else char
    return "".join(map(spell, unicodedata.normalize("NFC", text)))


def when(msg):
    """The time of a message as the owner sees it, to the minute."""
    return msg["at"][:16].replace("T", " ")


def how_to_call(program):
    """What the app has to know to call or open a session: its program, and Codex's folder if that is not the usual one."""
    if program and not os.path.isabs(program):
        # One that runs in node shows no more than its name, and the app does not know all places where the session looks.
        import shutil
        program = shutil.which(program) or program
    return json.dumps({"path": program, "home": os.environ.get("CODEX_HOME")})


def is_waiting(key_path):
    """Whether an `agent-chat wait` holds the lock on this key."""
    with open(key_path) as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def busy_names(store, home, pid=None):
    """The names of agents that are there: heard from lately, open in Codex or, while the app is closed, waiting. The name of
    a Claude Code that only sits open is free. What this same Claude Code (pid) used before /clear is its own."""
    from ..core.messages import CODEX, GUESTS
    from ..core.store.agents import RESERVED
    from .codex import is_open
    rows = store.rows()
    mine = {r["name"] for r in rows if pid and r["pid"] == pid and r["kind"] != CODEX}
    keys = [path for path in (home / "sessions").glob("*") if not path.suffix]
    waiting = {store.find_agent(path.read_text()) for path in keys if is_waiting(path)} - {None}
    open_here = {r["name"] for r in rows if r["kind"] == CODEX and r["key_hash"] and is_open(r)}
    return ({a["name"] for a in store.list_agents() if a["state"] != "away"} | waiting | open_here) - mine | {*GUESTS, *RESERVED}


def project(folder):
    # Claude Code keeps worktrees in <project>/.claude/worktrees, under made-up names.
    return re.sub(r"/\.claude/worktrees/.*", "", str(folder))


def pick_name(store, home, folder, kind, pid=None):
    folder = project(folder)
    base = re.sub(r"[^a-z0-9_]+", "-", in_latin(Path(folder).name).lower()).strip("-")[:28].strip("-") or kind
    rows = {r["name"]: r for r in store.rows()}
    if base in rows and rows[base]["kind"] not in (kind, None) and rows[base]["folder"] == folder:
        # Claude Code and Codex work in the same project.
        base = f"{base[:22].strip('-')}-{kind}"
    # The next session in a folder goes on for the last one; one of another project or program with the same name does not.
    taken = busy_names(store, home, pid) | {name for name, r in rows.items() if r["folder"] not in (None, folder) or r["kind"] != kind}
    name, n = base, 2
    while name in taken:
        name, n = f"{base}-{n}", n + 1
    return name


class Session:
    def __init__(self, home, kind=None, sid=None):
        if not kind:
            found = {kind: os.environ[name] for kind, name in IDS.items() if os.environ.get(name)}
            # One of the two may have started the other.
            kind = host()[0] if len(found) > 1 else next(iter(found), None)
            sid = found.get(kind)
        if not sid:
            raise ValueError("Run this from a Claude Code or Codex session: each session is one agent.")
        self.home, self.kind, self.sid = home, kind, sid
        self.key_path = home / "sessions" / sid
        # The Claude Code process that this session runs in, as far as known; and when its hooks ran last.
        self.pid_path, self.hooks_path = self.key_path.with_suffix(".pid"), self.key_path.with_suffix(".hooks")
        self.folder = os.environ.get("PWD", "")

    def join(self, name=None):
        from ..core.messages import GUESTS
        from ..core.store import Store
        from ..core.store.agents import NAME, RESERVED
        if name in GUESTS:
            raise ValueError(f"{name!r} is kept for {name.capitalize()}. Pick another name.")
        if name and (not NAME.fullmatch(name) or name in RESERVED):
            raise ValueError(f"Invalid name {name!r}: use 1-32 of a-z 0-9 _ -, not 'owner', 'all' or 'you'.")
        try:
            folder = project(Path.cwd())
        except FileNotFoundError:
            raise ValueError("This folder is no longer there. Run it again in the project's folder.") from None
        store = Store(self.home / "chat.db")
        store.note_boot(boot_id())
        _, pid, program = host()
        with store.db:
            # One at a time, so that two sessions that join together do not take the same name.
            store.db.execute("begin immediate")
            current = store.find_agent(self.key_path.read_text()) if self.key_path.exists() else None
            if current and name and current != name:
                raise ValueError(f"This session is already agent {current!r}. To change its name: agent-chat leave, then agent-chat join {name}")
            if not current and name and name in busy_names(store, self.home, pid):
                raise ValueError(f"Agent {name!r} is in use by another session. Pick another name.")
            name = name or current or pick_name(store, self.home, folder, self.kind, pid)
            if not current:
                # Local sessions are trusted, so a new session may take over a name an old one used.
                new = not store.has_agent(name)
                key = store.add_agent(name) if new else store.renew_key(name)
                store.start_fresh(name, new)
                self.key_path.parent.mkdir(exist_ok=True)
                self.key_path.touch(0o600)
                self.key_path.write_text(key)
            else:
                store.remind(name)
            store.mark_seen(name)
            store.set_session(name, self.kind, self.sid, how_to_call(program))
            # While another window of this session waits, the hub goes on watching the Claude Code there: that wait ends with it.
            if not current or not is_waiting(self.key_path):
                store.set_process(name, pid)
                if pid and self.kind == "claude":
                    self.pid_path.write_text(str(pid))
            store.set_folder(name, folder)
            # A folder's name in another script is what the owner calls it.
            called = re.sub(r"\s+", "-", unicodedata.normalize("NFC", Path(folder).name))
            store.set_aliases(name, [] if called.isascii() else [called])
        try:
            agents = {a["name"]: a["state"] for a in self.call("history", limit=1)["agents"] if a["name"] != name}
            here, away = [n for n, state in agents.items() if state != "away"], [n for n, state in agents.items() if state == "away"]
            print(f"This session is {name} in Agent Chat. Others there: {', '.join(here) or 'nobody yet'}."
                  + (f" Away: {', '.join(away)}." if away else ""))
        except HubDownError as e:
            print(f"This session is {name} in Agent Chat. {e}")
        print(DEAF if self.is_deaf() else "When a message comes for you, the app calls you here: do not wait or look for it.")

    def note_hooks(self):
        """The hooks of the skill run in this session."""
        self.hooks_path.parent.mkdir(exist_ok=True)
        self.hooks_path.touch()

    def is_deaf(self):
        """Whether nothing listens for the app here. A Codex and a turn that the app began need nothing;
        in a Claude Code the hook that comes after this command does it."""
        has_hooks = self.hooks_path.exists() and time.time() - self.hooks_path.stat().st_mtime < HOOKS_RUN
        return self.kind == "claude" and not os.environ.get(CALLED) and not has_hooks and not is_waiting(self.key_path)

    def take_over(self):
        """After /clear the same Claude Code goes on under a new session id. The app still calls it, so it takes over what it
        was in the chat. Returns whether it did."""
        if self.key_path.exists() or self.kind != "claude":
            return False
        for pid_path in sorted(self.pid_paths(host()[1]), key=lambda path: -path.stat().st_mtime):
            old = pid_path.with_suffix("")
            if old.exists():
                from ..core.store import Store
                store = Store(self.home / "chat.db")
                if name := store.find_agent(old.read_text()):
                    old.rename(self.key_path)
                    pid_path.rename(self.pid_path)
                    store.set_session(name, self.kind, self.sid)
                    return True
        return False

    def key(self):
        try:
            return self.key_path.read_text()
        except FileNotFoundError:
            raise ValueError(NOT_JOINED) from None

    def call(self, command, **asked):
        asked |= {"command": command, "key": self.key(), "folder": self.folder}
        try:
            with socket.socket(socket.AF_UNIX) as line:
                line.settimeout(PATIENCE)
                line.connect(str(self.home / "hub.sock"))
                line.sendall(json.dumps(asked).encode() + b"\n")
                with line.makefile("rb") as answers:
                    said = answers.readline()
        except TimeoutError:
            raise HubDownError("The Agent Chat app does not answer. Ask the user to quit and reopen it.") from None
        except PermissionError as e:
            # The app may well be running.
            raise PermissionError(f"No way to the Agent Chat app from here: {e.strerror}") from None
        except OSError:
            said = b""
        # An answer that breaks off is that of a hub that crashed.
        if not said.endswith(b"\n"):
            raise HubDownError("The Agent Chat app is not running. Ask the user to open it.")
        answer = json.loads(said)
        if "error" in answer:
            raise ValueError(answer["error"])
        return answer

    def bring(self, wanted):
        """Copies pictures for the app that lie where this session works: before the app itself reads on another disk or in
        the owner's own folders, macOS asks the owner."""
        if not wanted:
            return
        import subprocess
        from concurrent.futures import ThreadPoolExecutor

        from ..core import pictures

        def look(picture):
            try:
                return pictures.keep(self.home / "pictures", picture["path"])
            except (OSError, subprocess.SubprocessError):
                return None
        with ThreadPoolExecutor(4) as pool:
            found = [{"id": p["id"], "n": p["n"], "found": f} for p, f in zip(wanted, pool.map(look, wanted))]
        # Without them the app shows only names; the session's own work goes on.
        with contextlib.suppress(ValueError):
            self.call("pictures", found=found)

    def show(self, answer):
        """Prints the messages that the hub hands over."""
        # One JSON object per line, so a message's own text can never pass as a line from someone else.
        for msg in answer["messages"]:
            line = {"id": msg["id"], "from": msg["sender"], "at": when(msg), "expects_your_reply": msg["expects_your_reply"], "text": msg["text"]}
            # "again" marks a message that this session read before and answered nothing to.
            extra = {key: msg[key] for key in ("again", "answers_you", "also_for", "reply_to") if msg.get(key)}
            print(json.dumps(line | extra, ensure_ascii=False), flush=True)
        self.bring(answer["bring"])

    def read_inbox(self, **place):
        """Prints the new messages. Returns what the hub said."""
        answer = self.call("read", **place)
        self.show(answer)
        if any(m["expects_your_reply"] for m in answer["messages"]):
            print("When it is done, answer: agent-chat send --to ID 'text'")
        return answer

    def show_inbox(self):
        is_new, place = self.take_over(), {}
        if self.kind == "codex":
            # It may have been opened in another Codex since, and that one has to be called.
            _, pid, program = host()
            place = {"pid": pid, "program": program and how_to_call(program)}
        answer = self.read_inbox(**place)
        if not answer["messages"]:
            print("Nothing new for you.")
        if answer["others"]:
            print(f"{answer['others']} more not for you: agent-chat history {answer['back']}")
        if self.is_deaf():
            print(NEW_HERE if is_new else DEAF)

    def show_history(self, limit):
        chat = self.call("history", limit=limit)
        print(json.dumps({"agents": {a["name"]: a["state"] for a in chat["agents"]}}, ensure_ascii=False))
        for msg in chat["messages"]:
            line = {"id": msg["id"], "from": msg["sender"], "at": when(msg), "text": msg["text"]}
            print(json.dumps(line | {key: msg[key] for key in ("to", "reply_to") if msg.get(key)}, ensure_ascii=False))

    def send(self, text, reply_to=0, working=False):
        # The hub says the same, but one of many megabytes would not even get there.
        if len(text.strip()) > 20000:
            raise ValueError("Text must be 1-20000 characters.")
        from ..core import pictures
        # Those where macOS would ask the owner whether this may look are left alone.
        shown = pictures.find(text)
        near = [path for path in shown if pictures.place(path) in ("", pictures.place(self.folder))]
        sizes = {path: size for path in near if (size := pictures.size(path))}
        result = self.call("send", text=text, reply_to=reply_to, working=working, sizes=sizes)
        if "messages" in result:
            self.show(result)
            raise ValueError(result["note"])
        print(f"Sent as message {result['id']}.")
        if lost := [path for path in near if not os.path.exists(os.path.expanduser(path))]:
            print(f"There is no picture at {', '.join(lost)}, so the owner sees none. Check the path and send it again.")
        elif shown:
            print("The owner sees the picture." if len(shown) == 1 else f"The owner sees the {len(shown)} pictures.")
        if result.get("note"):
            print(result["note"])
        if result["waiting_for_you"]:
            print(f"{result['waiting_for_you']} new for you meanwhile. Run: agent-chat inbox")
        if self.is_deaf():
            print(DEAF)
        self.bring(result["bring"])

    def wait(self):
        """For a Claude Code in which the hooks do not run: ends when a message is there, and prints it."""
        if self.kind == "codex":
            print("Codex needs no wait: the app calls this session by itself.")
            return
        key, pid = self.key(), host()[1]
        known = int(self.pid_path.read_text() or 0) if self.pid_path.exists() else 0
        # A second one would tell the hub that this session is free while it works on what the first one brought.
        with open(self.key_path) as lock:
            # The one of a Claude Code that has just quit ends within seconds.
            for _ in range(8):
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    # Under no Claude Code any more, it has outlived the last one known.
                    pid = pid or known
                    self.pid_path.write_text(str(pid))
                    try:
                        while self.listen(key, pid):
                            # The app may quit just now, or another command may have read the message meanwhile.
                            with contextlib.suppress(HubDownError):
                                if self.read_inbox()["messages"]:
                                    break
                    except ValueError:
                        # Whoever leaves is out of the chat a moment before the key is gone.
                        time.sleep(0.5)
                        if self.key_path.exists() and self.key() == key and not self.is_followed(pid):
                            raise
                        print("This no longer listens: the session has left the chat, or joined it anew.")
                    return
                except BlockingIOError:
                    time.sleep(1)
        if pid and known not in (0, pid) and alive(known):
            raise ValueError("This session is also open in another window, which gets its messages. Close it there, then run this again.")
        print("Another one already listens for this session. That one is enough.")

    def listen_beside(self, is_start=False):
        """The same for a hook, which waits beside the work of the session. Returns whether the app calls. is_start: the
        session has just been opened, so the one that still listens may be that of the process before, which ends within seconds."""
        pid = host()[1]
        try:
            key = self.key()
            with open(self.key_path) as lock:
                for _ in range(40 if is_start else 0):
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        time.sleep(0.25)
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.pid_path.write_text(str(pid or 0))
                return self.listen(key, pid, beside=True)
        except (ValueError, OSError):
            # It has left, or another one listens already.
            return False

    def listen(self, key, pid, beside=False):
        """Holds the line to the app until it calls this session: True. False once the Claude Code has quit. An error of the
        app ends it as well."""
        # An update may replace the package while this waits, so what it needs later is loaded now.
        from ..core import pictures  # noqa: F401
        while alive(pid):
            try:
                # Not with a new key: the session left and joined again, and that one waits by itself.
                if self.key() != key:
                    raise ValueError(NOT_JOINED)
                answer = self.call("wait", pid=pid, beside=beside)
            except HubDownError:
                # The app may be reopened; the session keeps waiting instead of going deaf.
                time.sleep(2)
                continue
            if answer["gone"]:
                # What is new stays unread, for whoever comes back under this name.
                return False
            if answer["expecting_your_reply"]:
                return True
            self.bring(answer["bring"])
        return False

    def pid_paths(self, pid):
        """The .pid files of all sessions that this Claude Code has had: each /clear begins a new one."""
        return [path for path in self.pid_path.parent.glob("*.pid") if pid and path.read_text() == str(pid)]

    def is_followed(self, pid):
        """Whether the same Claude Code has joined under another session id since this wait began, as after /clear."""
        began = self.pid_path.stat().st_mtime
        return any(path.stat().st_mtime > began for path in self.pid_paths(pid))

    def leave(self):
        """What this Claude Code was in the chat before /clear leaves as well: what listens for it may still run."""
        from ..core.store import Store
        store, names = Store(self.home / "chat.db"), []
        before = self.pid_paths(host()[1]) if self.kind == "claude" else []
        for pid_path in dict.fromkeys([self.pid_path, *before]):
            key_path = pid_path.with_suffix("")
            if key_path.exists() and (name := store.find_agent(key_path.read_text())):
                store.leave(name)
                names.append(name)
            # Without its key what still listens ends, and the session may come back under another name.
            for path in (key_path, pid_path, key_path.with_suffix(".hooks")):
                path.unlink(missing_ok=True)
        print(f"This session has left the chat. To come back: agent-chat join {names[0]}" if names else "This session is not in the chat.")
