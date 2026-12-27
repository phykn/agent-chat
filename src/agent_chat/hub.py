import asyncio
import collections
import contextlib
import errno
import fcntl
import functools
import itertools
import json
import logging
import os
import re
import shutil
import signal
import socket
import subprocess
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import uvicorn

from . import claude, codex, pictures
from .api import build_app, serve_session
from .claude import LOGS, ClaudeSessions, add_start_hook
from .codex import CodexSessions
from .config import read_config
from .muse import TURN_SECONDS, MuseLink, load_gadget
from .phone import PhoneLink
from .pickle import GUIDE, PickleLink
from .process import alive, boot_id, started
from .store import (
    CLAUDE,
    CODEX,
    GUESTS,
    HUB,
    MENTION,
    MUSE,
    NICKNAMES,
    OWNER_DAYS,
    PICKLE,
    QUOTED,
    Refused,
    Store,
    ago,
    asks,
    asks_owner,
    concerns,
    ends_with_question,
    is_for_anyone,
    is_working,
    runs,
    wants,
)

# How many of the latest messages one look brings.
INBOX_LIMIT = 50
# The most that one look brings, as JSON: Muse's side takes no more than 256 KB at once.
INBOX_BYTES = 245_000
# How many seconds the sessions get to call again after a start or a sleep of the Mac; they do so within five.
SETTLING = 15
# How many seconds one call of a waiting session is held while nothing comes, and how often what only time changes is looked at.
WAIT, LOOK = 25, 5
# How many pictures one session copies at a time, and how many seconds later it looks once more for one that was not there.
BATCH, SECOND_LOOK = 8, 60
# How many bytes the copies of pictures may take on the disk; the oldest go first.
PICTURE_BYTES = 2_000_000_000
# How many half seconds to wait for what a hub that is still stopping holds.
PATIENCE = 20
# What the app gets of a message, and what the agents get.
FOR_APP = ("id", "sender", "text", "at", "reply_to", "to", "news", "kind")
FOR_WALL = ("id", "sender", "at", "n", "path", "copy", "small", "width", "height")
# How many of the latest messages are looked at for what the owner is told of on their phone.
PHONE_NEWS = 200
FOR_AGENTS = ("id", "sender", "text", "at", "reply_to", "expects_your_reply", "answers_you", "again", "also_for")

# How many seconds one look of Pickle, or of a script that listens for it, may last.
PICKLE_WAIT = 50
# Its scripts listen in turn whether it is called, so it comes at once, if none is missing for longer than this. A Pickle that got
# its invitation before that has one that asks every five minutes. After how many seconds without any it does not come: of the
# first kind, and of the second.
PICKLE_GAP, PICKLE_LISTENS, PICKLE_CHECKS = 130, 360, 900
# How many seconds after it last did something it goes on looking for more, before it leaves: as above.
PICKLE_STAYS, PICKLE_WAITS = 80, 260
# How many seconds after a call the next one goes out for the same thing, and the third one; and how many there are at most.
SOON, LATER, MOST_CALLS = 600, 3600, 3
# How many seconds an agent has to come once it is called.
COMES_WITHIN = 180
# How many seconds pass between two looks at which windows of Claude Code are open, while some seem closed.
WINDOWS = 600
# How many seconds after its last sign Muse still counts as at work on a request: when this Mac follows its turns, and
# when it no longer can, because the hub started anew meanwhile.
AT_WORK, RESUMED = 300, 900
# How many seconds the same text again counts as sent again, because the answer to the first was lost on the way.
SENT_AGAIN = 300

# Why a message gets no answer. The page has these in the owner's language; the agents read them as well.
SILENT = "{} read this twice and did not answer. Ask again if you still need it."
NOT_COMING = "{} cannot come right now. It gets this when it is back."
HALTED = "{} was stopped before it answered this."
GONE = "{} left the chat without answering."
CLEARED = "The chat was cleared before {} answered this. Ask again if you still need it."
STOPPED = "These two asked each other too many questions, so they stop here. Only the owner can let them go on, by writing to one of them."
# Why an agent does not come, and what the owner can do. Those for the connection to Pickle are in pickle.py.
NO_MUSE = "Muse is not connected. Connect it in Settings"
MUSE_ASLEEP = "Muse is asleep. Open the Muse app once"
MUSE_OFFLINE = "No connection to Muse. Check the internet, then open the Muse app"
NOT_YET = "Pickle has not come yet. Send it the invitation in Settings"
USED_UP = "It has reached its usage limit. It goes on after the reset"
FAILED = "Its last turn failed. Look at its window"
NOT_ALONE = "It could not work with its window closed. Open the window and look there"
# Claude's own app and the `claude` that opens a closed session may each have a login of their own.
LOGGED_OUT = "Claude Code is not logged in. Open its window, or run “claude” in Terminal and log in"
NO_FOLDER = "Its window is closed, and its folder or its conversation is gone. So it cannot be opened"
NOT_OPENED = "Its window is closed, and the app cannot open it. Open it yourself"
OUT_OF_REACH = "Its window is open, but the app cannot reach it. Write “join the chat” there"
PAUSED = "Stopped in its window. Write anything there, and it goes on"
DOES_NOT_COME = {MUSE: "Did not come. Say “check the chat” in the Muse app", PICKLE: "Not here. Say “join the chat” in the Pickle app",
                 CLAUDE: "Did not come. Look at its window", CODEX: "Did not come. Look at its window"}
# The errors of Codex and Claude Code that mean so.
NO_MORE = ("usage_limit_exceeded", "rate_limit", "billing_error")
# What an agent hears instead of a post that may be out of date.
HELD = "Not posted: this came while you worked. Read it first, then post what still holds."
ANSWERED = "Not posted: {} has answered this already. Post only what is missing there, or nothing."


def serve(home, stop_on_eof):
    if stop_on_eof:
        threading.Thread(target=stop_after_stdin, daemon=True).start()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    # Sessions of an older version call the hub every two seconds; per-request logs would grow the log without end.
    logging.getLogger("mcp").setLevel(logging.WARNING)
    lock = lock_home(home)
    cfg = read_config(home)
    cfg["port"] = free_port(home, cfg["port"])
    hub = Hub(cfg, Store(home / "chat.db"), home)
    if stop_on_eof and home == Path("~/.agent-chat").expanduser():
        hub.keep_sessions_in_reach(Path("~/.claude/settings.json").expanduser())

    HubServer(hub, by_app=stop_on_eof).run()
    lock.close()


class HubServer(uvicorn.Server):
    """Serves the app's page over HTTP and the sessions over a socket in the chat's folder. No other user of this Mac and no
    program that takes the port can stand in for either side there."""

    def __init__(self, hub, by_app=False, log_level=None):
        self.hub, self.by_app, self.door, self.tasks = hub, by_app, None, []
        app = build_app(hub)
        hub.phone.app = app
        hub.phone.headers = [(b"host", f"127.0.0.1:{hub.cfg['port']}".encode()), (b"cookie", f"agent-chat={hub.key}".encode())]
        super().__init__(uvicorn.Config(app, host="127.0.0.1", port=hub.cfg["port"], log_level=log_level,
                                        timeout_graceful_shutdown=2, access_log=False))

    async def startup(self, sockets=None):
        await super().startup(sockets)
        if not self.started:
            return
        # One that a crashed hub left is in the way; that hub is gone, or this one would not hold the lock.
        path = self.hub.home / "hub.sock"
        path.unlink(missing_ok=True)
        self.door = await asyncio.start_unix_server(functools.partial(serve_session, self.hub), path, limit=2 ** 24)
        self.tasks = [asyncio.create_task(self.hub.keep_pictures()), asyncio.create_task(self.hub.keep_calling(self.by_app))]
        if self.by_app:
            self.tasks += [asyncio.create_task(link.keep_connected()) for link in (self.hub.pickle, self.hub.phone)]

    async def shutdown(self, sockets=None):
        self.hub.stop_waiting()
        self.door.close()
        await asyncio.gather(self.hub.link.stop(), super().shutdown(sockets))


def lock_home(home):
    """One hub at a time serves a home: two would both call the agents, and Muse's pairing allows one connection."""
    lock = open(home / "hub.lock", "w")
    for _ in range(PATIENCE):
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return lock
        except BlockingIOError:
            time.sleep(0.5)
    raise ValueError("Agent Chat is already running.")


def free_port(home, port):
    """The chat's port. If another program holds it for good, the chat moves to a free one and keeps that."""
    def is_free(port):
        with socket.socket() as sock:
            sock.settimeout(1)
            return sock.connect_ex(("127.0.0.1", port)) == errno.ECONNREFUSED

    for _ in range(PATIENCE):
        if is_free(port):
            return port
        time.sleep(0.5)
    port = next(p for p in range(8100, 9000) if is_free(p))
    path = home / "config.toml"
    lines = path.read_text().splitlines() if path.exists() else []
    path.write_text("\n".join([*(line for line in lines if not re.match(r"\s*port\s*=", line)), f"port = {port}"]) + "\n")
    return port


def wakes(msg):
    """Whether a message that mark_replies has judged is for the agent: to answer, or an answer to its question."""
    return msg["expects_your_reply"] or msg.get("answers_you", False)


def title(name):
    """The name of an agent as a sentence has it."""
    return name.capitalize() if name in GUESTS else name


def later(at, **time):
    return (datetime.fromisoformat(at) + timedelta(**time)).isoformat(timespec="seconds")


def as_id(value):
    """The id of a message as an agent writes it: 12, "12" or "#12". 0 if it is none."""
    found = re.fullmatch(r"\s*#?(\d{1,18})\s*", str(value), re.ASCII) if type(value) in (int, str) else None
    return int(found[1]) if found else 0


def pick(msg, keys):
    return {key: msg[key] for key in keys if key in msg}


def for_agent(msg):
    """What an agent gets of a message, with the time as the owner sees it: "tomorrow" is the day after that."""
    return pick(msg, FOR_AGENTS) | {"at": datetime.fromisoformat(msg["at"]).astimezone().isoformat(timespec="seconds")}


def cut(msgs, most, is_kept=lambda msg: False):
    """The latest messages, and of the older ones those to keep. If not all fit, those to keep come first."""
    chosen, size = {}, 0
    for msg in [*filter(is_kept, reversed(msgs)), *reversed(msgs[-most:])]:
        if msg["id"] not in chosen:
            size += len(json.dumps(msg))
            if size > INBOX_BYTES:
                break
            chosen[msg["id"]] = msg
    return [msg for msg in msgs if msg["id"] in chosen]


def stop_after_stdin():
    # The app holds the other end of stdin; when it quits or crashes the pipe closes and the hub stops. Read without
    # Python's buffer: its lock would turn a hub that ends with an error into a crash that hides the error.
    while os.read(0, 1024):
        pass
    os.kill(os.getpid(), signal.SIGTERM)


class Turn:
    """How it stands with one AI: when it was in the chat, what it was called for, and how its last turn ended. The same for
    all of them."""

    def __init__(self, session=None):
        never = float("-inf")
        # Which session of Claude Code or Codex it is.
        self.session = session
        # When it last read, when it last did anything here, and when its last turn ended, as far as this Mac saw.
        self.read_at = self.at = self.over_at = never
        # When it last got something to do, and when it last posted more than that it is at work.
        self.took_at = self.posted_at = never
        # What it was called for last (a message, and whether that was new or came again), when, and how many calls in a row
        # that makes; and whether the hub has started anew since.
        self.woken, self.resumed = None, False
        # How many calls in a row did not get through, for which message the last one was, and when the next one may go out for it.
        self.refused, self.vain, self.retry_at = 0, None, 0
        # Whether it has answered all that it had: then its turn is as good as over.
        self.done = False
        # Its last post and what came back: sent again after the connection broke, it is not posted twice.
        self.post = None
        # Whether its last answer was held back, and which answers of others it has been shown for that.
        self.held, self.shown = False, set()
        # Where it was in the chat before it last read, and what it got to do then.
        self.taken = None
        # How many messages came with that which were not for it, and how far back the history shows them.
        self.others = self.back = 0
        # The ids of what it got to answer and has not answered yet.
        self.got = []
        # What to take back if it reads after all: see turn_over.
        self.unread_from = None
        # How much it said in its window when its last turn ended.
        self.told = 0
        # Since when only something in its background goes on.
        self.rests_at = None
        # Why its last turn failed, and when its window last asked the owner for a yes.
        self.trouble = self.asked_at = None
        # Whether that was a turn for which the app had opened a closed session, and whether the owner has stopped it.
        self.was_opened = self.is_halted = False
        # Whether Pickle was told that nothing more comes, so that it leaves; and whether it got the rules since it came.
        self.has_left = self.knows_rules = False

    def came(self):
        """Whether it has read since it was called."""
        return not self.woken or self.read_at >= self.woken["at"]


class Hub:
    def __init__(self, cfg, store, home):
        self.cfg = cfg
        self.store = store
        self.home = Path(home)
        store.note_boot(boot_id())
        self.queues = set()
        # What the app got last of the agents and their questions, so that it hears only of changes.
        self.told_app = None
        # Set, and then replaced, when something new is in the chat.
        self.news = asyncio.Event()
        # How often somebody was asked to copy a picture, and when last.
        self.looked_for = {}
        # What each agent has not read yet.
        self.scored = {}
        # When the sessions last did something, and when that was looked up.
        self.signs = {}
        self.stopping = False
        # The app shares a key with its hub and its page. Anyone else who finds the port, such as another user of this Mac,
        # can neither read the chat there nor write as the owner.
        self.key = os.environ.pop("AGENT_CHAT_KEY", "")
        self.started_at = time.monotonic()
        # The app names its Bluetooth helper; without the app this Mac cannot be paired with Muse.
        self.link = MuseLink(self.home / "muse-wake", os.environ.get("AGENT_CHAT_PAIRING"), self.muse_command)
        self.linked_at, self.paired = time.monotonic(), self.link.is_paired()
        self.codex = CodexSessions(self.session_over)
        self.claude = ClaudeSessions(self.window_changed, self.window_over, json.loads(store.meta("opened") or "{}"))
        # The turns whose process is noted with their session, and when the processes of the others were looked at last.
        self.shown, self.counted_at = {name: pid for name, (pid, _) in self.claude.running.items()}, float("-inf")
        # The closed sessions that are just being opened; and where Claude Code has its settings, if the app may add its hook there.
        self.opening, self.settings_path = {}, None
        # When a script of Pickle's last asked, when those came that listen, and whether these leave no gap. If one did before this
        # start, it asks again within minutes.
        self.pickle_checked = self.started_at if store.meta("pickle_checked") >= ago(days=1) else float("-inf")
        self.pickle_listens, self.is_pickle_quick = collections.deque(maxlen=20), bool(store.meta("pickle_quick"))
        self.pickle = PickleLink(self.home / "pickle.json", self.pickle_command, self.lost_by_pickle)
        # The owner's phone, on which the same page shows.
        self.phone = PhoneLink(self.home / "phone.json", self.tell_app)
        self.pickle.other, self.phone.other = self.phone, self.pickle
        self.pickle.known = bool(store.meta("pickle_checked"))
        # A session that joined with an older version did not say which one it is, but its key has its name.
        for key in (self.home / "sessions").glob("*"):
            if not key.suffix and (name := store.find_agent(key.read_text())) and not store.row(name)["session"]:
                store.set_session(name, CLAUDE, key.name)
        self.turns = collections.defaultdict(Turn)
        self.resume_calls()
        store.comes, store.opens = self.comes, self.opens
        # A Muse that joined with an older version loses its key, and gets the names built in since.
        if muse := store.row(MUSE):
            store.renew_key(MUSE)
            store.set_aliases(MUSE, list(dict.fromkeys([*NICKNAMES[MUSE], *(muse["aliases"] or "").split()]))[:5])
        self.keep_pickle_in_chat()

    def resume_calls(self):
        """A hub that starts anew, after an update of the app, say, has to know whom the last one called, or it would call them
        twice for the same work."""
        saved = json.loads(self.store.meta("woken") or "null") or {}
        if "call" in saved:
            # Before Codex came, only Muse was called.
            saved = {MUSE: saved}

        def awake(at):
            return time.monotonic() - max(time.time() - at, 0)
        for row in self.store.rows():
            turn = self.turns[row["name"]] = Turn(row["session"])
            if woken := saved.get(row["name"]):
                turn.woken, turn.resumed = {"call": tuple(woken["call"]), "at": awake(woken["at"]), "tries": woken["tries"], "pid": woken.get("pid")}, True
                # It came if it has read so far; when it was seen last says less, and has whole seconds only.
                if row["seen"] and row["cursor"] >= woken["call"][0]:
                    turn.read_at = turn.at = max(turn.woken["at"], awake(datetime.fromisoformat(row["seen"]).timestamp()))

    def called(self, name, woken):
        """Notes the call that goes out to an agent, or None: that it was not called."""
        turn = self.turns[name]
        if woken:
            # The process that hears it, which may end before it reads.
            woken["pid"] = self.store.pid(name) if self.store.kind(name) == CLAUDE else None
        turn.woken, turn.resumed, turn.done = woken, False, False
        now = time.time() - time.monotonic()
        self.store.set_meta("woken", json.dumps({n: t.woken | {"at": now + t.woken["at"]} for n, t in self.turns.items() if t.woken}))

    def identify(self, key):
        """The agent that this key belongs to."""
        name = self.store.find_agent(key)
        if not name:
            raise Refused("Unknown or missing agent key: another session has taken this name, or the owner removed it "
                          "from the list. Run: agent-chat join")
        self.store.mark_seen(name)
        # It is there, whatever kept it from coming before.
        self.turns[name].refused = self.turns[name].retry_at = 0
        session = self.store.row(name)["session"]
        if self.turns[name].session not in (None, session):
            # Another one goes on under this name; what the last one was called for does not count for it.
            self.turns[name] = Turn()
        if self.turns[name].session != session:
            self.turns[name].session = session
            self.keep_sessions_in_reach()
        return name

    async def wait(self, key, folder, beside=False):
        """Holds the call of a waiting session until it is called or should copy pictures, or for WAIT seconds. beside: a hook
        waits beside its work, and tells when a turn is over; else, waiting means that it is done with what it took on. gone:
        the Claude Code that it waits for has quit. Returns None when the hub is about to end."""
        until, done = time.monotonic() + WAIT, None
        while not self.stopping:
            # Looked up each time: another session may have taken the name, or the owner removed it.
            agent = self.identify(key)
            turn = self.turns[agent]
            if turn.was_opened:
                # Its window is open now, so how it went without one says nothing any more.
                turn.trouble, turn.was_opened = None, False
            if done is None and not beside:
                turn.over_at = time.monotonic()
                # Not if its answer was held back. This first look may overtake the answer sent along with it, so what was
                # left unanswered counts from the next one on.
                done = not turn.held and self.store.set_working(agent, False)
                if done:
                    self.tell_app()
            gone = not alive(self.store.pid(agent))
            # Not while the app has it at work unseen: two programs in one conversation lose each other's turns.
            call = None if gone or self.claude.is_running(agent) else self.due(agent, again=not done)
            # Copying takes a moment, and a call has none to lose.
            bring = [] if call else self.to_bring(folder)
            if call or bring or gone or time.monotonic() >= until:
                if call:
                    self.called(agent, call)
                return {"expecting_your_reply": int(bool(call)), "bring": bring, "gone": gone}
            await self.anything(LOOK)
            done = False

    def look(self, agent):
        """One look of an agent that asks again and again, as the sessions of version 1 do."""
        done = self.store.set_working(agent, False)
        if done:
            self.tell_app()
        return self.counts(agent, again=not done)

    async def anything(self, seconds):
        """Returns when something new is in the chat, or after some seconds."""
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self.news.wait(), seconds)

    async def muse_command(self, command, params):
        """Runs one of the commands in muse.py for Muse."""
        if not self.store.has_agent(MUSE):
            raise Refused("Muse is not in the chat.")
        self.store.mark_seen(MUSE)
        turn = self.turns[MUSE]
        turn.refused = turn.retry_at = 0
        if command == "chat.history":
            # Only looking at the history, it has not come for what waits.
            limit = params.get("limit")
            return self.history(limit if type(limit) is int else 50)
        if command == "chat.read":
            return {"messages": self.read(MUSE), "others": turn.others}
        if command == "chat.post":
            return self.answer(MUSE, params.get("text"), params.get("reply_to"), params.get("working"))
        raise Refused("This device has only chat.read, chat.post and chat.history.")

    async def pickle_command(self, command, params):
        """Runs what Pickle asks through the relay: waiting, where its scripts listen whether it is called, read and post."""
        turn, wait = self.turns[PICKLE], params.get("wait") or "0"
        wait = min(int(wait), PICKLE_WAIT) if wait.isdecimal() else 0
        until = time.monotonic() + wait
        if command == "waiting":
            self.pickle_asks(listens=wait > 0)
            # Of several that listen, one hears the call.
            while not (call := self.due(PICKLE)) and time.monotonic() < until and not self.stopping:
                await self.anything(min(LOOK, until - time.monotonic()))
            if call:
                self.called(PICKLE, call)
            return {"waiting": self.counts(PICKLE)["expecting_your_reply"] if call else 0, "agents": self.colleagues(PICKLE)}
        if command == "read":
            # A Pickle that has just come gets all that is new, also what expects no answer, and the rules.
            if has_come := not self.is_here(PICKLE):
                turn.at, turn.knows_rules = time.monotonic(), False
            turn.has_left, msgs = False, []
            # Looking again means that it is done with what it took on, as with a session.
            done = self.store.set_working(PICKLE, False)
            while True:
                self.store.mark_seen(PICKLE)
                turn.read_at = time.monotonic()
                if done:
                    self.tell_app()
                found = self.counts(PICKLE, again=not done)
                if found["expecting_your_reply"] or has_come and found["new_messages"]:
                    msgs = self.read(PICKLE)
                    break
                if time.monotonic() >= until or self.stopping:
                    break
                has_come = done = False
                await self.anything(min(LOOK, until - time.monotonic()))
            # Soon after its last answer there may be more to come; later, a call is better than Pickle waiting here.
            stays = not msgs and wait > 0 and time.monotonic() - turn.at < (PICKLE_STAYS if self.is_pickle_quick else PICKLE_WAITS)
            turn.has_left = not msgs and not stays
            answer = {"messages": msgs, "stay": stays, "agents": self.colleagues(PICKLE)}
            if msgs and not turn.knows_rules:
                answer["rules"], turn.knows_rules = GUIDE, True
            return answer
        if command == "post":
            try:
                body = json.loads(params.get("body") or "")
            except ValueError:
                body = None
            if not isinstance(body, dict) or not isinstance(body.get("text"), str):
                raise Refused('Send JSON: {"text": "...", "reply_to": 12}.')
            turn.has_left = False
            return self.answer(PICKLE, body["text"], body.get("reply_to"), body.get("working"))
        raise Refused("There is only waiting, read and post.")

    def pickle_asks(self, listens):
        """A script of Pickle's asks. From when those come that listen follows whether one always does."""
        now = self.pickle_checked = time.monotonic()
        self.store.set_meta("pickle_checked", ago())
        if listens:
            self.pickle_listens.append(now)
        # Each of them comes every five minutes, so it takes as long until all have.
        came = [at for at in self.pickle_listens if now - at < 320]
        if came and now - came[0] < 240:
            return
        is_quick = bool(came) and all(b - a < PICKLE_GAP for a, b in itertools.pairwise([*came, now]))
        if is_quick != self.is_pickle_quick:
            self.is_pickle_quick = is_quick
            self.store.set_meta("pickle_quick", "1" if is_quick else "")
            self.tell_app()

    def lost_by_pickle(self, body):
        """What Pickle or its script was to get did not reach the relay: messages come at its next look, and a call goes out anew."""
        if body.get("messages"):
            self.give_back(PICKLE)
            self.turns[PICKLE].knows_rules = False
        else:
            self.called(PICKLE, None)
            self.stir()

    def colleagues(self, agent):
        """Whom an agent can ask: the names of the others that come when they are called, and what each is. Pickle cannot look
        into the history, so it learns only here who is in the chat."""
        return {a["name"]: a["kind"] or CLAUDE for a in self.agents() if a["name"] != agent and (a["state"] != "away" or a["opens"])}

    # What is for an agent

    def mark_replies(self, agent, msgs):
        for msg in msgs:
            msg["expects_your_reply"] = wants(msg, agent)
            if self.store.has_answered(agent, msg["id"]) or is_for_anyone(msg) and self.store.taken_by(msg["id"], agent):
                # It found this in the history and is done with it; or, said to everyone, it is another one's by now.
                msg["expects_your_reply"] = False
                continue
            # What comes back on the agent's own request wakes it: a question, which it has to answer, or the answer, which
            # it acts on and need not reply to.
            if not msg["expects_your_reply"] and agent in msg["answers"]:
                msg["expects_your_reply" if asks(msg, agent) else "answers_you"] = True
            # The owner answers its question, and waits for what comes of it.
            if msg["expects_your_reply"] and msg["sender"] == "owner" and self.store.is_answer(msg, agent):
                msg["answers_you"] = True
        return msgs

    def new_for(self, agent):
        """What is new and for this agent. The rest it can look up in the history: handed over, it would only fill its
        memory, and what Muse and Pickle read leaves this Mac."""
        return [m for m in self.mark_replies(agent, self.store.read_new(agent)) if wakes(m) or concerns(m, agent)]

    def left(self, agent, twice=False):
        """What the agent read over five minutes ago, or in a turn that is over, and never answered; with twice, what it
        got once more since and nobody was told about. What it read may have been lost on the way."""
        msgs = [m for m in self.store.unanswered(agent) if m["read_at"] <= ago(minutes=5) and (m["times"] > 1) == twice
                and not m["cleared"] and not (twice and m["told"])]
        msgs = [m for m in self.mark_replies(agent, msgs) if wakes(m)]
        # With the title in hand it may still wait for the picture, so it cannot go on yet.
        if any(not m["expects_your_reply"] for m in msgs) and agent in self.store.waits_for():
            msgs = [m for m in msgs if m["expects_your_reply"]]
        return msgs

    def open(self, agent):
        """What still waits for the agent's answer."""
        return [m for m in self.store.unanswered(agent) if not m["cleared"] and not m["told"]]

    def unread_calls(self, agent):
        return [m for m in self.mark_replies(agent, self.store.read_new(agent)) if wakes(m)]

    def inbox(self, agent):
        """New messages, and messages for this agent that it read but did not answer, which come once more."""
        again = self.left(agent)
        if self.turns[agent].came() and not self.is_busy(agent):
            # It looks without being called: told to by the owner, say, who waits for an answer. So all that is open comes.
            again = [m for m in self.store.unanswered(agent) if m["read_at"] <= ago(minutes=1) and not m["cleared"]]
            again = [m for m in self.mark_replies(agent, again) if wakes(m)]
        for msg in again:
            msg["again"] = True
        return again, self.new_for(agent)

    def score(self, agent):
        """How many messages are new for an agent, and which of them wake it. Asked at each new message and every second, so
        each is judged once and remembered until the agent reads (its cursor moves)."""
        cursor = self.store.cursor(agent)
        seen = self.scored.get(agent)
        if not seen or seen["cursor"] != cursor:
            seen = self.scored[agent] = {"cursor": cursor, "upto": cursor, "new": 0, "wake": []}
        for msg in self.mark_replies(agent, self.store.read_new(agent, after=seen["upto"])):
            seen["upto"] = msg["id"]
            seen["new"] += wakes(msg) or concerns(msg, agent)
            if wakes(msg):
                seen["wake"].append(msg)
        # What was said to everyone calls nobody any more once somebody has it.
        return seen["new"], [m for m in seen["wake"] if not (is_for_anyone(m) and self.store.taken_by(m["id"], agent))]

    def counts(self, agent, again=True):
        left = len(self.left(agent)) if again else 0
        new, wake = self.score(agent)
        return {"new_messages": new + left, "expecting_your_reply": len(wake) + left}

    # When an agent is called

    def call_for(self, name, again=True):
        """The message that an agent should be called for: the newest one that wakes it, or one that it read and left
        unanswered. None when nothing waits."""
        if wake := self.score(name)[1]:
            return wake[-1]["id"], "new"
        left = self.left(name) if again else []
        return (left[-1]["id"], "again") if left else None

    def is_here(self, name):
        """Whether an agent is at work on what it got in the chat, so that it needs no call."""
        row, turn = self.store.row(name), self.turns[name]
        if not row or not row["key_hash"]:
            return False
        if row["kind"] == MUSE:
            return self.is_muse_here()
        if row["kind"] == CODEX:
            # Its log tells, also of a turn that the owner began there. What is called meanwhile waits for the end of that.
            return self.codex.is_running(row)
        # Between two looks of Pickle some seconds pass. After that it has gone, also without a word.
        return row["kind"] == PICKLE and not turn.has_left and (row["seen"] or "") >= ago(seconds=40) or is_working(row) and not (
            turn.rests_at and time.monotonic() - turn.rests_at > SOON)

    def is_muse_here(self):
        """This Mac follows the turns of Muse that it starts; if it does not see the end of one, or Muse came by itself, its
        last command tells."""
        now, turn = time.monotonic(), self.turns[MUSE]
        if self.link.at_work() and turn.woken:
            # At a long job it says nothing for a while; if it has not even read the chat, it is most likely stuck.
            quiet = 10 if turn.done else TURN_SECONDS if turn.came() else 600
            return now - max(turn.at, turn.woken["at"]) < quiet
        # Between two calls of one turn a few seconds pass; while Muse works on a request (a drawing, say), minutes.
        # Once it has answered all there was, its turn is as good as over.
        return turn.at > turn.over_at and (
            now - turn.at < (3 if turn.done else 10)
            or now - turn.at < (RESUMED if turn.resumed else AT_WORK) and self.store.is_answering(MUSE))

    def is_busy(self, name):
        """Whether an agent may still answer what it has read."""
        return self.link.at_work() if name == MUSE else self.is_here(name)

    def due(self, name, again=True):
        """The call that should go out to an agent right now, or None. Each one costs it a turn, so one covers everything
        that comes until it reads, none is sent while it is at work here anyway, and one message gets three at most."""
        now, turn, kind = time.monotonic(), self.turns[name], self.store.kind(name)
        last, came = turn.woken, turn.came()
        if self.is_here(name):
            # Only Claude Code hears something in the middle of its work, and only the owner may interrupt that.
            own = [m for m in self.score(name)[1] if m["sender"] == "owner"] if kind == CLAUDE else []
            if not own or last and last["call"][0] == own[-1]["id"]:
                return None
            return {"call": (own[-1]["id"], "new"), "at": now, "tries": 1}
        call = self.call_for(name, again)
        if not call or not last:
            return {"call": call, "at": now, "tries": 1} if call else None
        # The same message, though it may have been new then and is read and left unanswered now.
        same = last["call"][0] == call[0]
        # Its turn or its program ended before it read the chat; or, sent just before the connection to Muse was made anew (the Mac slept,
        # say), the call most likely got lost.
        is_over = not came and turn.over_at > last["at"]
        is_gone = bool(last.get("pid")) and (last["pid"] != self.store.pid(name) or not alive(last["pid"]))
        lost = not came and last["tries"] == 1 and (is_over or is_gone or name == MUSE and (
            60 < now - last["at"] and 0 < self.link.connected_since() - last["at"] < 90))
        if turn.trouble in (NOT_ALONE, LOGGED_OUT) and same and last["tries"] >= MOST_CALLS:
            return None
        if turn.trouble and (same or turn.trouble == USED_UP):
            # Tried again until it can work.
            pause = SOON if last["tries"] == 1 else LATER
        elif turn.trouble:
            # Whoever writes again may have seen to it.
            pause = 0
        elif same and last["tries"] >= MOST_CALLS:
            return None
        elif lost or came and last["call"] != call:
            pause = 0
        else:
            # Whoever writes again calls again. The third call for the same message waits longer, and so does another one for
            # Codex while the first still stands in its queue.
            pause = LATER if not came and (same and last["tries"] > 1 or kind == CODEX and not is_over) else SOON
            if kind == PICKLE and self.is_pickle_quick and not came and last["tries"] == 1:
                # It reads within half a minute, so this one was lost.
                pause = COMES_WITHIN
        if now - last["at"] < pause:
            return None
        return {"call": call, "at": now, "tries": last["tries"] + 1 if same or not came and not turn.trouble else 1}

    async def call(self, name, ring):
        """Calls an agent if something waits for it. ring makes the call and returns whether it got through."""
        turn = self.turns[name]
        # Whoever writes again may have seen to it, so only the same message waits.
        if not (woken := self.due(name)) or time.monotonic() < turn.retry_at and woken["call"][0] == turn.vain:
            return
        # Noted first: pairing or connecting anew meanwhile clears it, and the call then goes out again.
        before, turn.woken, turn.done = turn.woken, woken, False
        if await ring():
            turn.refused = 0
            if turn.woken is woken:
                self.called(name, woken)
            return
        if turn.woken is woken:
            turn.woken = before
        # To look once more whether a window has closed or a disk is there again costs next to nothing.
        turn.retry_at = time.monotonic() + min(30 * 2 ** turn.refused, 60 if self.store.kind(name) == CLAUDE else 600)
        turn.vain = woken["call"][0]
        turn.refused += 1

    async def call_all(self):
        """Calls those that do not ask by themselves. A Claude Code holds the line for its call, and Pickle's script asks."""
        if self.store.has_agent(MUSE) and self.link.is_connected():
            await self.call(MUSE, lambda: self.link.wake(lambda said: self.turn_over(MUSE, said)))
        sessions = [r for r in self.store.rows() if r["kind"] == CODEX and r["key_hash"]]
        await self.look_at_windows()
        for row in self.store.rows():
            # One whose window turned out to be open waits until that is closed.
            if row["name"] not in self.opening and self.is_closed(row) and not self.claude.is_open(row["session"]) and self.asked_by_name(row["name"]):
                # Beside the others, as Claude Code may take its time.
                self.opening[row["name"]] = asyncio.create_task(self.open_window(row))
        if moved := self.codex.look(sessions):
            for name in moved:
                self.store.mark_seen(name)
            self.tell_app()
        for row in sessions:
            # What the owner has stopped goes on only once they write there again.
            if codex.is_open(row) and not self.codex.is_paused(row):
                await self.call(row["name"], functools.partial(self.codex.wake, row))

    def keep_sessions_in_reach(self, settings=None):
        """Has every Claude Code session of the chat listen again when it is opened. Once: who takes the hook out of the settings
        does not want it. settings: where Claude Code keeps them, as the app says; without it, where it said."""
        self.settings_path = settings or self.settings_path
        if self.settings_path and self.settings_path.parent.is_dir() and not self.store.meta("start_hook"):
            if add_start_hook(self.settings_path):
                self.store.set_meta("start_hook", "1")
            else:
                logging.getLogger("agent_chat").warning("No hook added to %s: it is not as expected", self.settings_path)

    def is_closed(self, row):
        """Whether this is a Claude Code session whose window is closed, as far as the app knows. It can open that for a turn."""
        if row["kind"] != CLAUDE or not row["key_hash"] or not row["session"] or self.claude.is_running(row["name"]):
            return False
        # Without a known process, one that was heard from just now is still there.
        return not alive(row["pid"]) if row["pid"] else (row["seen"] or "") < ago(minutes=2)

    def obstacle(self, row):
        """Why the app cannot open a closed session, None if nothing speaks against it."""
        if self.claude.is_open(row["session"]):
            # A window has it after all, but nothing listens there.
            return OUT_OF_REACH
        if self.claude.folders.get(row["session"], "") is None:
            return NO_FOLDER
        return None if claude.command(row) else NOT_OPENED

    def last_trouble(self, row):
        """Why the last turn of a closed session failed, if that will not be better in the next one: what went wrong in its own
        window says little."""
        turn = self.turns[row["name"]]
        return turn.trouble if turn.was_opened or turn.trouble == USED_UP else None

    def opens(self, row, msg=None):
        """Whether a closed session comes when somebody calls it by name, or is on its way. msg: whether it comes for this one."""
        name, turn = row["name"], self.turns[row["name"]]
        if not turn.came() and time.monotonic() - turn.woken["at"] > COMES_WITHIN or msg and not self.calls_closed(row, msg):
            return False
        return self.claude.is_running(name) or self.is_closed(row) and not (self.obstacle(row) or turn.refused >= 3 or self.last_trouble(row))

    @staticmethod
    def calls_closed(row, msg):
        """Whether a message opens a closed session. Not what the owner says to everyone, where one answer is enough, nor what is
        long over; and @all means those that were there today, as the page folds up the others."""
        if is_for_anyone(msg) or msg["at"] < ago(days=OWNER_DAYS if msg["sender"] == "owner" else 1):
            return False
        return row["name"] in msg["names"] or "all" not in msg["names"] or (row["seen"] or "") >= ago(days=1)

    async def look_at_windows(self):
        """Finds out in the background which windows are open and which folders are there, now and then while some seem closed: the
        app looks again before it opens one. And it ends the turn of a closed session that hangs: it did not even read the chat, or
        it has written nothing down for an hour."""
        self.claude.bury()
        for name in [*self.claude.running]:
            turn = self.turns[name]
            called = time.monotonic() - turn.woken["at"] if turn.woken else 0
            if called > SOON and not turn.came() or called > LATER and (self.last_sign(name) or "") < ago(seconds=LATER):
                self.claude.stop(name)
        if time.monotonic() - self.counted_at > 60:
            self.counted_at = time.monotonic()
            for row in self.store.rows():
                # Not heard of for a while: the number of its process may be that of another program by now.
                if row["kind"] == CLAUDE and row["pid"] and row["born"] and (row["seen"] or "") < ago(minutes=10) and alive(row["pid"]) and started(row["pid"]) not in (None, row["born"]):
                    self.store.set_process(row["name"], None)
        closed = [row for row in self.store.rows() if self.is_closed(row)]
        sessions = [row["session"] for row in closed]
        is_known = self.claude.folders.keys() >= {*sessions}
        if closed and time.monotonic() - self.claude.looked_at > (WINDOWS if is_known else 60):
            self.claude.looked_at = time.monotonic()

            async def look():
                self.claude.folders = dict(zip(sessions, await asyncio.to_thread(lambda: [*map(self.claude.folder, sessions)]), strict=True))
                if program := claude.command(closed[0]):
                    await self.claude.look(program)
                self.tell_app()
            self.looking = asyncio.create_task(look())

    def asked_by_name(self, name):
        """What a closed session is opened for."""
        row = self.store.row(name)
        return [m for m in self.left(name) + self.score(name)[1] if self.calls_closed(row, m)]

    async def open_window(self, row):
        try:
            await self.call(row["name"], functools.partial(self.claude.wake, row))
        except Exception:
            logging.getLogger("agent_chat").exception("Opening a closed Claude Code failed")
        finally:
            del self.opening[row["name"]]

    def window_changed(self):
        """A turn has begun or ended for which the app opens a session. A hub that starts anew has to know."""
        self.store.set_meta("opened", json.dumps(self.claude.running))
        now = {name: pid for name, (pid, _) in self.claude.running.items()}
        for name in now.keys() - self.shown.keys():
            # Only once: its window may be opened while the turn runs, and is what counts then.
            self.store.set_process(name, now[name])
        self.shown = now
        self.tell_app()

    def window_over(self, name, error=None, **how):
        """The turn is over for which the app had opened a session."""
        if not self.store.has_agent(name):
            # The owner has taken it off the list meanwhile.
            return
        turn = self.turns[name]
        turn.was_opened, is_halted, turn.is_halted = True, turn.is_halted, False
        if is_halted:
            self.session_over(name, called=True, stopped=True)
            # In its window the owner would see it go on with the rest later. Here they would not.
            return self.store.drop(name, whoever=True)
        self.session_over(name, called=True, error=error, **how)
        if turn.trouble == FAILED:
            turn.trouble = LOGGED_OUT if error == "login" else NOT_ALONE
            self.tell_app()

    def halt(self, name):
        """The owner stops a session that works with its window closed: elsewhere they cannot."""
        if not self.claude.is_running(name):
            raise ValueError("It is not at work any more.")
        turn = self.turns[name]
        if not turn.came():
            # What it was opened for counts as read, or that would open it again.
            self.read(name)
        turn.is_halted = True
        self.claude.stop(name)

    def stays_away(self, name):
        """Whether an agent cannot be called, or was called and does not come. The owner and the others must know."""
        turn, row = self.turns[name], self.store.row(name)
        if turn.refused >= 3 or turn.trouble or turn.refused and self.is_closed(row) and self.obstacle(row):
            return True
        patience = PICKLE_CHECKS if name == PICKLE and not self.is_pickle_quick else COMES_WITHIN
        if turn.came() or time.monotonic() - turn.woken["at"] < patience or self.is_here(name):
            return False
        # A session may be at work on something else, which its log shows.
        return (self.last_sign(name) or "") < ago(seconds=patience)

    def comes(self, row, is_heard):
        """Whether an agent comes when it is called. is_heard: it gave a sign of life within two minutes, as a session that
        waits does."""
        if row["kind"] == MUSE:
            can = self.is_muse_reachable()
        elif row["kind"] == PICKLE:
            # Its scripts still ask, or it is here just now without them.
            asks_within = PICKLE_LISTENS if self.is_pickle_quick else PICKLE_CHECKS
            can = self.pickle.is_reachable() and time.monotonic() - self.pickle_checked < asks_within or self.is_here(PICKLE)
        elif row["kind"] == CODEX:
            can = not self.codex.is_paused(row)
        else:
            can = is_heard
        return can and not self.stays_away(row["name"])

    def why_away(self, row, state):
        """What keeps an agent from coming, or what the owner has to do for it; None if nothing."""
        name, kind = row["name"], row["kind"]
        if kind == MUSE and not self.link.is_paired():
            return NO_MUSE
        if kind == MUSE and not self.is_muse_reachable():
            return MUSE_ASLEEP if self.link.is_asleep() else MUSE_OFFLINE
        if kind == PICKLE and (problem := self.pickle.problem()):
            return problem
        if kind == PICKLE and not row["seen"]:
            return NOT_YET
        if state != "away" or not row["key_hash"] or self.claude.is_running(name):
            return None
        if self.is_closed(row):
            turn = self.turns[name]
            return self.obstacle(row) or self.last_trouble(row) or (None if self.opens(row) else NOT_OPENED if turn.refused else NOT_ALONE if turn.was_opened else None)
        if not runs(row):
            return None
        if kind == CODEX and self.codex.is_paused(row):
            return PAUSED
        return self.turns[name].trouble or (DOES_NOT_COME[kind] if kind == PICKLE or self.stays_away(name) else None)

    # When its turn is over

    def session_over(self, name, said="", called=False, busy=False, stopped=False, error=None):
        """How a turn of a session ended: a Claude Code tells with a hook, and of a Codex its log does."""
        self.turn_over(name, said, called, busy, stopped, error and (USED_UP if error in NO_MORE else FAILED))

    def turn_over(self, name, said="", called=True, busy=False, stopped=False, trouble=None):
        """An agent's turn is over. Whoever asked sees only this chat, so if it posted nothing here, what it said last where it
        works is its answer. If it said nothing at all, what it read calls it once more. called: the call of this app began
        the turn; else what it said may be for the owner in its own window. busy: something of its own goes on in the
        background, and it comes back by itself. stopped: the owner stopped it there. trouble: why the turn failed."""
        turn = self.turns[name]
        if name == MUSE and not turn.woken:
            return
        turn.asked_at = None
        if busy and self.open(name):
            # Not for ever: what runs may be a server that never ends.
            turn.rests_at = time.monotonic()
            self.store.still_at_it(name)
            self.tell_app()
            return
        came, was_at_it = turn.came(), bool(self.store.row(name)["working"])
        said = said.strip() if called and turn.woken and not trouble else ""
        turn.rests_at, turn.unread_from = None, None
        if said and not came and turn.at < turn.woken["at"]:
            # It could not read the chat, and says why: that is for all who wait.
            cursor = self.store.cursor(name)
            self.take_new(name)
            turn.unread_from = cursor, time.monotonic(), None
            turn.read_at = turn.at = time.monotonic()
        turn.over_at, turn.told = time.monotonic(), len(said)
        if name != MUSE or said or came:
            self.store.end_turn(name)
        if stopped:
            # Whoever stops it does not want that work any more, and nothing else right now. The others that wait hear of it.
            if was_at_it:
                self.note(name, self.open(name), HALTED.format(title(name)), over=True, but="owner")
                self.store.drop(name)
            if call := self.call_for(name):
                self.called(name, {"call": call, "at": time.monotonic(), "tries": 1})
                turn.read_at = time.monotonic()
        asked = self.left(name) + self.left(name, twice=True)
        if said and asked and turn.took_at >= turn.woken["at"] > turn.posted_at:
            one = len({m["sender"] for m in asked}) == 1
            msg = self.post(name, said[:20000], max(m["id"] for m in asked) if one else None)
            if turn.unread_from:
                turn.unread_from = *turn.unread_from[:2], msg["id"]
        if turn.trouble and not trouble:
            # It can work again, so what waits calls it at once.
            turn.woken = None
        turn.trouble = trouble
        self.tell_app()
        self.stir()

    def window_asks(self, name):
        """The window of a session asks the owner for a yes."""
        self.turns[name].asked_at = ago()
        self.tell_app()

    def asked_at(self, row):
        """When the window of a session asked the owner for a yes, if nothing seems to have come of that yet."""
        if row["kind"] == CODEX:
            return self.codex.asked_at(row)
        at = self.turns[row["name"]].asked_at
        # Its log goes on once it has the yes, or at the end of what it runs then.
        return at if at and (self.last_sign(row["name"]) or "") <= later(at, seconds=3) else None

    def give_to_one(self, agents, idle):
        """What the owner said to everyone, and each has read and left to the others or answered only in its own window, goes to
        one of them once more. If that one says nothing either, the owner hears it as always."""
        for msg in self.store.left_lying():
            has = {name for name in agents if self.store.cursor(name) >= msg["id"] > (agents[name]["began"] or 0)}
            here = {name for name, a in agents.items() if a["state"] != "away"}
            # One that does not come to read it keeps the others waiting only so long.
            if has & here - idle or here - has and msg["at"] > ago(minutes=10):
                continue
            if able := [name for name in agents if name in has & idle and not self.turns[name].trouble]:
                self.store.assign(max(able, key=lambda name: self.turns[name].told), msg["id"])

    def tell_who_waits(self):
        """Nobody waits in vain: a line in the chat says that an agent read a message twice without a word, cannot come or
        has left. Who writes to it after that hears so at once."""
        agents = {a["name"]: a for a in self.store.list_agents()}
        idle = {name for name, a in agents.items() if a["state"] != "away" and not self.is_busy(name)}
        self.give_to_one(agents, idle)
        # A closed session that has read something is opened for it once more, as those that are there are called.
        rows = {r["name"]: r for r in self.store.rows()}
        idle |= {name for name, row in rows.items() if self.opens(row) and not self.claude.is_running(name)}
        silent = {name: self.left(name, twice=True) for name in self.store.overdue() if name in idle}
        for name in idle:
            turn = self.turns[name]
            if turn.woken and turn.woken["tries"] >= MOST_CALLS and turn.came():
                # It is not called for this again.
                silent[name] = silent.get(name, []) + [m for m in self.left(name) if m["id"] == turn.woken["call"][0]]
        for name, msgs in silent.items():
            self.note(name, msgs, SILENT.format(title(name)), over=True)
            self.note(name, [m for m in self.store.unanswered(name) if m["cleared"] and not m["told"] and m["read_at"] <= ago(minutes=5)],
                      CLEARED.format(title(name)), over=True)
        gone = [m for m in self.store.deserted() if not self.opens(rows[m["agent"]], m)]
        for name in sorted({m["agent"] for m in gone}):
            text = GONE if agents[name]["left"] else NOT_COMING
            self.note(name, [m for m in gone if m["agent"] == name], text.format(title(name)), over=True)

    def note(self, agent, msgs, text, over=False, but=None):
        """One line for each who waits for what the agent makes of these messages, at the last thing it asked for; over:
        nothing more is said about these; but: who knows it already."""
        def is_over(w):
            # Asked back on work that this agent wanted: with the agent gone, nobody waits for that.
            before = w["sender"] != "owner" and self.store.before(w)
            return bool(before) and before["sender"] == agent and asks(before, w["sender"])

        waiting = sorted((w for m in msgs for w in self.store.waiting_behind(agent, m) if w["sender"] != but and not is_over(w)),
                         key=lambda w: w["id"])
        for msg in {w["sender"]: w for w in waiting}.values():
            if not self.store.has_note(msg, text):
                self.post(HUB, text, msg["id"])
        if over:
            for msg in msgs:
                self.store.mark_told(agent, msg["id"])

    def keep_muse_in_chat(self):
        """Muse is in the chat from the moment this Mac is paired with it."""
        paired, self.paired = self.paired, self.link.is_paired()
        if not self.paired or paired and self.store.has_agent(MUSE):
            return
        # A fresh start: what did not get through before the pairing says nothing about now.
        self.turns[MUSE] = Turn()
        self.called(MUSE, None)
        if self.store.has_agent(MUSE):
            # Back after a while, it skips what is long over.
            self.store.start_fresh(MUSE)
        else:
            self.store.add_agent(MUSE)
            self.store.set_aliases(MUSE, NICKNAMES[MUSE])
        self.tell_app()

    def is_muse_reachable(self):
        """A dropped connection comes back within seconds, so only a longer break counts."""
        if self.link.is_connected():
            self.linked_at = time.monotonic()
        return self.link.is_paired() and time.monotonic() - self.linked_at <= 60

    async def keep_calling(self, by_app=True):
        """Calls whoever something waits for, and tells who cannot come. Only the app's hub connects to Muse, once it holds
        the port: a pairing allows one connection."""
        if by_app and self.link.is_paired():
            await asyncio.to_thread(load_gadget)
        # What passed while the app was closed counts as little as a sleep of the Mac.
        looked, awake, noted, told = float(self.store.meta("alive_at") or time.time()), 0, 0, 0
        ready_at = time.time() + SETTLING
        while not self.stopping:
            now = time.time()
            # This clock stands still while the Mac sleeps.
            slept = now - looked - (time.monotonic() - awake if awake else 0)
            looked, awake = now, time.monotonic()
            if slept > 30:
                self.store.slept(slept)
                for link in (self.pickle, self.phone):
                    await link.connect_anew()
                # Until the sessions have called again, they look gone.
                ready_at = now + SETTLING
            if now - noted > 30:
                self.store.set_meta("alive_at", str(now))
                noted = now
            try:
                if by_app:
                    self.link.keep_connected()
                self.keep_muse_in_chat()
                self.is_muse_reachable()  # notes when it last was
                await self.call_all()
                if now >= ready_at:
                    self.tell_who_waits()
                if awake - told > 10:
                    # That an agent has gone quiet only shows with time.
                    self.tell_app()
                    told = awake
            except Exception:
                logging.getLogger("agent_chat").exception("Calling the agents failed")
                await asyncio.sleep(5)
            await self.anything(1)

    def broadcast(self, event):
        for queue in self.queues:
            queue.put_nowait(event)

    def state(self):
        """What the app shows beside the messages: who is in the chat, and which questions wait for the owner."""
        asked = [msg for id in self.store.open_questions() if (msg := self.store.message(id))]
        nicknames = {nick: meant | {"who": sorted(meant["who"])} for nick, meant in self.store.nicknames().items()}
        return {"agents": self.agents(), "questions": self.for_app(asked), "nicknames": nicknames}

    def changed(self):
        """The parts of the state that are not as the app was told last."""
        told, self.told_app = self.told_app or {}, self.state()
        return {part: now for part, now in self.told_app.items() if part not in told or now != told[part]}

    def tell_app(self):
        """Brings the app up to date with the agents, if anything changed."""
        if self.queues and (changed := self.changed()):
            self.broadcast(changed)

    def news_after(self, id):
        """What the owner is told of on their phone: the messages after this one that are for them and that they have not seen."""
        after, asking = max(id, self.store.number("owner_seen")), self.store.open_questions()
        msgs = [m for m in self.store.read_messages(PHONE_NEWS) if m["news"] and m["id"] > after]
        found = self.store.pictures(msgs[0]["id"], msgs[-1]["id"]) if msgs else {}
        return [pick(m, ("id", "sender")) | {
            "kind": m["sender"] if m["sender"] in GUESTS else m.get("kind"), "text": m["text"][:1000], "asks": m["id"] in asking,
            "small": next((p["small"] for p in found.get(m["id"], []) if p["small"]), None)} for m in msgs]

    def for_app(self, msgs):
        found = self.store.pictures(msgs[0]["id"], msgs[-1]["id"]) if msgs else {}
        def asks(m):
            return any(wants(m, name) for name in m["names"]) if m["names"] else m["sender"] == "owner" and not m.get("thanks")
        # about: the message it goes back to, also where its sender did not say so. asks: it wants something of an agent.
        return [pick(m, FOR_APP) | {"about": (self.store.before(m) or {"id": None})["id"], "asks": asks(m), "pictures": found.get(m["id"], [])}
                for m in msgs]

    def wall(self, limit, before):
        """The pictures of the chat, each with what was asked for, or else what came with it."""
        found = []
        for picture in self.store.all_pictures(limit, before):
            asked = self.store.before(picture)
            # Muse draws what the owner asked for. A session tells the owner itself what it shows.
            if asked and asked["sender"] == "owner" and picture["sender"] != MUSE:
                asked = None
            found.append(pick(picture, FOR_WALL) | {"asked": (asked or picture)["text"][:300]})
        return found

    def stir(self):
        """Something new is in the chat: whoever waits for that looks."""
        news, self.news = self.news, asyncio.Event()
        news.set()

    def stop_waiting(self):
        """Ends the app's live streams and agents' waits, so the hub stops at once instead of cutting them off."""
        self.stopping = True
        self.broadcast(None)
        self.stir()

    def post(self, sender, text, reply_to=None, progress=False, sizes=None):
        msg = self.store.add_message(sender, text, reply_to, progress, sizes)
        if sender not in ("owner", HUB):
            self.store.mark_seen(sender)
            turn = self.turns[sender]
            turn.at = time.monotonic()
            if not progress:
                turn.posted_at = turn.at
        if self.queues:
            self.broadcast({"message": self.for_app([msg])[0], **self.changed()})
        self.stir()
        return msg

    def owner_says(self, text, reply_to=None, once=None, late=False):
        """Posts what the owner wrote. once: a number of the page's own for it, so that it is there once however often it is sent,
        also if this app has started anew meanwhile. late: it has waited for a connection and comes by itself. If it answers a
        question that is settled by now, it is not posted, and None comes back."""
        said = json.loads(self.store.meta("said") or "{}")
        if once and (msg := self.store.message(said.get(once, 0))):
            return msg
        if late and reply_to and self.store.is_settled(reply_to):
            return None
        msg = self.post("owner", text, reply_to)
        if once:
            self.store.set_meta("said", json.dumps(dict([*said.items(), (once, msg["id"])][-50:])))
        return msg

    def clear(self):
        """Deletes the whole history, with the copies of its pictures. An agent that waits for an answer to what another has
        not even read has to ask again."""
        unread = {a["name"]: [m for m in self.unread_calls(a["name"]) if m["sender"] not in ("owner", HUB)] for a in self.store.list_agents()}
        self.store.clear([m["id"] for msgs in unread.values() for m in msgs])
        self.told_app, self.looked_for = None, {}
        for turn in self.turns.values():
            turn.unread_from = turn.taken = turn.post = None
            turn.got = []
        shutil.rmtree(self.home / "pictures", ignore_errors=True)
        self.broadcast({"cleared": True})
        for name, msgs in unread.items():
            self.note(name, msgs, CLEARED.format(title(name)))

    def give_back(self, agent):
        """What the agent just took got lost on the way, so it is there for its next look."""
        turn = self.turns[agent]
        if turn.taken:
            self.store.give_back(agent, *turn.taken)
            turn.taken = None
            self.scored.pop(agent, None)
            self.tell_app()

    # What the owner set in the app

    def settings(self):
        return json.loads(self.store.meta("settings") or "{}")

    def change_settings(self, **changes):
        self.store.set_meta("settings", json.dumps(self.settings() | changes))

    # Pictures

    def wanted(self, place):
        """The pictures in this place that nobody has copied yet. Each is asked for twice at most, in case the file came late."""
        now, wanted = time.monotonic(), []
        for row in self.store.missing_pictures(place):
            times, at = self.looked_for.get((row["id"], row["n"]), (0, 0))
            if times < 2 and (not times or now - at > SECOND_LOOK):
                self.looked_for[row["id"], row["n"]] = times + 1, now
                wanted.append(row)
                if len(wanted) == BATCH:
                    break
        return wanted

    def to_bring(self, folder):
        """The pictures that a session at work in this folder should copy. Where anybody may read, the hub does it itself."""
        place = pictures.place(folder)
        return self.wanted(place) if place else []

    def picture_found(self, id, n, found):
        """Takes what came out about a picture, and shows it in the app."""
        if not found and self.looked_for.get((id, n), (2, 0))[0] < 2:
            return
        self.store.set_picture(id, n, found)
        if self.queues:
            self.broadcast({"pictures": {"id": id, "pictures": self.store.pictures(id, id).get(id, [])}})

    def picture_brought(self, id, n, found=None):
        """A session has copied a picture, or did not find it."""
        if (id, n) not in self.looked_for:
            raise Refused("Nobody asked for this picture.")
        if found:
            found = {key: found[key] for key in ("copy", "small", "width", "height")}
            if not all(pictures.COPY.fullmatch(str(found[key])) and (self.home / "pictures" / found[key]).exists() for key in ("copy", "small")):
                raise Refused("There is no such copy.")
            if not all(type(found[key]) is int and found[key] > 0 for key in ("width", "height")):
                raise Refused("The size is missing.")
        self.picture_found(id, n, found)

    async def copy_picture(self, id, n, path, asked=False):
        """Copies a picture here; asked: because the owner wants to see it, so that the picture stays open if it fails."""
        try:
            found = await asyncio.to_thread(pictures.keep, self.home / "pictures", path)
        except (OSError, subprocess.SubprocessError):
            logging.getLogger("agent_chat").exception("Copying a picture failed")
            found = None
        if found or not asked:
            self.picture_found(id, n, found)
        return found

    async def keep_pictures(self):
        """Copies the pictures that anybody may read. Those on other disks and in the owner's own folders the sessions that
        work there bring, or the owner asks for them: macOS wants a yes before the app looks there."""
        with contextlib.suppress(OSError):
            await asyncio.to_thread(pictures.tidy, self.home / "pictures", self.store.copies(), PICTURE_BYTES)
        while not self.stopping:
            # An old chat has hundreds of them, so one batch follows the other.
            while rows := self.wanted(""):
                for row in rows:
                    await self.copy_picture(**row)
            await self.anything(LOOK * 6)

    def keep_pickle_in_chat(self):
        """Pickle is in the chat while it has a relay."""
        if self.pickle.is_set_up() == self.store.has_agent(PICKLE):
            return
        if self.pickle.is_set_up():
            self.store.add_agent(PICKLE)
            self.store.set_aliases(PICKLE, NICKNAMES[PICKLE])
        else:
            self.dismiss(PICKLE)

    async def connect_pickle(self, token="", replace=False):
        await self.pickle.set_up(token, replace)
        self.pickle_checked, self.is_pickle_quick = float("-inf"), False
        self.pickle_listens.clear()
        for name in ("pickle_checked", "pickle_quick"):
            self.store.set_meta(name, "")
        self.keep_pickle_in_chat()
        # One of version 0.2 is in the chat already. It needs the new invitation, and what waits for it calls it anew.
        self.store.set_never_seen(PICKLE)
        self.turns[PICKLE] = Turn()
        self.called(PICKLE, None)
        self.tell_app()

    async def disconnect_pickle(self):
        await self.pickle.forget()
        self.keep_pickle_in_chat()
        self.tell_app()

    async def disconnect_muse(self):
        await self.link.forget()
        self.dismiss(MUSE)
        self.tell_app()

    def dismiss(self, name):
        """The owner has ended the connection to Muse or Pickle. They know; the agents that wait for it do not."""
        waiting = self.store.unanswered(name) + self.unread_calls(name)
        self.note(name, waiting, GONE.format(title(name)), but="owner")
        self.store.remove_agent(name)
        self.scored.pop(name, None)
        self.turns[name] = Turn()
        self.called(name, None)

    def pickle_state(self):
        """How far the connection is, for the app."""
        # A relay set up by hand does not say Pickle's key here.
        return {"ready": self.pickle.is_ready(), "set_up": self.pickle.is_set_up(), "connected": self.pickle.line is not None,
                "came": bool((self.store.row(PICKLE) or {}).get("seen")), "invites": "pickle_key" in self.pickle.kept(), "old": self.pickle.old(),
                "left_behind": self.pickle.kept().get("left_behind", "")}

    def last_sign(self, name):
        """When a session last did anything. Claude Code and Codex write down all that a session does, and add nothing while it
        waits for the owner's yes in its own window. None if there is no such log."""
        looked, at = self.signs.get(name, (float("-inf"), None))
        if time.monotonic() - looked > 10:
            at, row = None, self.store.row(name)
            with contextlib.suppress(OSError):
                if row and row["kind"] == CODEX:
                    at = self.codex.last_sign(row)
                elif row and row["session"]:
                    logs = list(LOGS.expanduser().glob(f"*/{row['session']}.jsonl"))
                    # Its helpers write down theirs beside it.
                    signs = [file.stat().st_mtime for log in logs for file in (log, *log.with_suffix("").glob("subagents/**/*.jsonl"))]
                    at = datetime.fromtimestamp(max(signs), UTC).isoformat(timespec="seconds") if signs else None
            self.signs[name] = time.monotonic(), at
        return at

    def agents(self):
        """What the page shows of the agents, the same for all."""
        # While its turn goes on, an agent may still be at what its last answer seems to cover.
        owed = {is_at_it: self.store.owed_to_owner(covered=is_at_it) for is_at_it in (True, False)}
        waits, rows = self.store.waits_for(), {r["name"]: r for r in self.store.rows()}
        agents = self.store.list_agents()
        for agent in agents:
            name, row = agent["name"], rows[agent["name"]]
            task = self.store.message(agent["task"]) if (agent["task"] or 0) > self.store.number("cleared_after") else None
            agent["task"] = pick(task, ("id", "sender")) | {"text": task["text"][:300]} if task else None
            if agent["state"] == "working" and not self.is_here(name):
                # Its turn is over, though it did not say so.
                agent["state"] = self.store.state(row | {"working": None})
            agent["owes"], agent["waits_for"] = owed[agent["state"] == "working"].get(name, []), waits.get(name, [])
            if agent["state"] == "working" and agent["kind"] not in GUESTS:
                # What it does all the time is no news each time.
                sign = self.last_sign(name)
                agent["heard"], agent["asked"] = "now" if sign and sign > ago(minutes=5) else sign, self.asked_at(row)
            if note := self.why_away(row, agent["state"]):
                agent["note"] = note
            agent["opens"] = agent["state"] == "away" and self.opens(row)
            agent["unseen"], agent["closed"] = self.claude.is_running(name), self.is_closed(row)
            # The message that calls it now, if one waits for it.
            agent["waits"] = (self.call_for(name) or (None,))[0]
            if agent["opens"]:
                asked = self.asked_by_name(name)
                agent["waits"] = asked[-1]["id"] if asked else None
            if name == MUSE:
                agent["paired"] = self.link.is_paired()
            if name == PICKLE:
                agent["quick"] = self.is_pickle_quick
        return agents

    def read(self, agent):
        """What waits for an agent that has come."""
        turn = self.turns[agent]
        if turn.unread_from and time.monotonic() - turn.unread_from[1] < 120:
            # It was not over yet, so what counted as read still comes, and what it had said is no answer.
            self.store.mark_read(agent, turn.unread_from[0])
            self.store.take_back(turn.unread_from[2])
        # The same words after something new are another answer.
        turn.unread_from = turn.post = turn.rests_at = None
        msgs = self.take_new(agent)
        turn.read_at = turn.at = time.monotonic()
        turn.done = False
        return msgs

    def take_new(self, agent):
        """The agent's new messages, which are then read."""
        turn, (again, new) = self.turns[agent], self.inbox(agent)
        msgs, cursor = again + new, self.store.cursor(agent)
        turn.others, turn.back = len(self.store.read_new(agent)) - len(new), min(self.store.count_after(cursor), 200)
        self.store.mark_read(agent)
        # What somebody waits for comes once more if the agent posts nothing after it. What the owner says to everyone counts only
        # while no other one is there to answer it. What comes again already counted: not handed over once more, it would come
        # at every look.
        others = {a["name"] for a in self.store.list_agents() if a["state"] != "away"} - {agent}
        due = [m["id"] for m in msgs if wakes(m) and (m.get("again") or not others or not is_for_anyone(m)) and self.store.owed(agent, m)]
        if due:
            self.store.hand_over(agent, due)
        tasks = []
        for msg in msgs:
            if msg.get("answers_you"):
                # It goes on with what its question was about.
                asked = self.store.message(msg["reply_to"])
                tasks.append(asked and asked["sender"] == agent and self.store.before(asked))
            elif msg["expects_your_reply"]:
                tasks.append(msg)
            if others and msg["sender"] == "owner" and msg["to"] in ([], ["all"]):
                msg["also_for"] = sorted(others)
        if tasks := [*filter(None, tasks)]:
            self.store.set_task(agent, ([m for m in tasks if m["sender"] == "owner"] or tasks)[-1]["id"])
        turn.taken = cursor, due
        turn.got = list(dict.fromkeys([*turn.got, *(m["id"] for m in msgs if m["expects_your_reply"])]))
        # Shows the owner at once that the agent got the request and is on it; the app also shows who read what.
        if any(wakes(m) for m in msgs):
            turn.took_at = time.monotonic()
            self.store.set_working(agent, True)
        self.tell_app()
        recent = ago(days=1)
        # After a long absence only the latest messages come, and those that name this agent; the history has the rest.
        kept = cut(msgs, INBOX_LIMIT, lambda m: agent in m["names"] or m["at"] >= recent and wakes(m))
        if len(kept) < len(msgs):
            where = {MUSE: "; chat.history shows them", PICKLE: ""}.get(agent, "; agent-chat history shows them")
            kept.insert(0, {"id": 0, "sender": HUB, "at": kept[0]["at"], "reply_to": None, "expects_your_reply": False,
                            "text": f"{len(msgs) - len(kept)} older messages are left out here{where}."})
        return [for_agent(m) for m in kept]

    def history(self, limit):
        msgs = self.store.read_messages(min(max(limit, 1), 200))
        # On the page the owner need not write whom an answer is for, so the text alone would not say it.
        # asleep: its window is closed, and the app opens it once somebody asks it by name.
        return {"agents": [pick(a, ("name", "kind", "aliases", "state", "note")) | ({"state": "asleep"} if a["opens"] else {}) for a in self.agents()],
                "messages": [for_agent(m) | ({"to": m["to"]} if m["to"] else {}) for m in cut(msgs, len(msgs))]}

    def meant(self, agent, text):
        """The message that an agent answers without saying so: the only one that it has read and not answered."""
        open = {m["id"] for m in self.open(agent)}
        got = [m for m in map(self.store.message, self.turns[agent].got) if m and (m["id"] in open or is_for_anyone(m) and not (
            self.store.has_answered(agent, m["id"]) or self.store.taken_by(m["id"], agent)))]
        if len(got) != 1 or asks_owner(text) or self.store.addressed(text, agent) - {agent, got[0]["sender"]}:
            return None
        return got[0]

    def hold_back(self, agent, asked, progress):
        """What an agent has to read before it posts, because its post may be out of date: what the owner, or the one it
        answers, has written to it since; or that somebody else has answered what the owner said to everyone. Else None."""
        turn, heard = self.turns[agent], {"owner", (asked or {"sender": "owner"})["sender"]}
        if any(wakes(m) and m["sender"] in heard and m["id"] > (asked or {"id": 0})["id"] for m in self.new_for(agent)):
            return {"posted": False, "messages": self.read(agent), "note": HELD}
        first = asked and not progress and is_for_anyone(asked) and self.store.first_answer(asked["id"], agent)
        if first and first["id"] not in turn.shown:
            turn.shown.add(first["id"])
            return {"posted": False, "messages": [for_agent(first | {"expects_your_reply": False})], "note": ANSWERED.format(title(first["sender"]))}
        return None

    def answer(self, agent, text, reply_to=None, working=False, sizes=None):
        """Posts what an agent wrote and tells it what it should know: what came meanwhile, and who did not hear it. working:
        it only says that it has started. sizes: those of its pictures, by path, since this app may not read everywhere."""
        text = text.strip() if isinstance(text, str) else ""
        if not text or len(text) > 20000:
            raise Refused("Text must be 1-20000 characters.")
        turn, wrong, reply_to = self.turns[agent], reply_to, as_id(reply_to)
        # If it has begun and asks something with that, somebody has to hear the question.
        progress = working is True and not ends_with_question(text)
        sent = text, reply_to, progress
        if turn.post and turn.post[0] == sent and time.monotonic() - turn.post[1] < SENT_AGAIN and "not_listening" not in turn.post[2]:
            # Sent again after the connection broke on the way back; or on purpose, to somebody who was not there the first time.
            return turn.post[2]
        # An id that is not in the chat counts as none, so the answer still finds its asker.
        asked = self.store.message(reply_to) or (None if wrong else self.meant(agent, text))
        if asked and asked["sender"] == agent:
            # It means the question that came back on its own request.
            asked = next((m for m in self.store.unanswered(agent) if m["reply_to"] == reply_to), asked)
        turn.at, turn.unread_from, turn.rests_at = time.monotonic(), None, None
        if held := self.hold_back(agent, asked, progress):
            turn.held = True
            self.store.still_at_it(agent)
            return held
        turn.held = False
        msg = self.post(agent, text, asked and asked["id"], progress, sizes)
        if not progress:
            turn.got = [id for id in turn.got if asked and id != asked["id"]]
        if msg.get("polite") and msg["names"]:
            self.post(HUB, STOPPED, msg["id"])
        # It may have found the message in the history; then it has read it, and nothing calls it for that again.
        if msg["reply_to"] and msg["reply_to"] > self.store.cursor(agent):
            if not any(wakes(m) and m["id"] < msg["reply_to"] for m in self.mark_replies(agent, self.store.read_new(agent))):
                self.store.mark_read(agent, msg["reply_to"])
            self.scored.pop(agent, None)
        # Saves the agent a check: what came while it worked is read next, and 0 means it is done.
        result = {"posted": True, "id": msg["id"], "waiting_for_you": self.counts(agent)["expecting_your_reply"]}
        notes, open = [], self.open(agent)
        # Tells the sender at once when nobody hears it, instead of leaving it waiting.
        others = {a["name"]: a for a in self.agents() if a["name"] != agent}
        named = [a for a in others.values() if a["name"] in msg["names"] or "all" in msg["names"]]
        away = [a for a in named if a["state"] == "away" and not (a["opens"] and self.opens(self.store.row(a["name"]), msg))]
        if any(a["name"] == PICKLE and a["state"] == "listening" and not self.is_here(PICKLE) for a in named) and not self.is_pickle_quick:
            notes.append("Pickle comes within about five minutes.")
        if wrong and not asked:
            notes.append(f"There is no message {str(wrong)[:20]} to answer.")
        if busy := [a["name"] for a in named if a["state"] == "working"]:
            notes.append(f"{', '.join(busy)} is at work and gets this after that.")
        # What somebody waits for, under the number that they gave it.
        still = ", ".join(str(id) for id in sorted({w["id"] for m in open for w in self.store.owed(agent, m)}))
        if progress:
            self.store.set_working(agent, True)
            if asked and is_for_anyone(asked):
                if other := self.store.taken_by(asked["id"], agent):
                    notes.append(f"{title(other)} is at this already. Leave it to that one, or settle with it who does what.")
                self.store.take(agent, asked["id"])
            notes.append("Noted that you have started." + (f" The result for {still} is still waited for: post it without \"working\"." if still else ""))
        elif still:
            notes.append(f"Still waiting for your answer: {still}. If this one covered it, say so in reply to it.")
        if covered := msg.get("covers"):
            notes.append(f"This counts as your answer to {', '.join(map(str, covered))} as well. If something of that is not done, go on with it and answer it.")
        turn.done = not progress and not open and not result["waiting_for_you"]
        if turn.done and agent in GUESTS:
            # The end of its turn may not show here. A session tells.
            self.store.set_working(agent, False)
        if away and ("all" not in msg["names"] or len(away) == len(named)):
            result["not_listening"] = [a["name"] for a in away]
            why = "".join(f" ({a['note']})" for a in away if a.get("note"))
            notes.append(f"{', '.join(a['name'] for a in away)} is not here now{why} and gets your message when it is back; do not wait for an answer.")
        mentions = set(MENTION.findall(QUOTED.sub(" ", text.lower())))
        for guest in GUESTS:
            if guest in mentions | set(msg["names"]) and guest not in others and guest != agent:
                result["not_listening"] = [*result.get("not_listening", []), guest]
                notes.append(f"{title(guest)} is not in the chat and does not get this. Once the owner has connected it in the "
                             "app, in Settings, ask it again.")
        # A typo such as @muze reaches nobody.
        if unknown := sorted(mentions - {*others, *self.store.nicknames(), *GUESTS, "all", "owner", agent}):
            notes.append(f"No agent is named {', '.join('@' + n for n in unknown)}; nobody got the message under that name.")
        # A remark on what an agent said does not call it.
        about = self.store.before(msg)
        if not progress and about and about["sender"] in others and not mentions and not msg["answers"]:
            notes.append(f"This calls nobody. If you want something from {about['sender']}, write @{about['sender']}.")
        if agent == MUSE and (shown := pictures.find(text)):
            notes.append(f"The app shows the owner {', '.join(shown)}.")
        if notes:
            result["note"] = " ".join(notes)
        turn.post = sent, time.monotonic(), result
        self.tell_app()
        return result
