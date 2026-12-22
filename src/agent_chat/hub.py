import asyncio
import errno
import fcntl
import hmac
import json
import logging
import os
import re
import signal
import socket
import threading
import time
from pathlib import Path

import uvicorn
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import FileResponse, JSONResponse, StreamingResponse

from .config import read_config
from .muse import TURN_SECONDS, MuseLink
from .store import HUB, MENTION, QUOTED, Store, ago, wants

# How many of the latest messages one look brings. Muse is woken for what is for it; the rest only costs it tokens.
INBOX_LIMIT, MUSE_LIMIT = 50, 20
# The most that one look brings, as JSON: Muse's side takes no more than 256 KB at once.
INBOX_BYTES = 245_000
# How many seconds the sessions get to call again after a start or a sleep of the Mac; they do so within five.
SETTLING = 15
LOCAL_HOSTS = {"localhost", "127.0.0.1"}
# How many half seconds to wait for what a hub that is still stopping holds.
PATIENCE = 20
# What the app gets of a message, and what the agents get.
FOR_APP = ("id", "sender", "text", "at", "reply_to", "to", "news")
FOR_AGENTS = ("id", "sender", "text", "at", "reply_to", "expects_your_reply", "answers_you", "again")

# Muse answers to its name without @, in English and Korean, in the owner's messages ("muse, draw a cat", "뮤즈야").
MUSE_NAMES = ("muse", "뮤즈")
# Why a message gets no answer. The page shows them in the owner's language.
SILENT = "Muse read this twice and did not answer."
NOT_COMING = "Muse cannot come right now. Call it again later."
GONE = "{} left the chat without answering."


def serve(home, stop_on_eof):
    if stop_on_eof:
        threading.Thread(target=stop_after_stdin, daemon=True).start()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    # Waiting sessions call the hub every two seconds; per-request logs would grow the log without end.
    logging.getLogger("mcp").setLevel(logging.WARNING)
    lock = lock_home(home)
    cfg = read_config(home)
    cfg["port"] = free_port(home, cfg["port"])
    hub = Hub(cfg, Store(home / "chat.db"), home)

    class HubServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets)
            # Only the app's hub connects to Muse, once it holds the port: a pairing allows one connection.
            if stop_on_eof and self.started:
                hub.waking = asyncio.create_task(hub.keep_muse())

        async def shutdown(self, sockets=None):
            hub.stop_waiting()
            await hub.link.stop()
            await super().shutdown(sockets)

    server = HubServer(uvicorn.Config(hub.build_app(), host="127.0.0.1", port=cfg["port"],
                                      timeout_graceful_shutdown=2, access_log=False))
    server.run()
    lock.close()


def lock_home(home):
    """One hub at a time serves a home: two would both call Muse, and its pairing allows one connection."""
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


def pick(msg, keys):
    return {key: msg[key] for key in keys if key in msg}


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


class Hub:
    def __init__(self, cfg, store, home):
        self.cfg = cfg
        self.store = store
        self.home = Path(home)
        self.queues = set()
        self.scored = {}
        # The app names its Bluetooth helper; without the app this Mac cannot be paired with Muse.
        self.link = MuseLink(self.home / "muse-wake", os.environ.get("AGENT_CHAT_PAIRING"), self.muse_command)
        # The app shares a key with its hub and its page. Anyone else who finds the port, such as another user of this Mac,
        # can neither read the chat there nor write as the owner.
        self.key = os.environ.pop("AGENT_CHAT_KEY", "")
        # When Muse last read or posted, when its last turn ended as far as this Mac saw, and when it was last connected.
        self.muse_at = self.muse_left_at = float("-inf")
        self.linked_at = time.monotonic()
        # Whether those who wait have heard that Muse cannot come.
        self.told = False
        self.paired = self.link.is_paired()
        # Muse's last answer: a second try after a lost connection must not post it twice.
        self.muse_post = None
        self.muse_done = False
        # Where Muse was in the chat when its turn seemed to end before it had read anything, when that was, and the message
        # that what it said until then became.
        self.unread_from = None
        # What Muse was last woken for, when, and how many wakes in a row that makes.
        self.woken = None
        # How many wakes in a row did not get through.
        self.refused, self.retry_at = 0, 0
        self.calls = {"cursor": None}
        self.stopping = False
        # A Muse that joined with an older version loses its key, and gets the names built in since.
        if store.has_agent("muse"):
            store.renew_key("muse")
            aliases = next(a["aliases"] for a in store.list_agents() if a["name"] == "muse")
            store.set_aliases("muse", list(dict.fromkeys([*MUSE_NAMES, *aliases]))[:5])
        self.mcp = MCPServer("agent-chat", instructions="A group chat of the owner, their Claude Code sessions and Muse.")
        self.add_tools()
        self.add_routes()

    def build_app(self):
        app = self.mcp.streamable_http_app(
            stateless_http=True, json_response=True,
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))

        async def guarded(scope, receive, send):
            # Only this Mac gets in: not a web page behind another host name (DNS rebinding), nor a tunnel such as the
            # Tailscale Funnel an older version may have left on.
            if scope["type"] == "http":
                headers = {name.decode("latin-1"): value.decode("latin-1") for name, value in scope["headers"]}
                if headers.get("host", "").rsplit(":", 1)[0] not in LOCAL_HOSTS or "x-forwarded-for" in headers:
                    return await JSONResponse({"error": "The chat is only served on localhost."}, 403)(scope, receive, send)
            await app(scope, receive, send)
        return guarded

    def identify(self, ctx):
        scheme, _, key = (ctx.headers or {}).get("authorization", "").partition(" ")
        key = key.strip() if scheme.lower() == "bearer" else ""
        agent = self.store.find_agent(key)
        if not agent:
            raise ToolError("Unknown or missing agent key: another session has taken this name, or the owner removed it "
                            "from the list. Run: agent-chat join")
        self.store.mark_seen(agent)
        return agent

    async def muse_command(self, command, params):
        """Runs one of the commands in muse.py for Muse."""
        if not self.store.has_agent("muse"):
            raise ToolError("Muse is not in the chat.")
        self.store.mark_seen("muse")
        self.refused = self.retry_at = 0
        if command == "chat.history":
            limit = params.get("limit")
            return self.history(limit if type(limit) is int else 50)
        # Only looking at the history, it has not come for what waits.
        self.muse_at, self.muse_done = time.monotonic(), False
        if command == "chat.read":
            if self.unread_from and time.monotonic() - self.unread_from[1] < 120:
                # It was not over yet, so what counted as read still comes.
                self.store.mark_read("muse", self.unread_from[0])
                self.store.take_back(self.unread_from[2])
            self.unread_from = None
            return {"messages": self.take_new("muse")}
        if command == "chat.post":
            self.unread_from = None
            text, reply_to = params.get("text"), params.get("reply_to")
            if not isinstance(text, str):
                raise ToolError("text is missing.")
            last = self.muse_post
            if last and reply_to and last[:2] == (text, reply_to) and time.monotonic() - last[2] < 120:
                return last[3]
            result = self.answer("muse", text, reply_to)
            self.muse_post = text, reply_to, time.monotonic(), result
            self.muse_done = not result["waiting_for_you"] and not self.store.unanswered("muse")
            return result
        raise ToolError("This device has only chat.read, chat.post and chat.history.")

    def mark_replies(self, agent, msgs):
        for msg in msgs:
            msg["expects_your_reply"] = wants(msg, agent)
            if self.store.has_answered(agent, msg["id"]):
                # It found this in the history and is done with it.
                msg["expects_your_reply"] = False
                continue
            # What the owner gave to a Claude Code session is not Muse's work too.
            if agent == "muse" and msg["sender"] == "owner" and not msg["names"]:
                msg["expects_your_reply"] = self.is_left_to_muse(msg)
            # An answer to the agent's own question: it wakes the agent, which acts on it and need not reply.
            if not msg["expects_your_reply"] and agent in msg["answers"]:
                msg["answers_you"] = True
        return msgs

    def left(self, agent, twice=False):
        """What the agent read over five minutes ago, or in a turn that is over, and never answered; with twice, what it
        got once more since and nobody was told about. What it read may have been lost on the way, and Muse does not look
        by itself."""
        # A Mac that slept over it, say, still brings Muse what it read hours ago.
        oldest = ago(days=1) if agent == "muse" else ago(minutes=30)
        msgs = [m for m in self.store.unanswered(agent) if oldest <= m["read_at"] <= ago(minutes=5) and (m["times"] > 1) == twice]
        return [m for m in self.mark_replies(agent, msgs) if wakes(m) and not (
            twice and all(self.store.has_note(w, SILENT) for w in self.store.waiting_behind(agent, m)))]

    def is_left_to_muse(self, msg):
        """Whether an owner message that names nobody is Muse's: the owner answers a question of Muse's with it, or no
        other agent is there, or has taken it. It stays Muse's once Muse was called for it, also when a session joins
        meanwhile."""
        if msg["reply_to"]:
            asked = self.store.message(msg["reply_to"])
            return asked is not None and asked["sender"] == "muse"
        if self.store.session_posted_after(msg["id"]) or msg["id"] <= self.store.number("read_by_removed"):
            return False
        return (self.woken is not None and self.woken["call"][0] == msg["id"]
                or all(a["state"] == "away" and a["read_upto"] < msg["id"]
                        for a in self.store.list_agents() if a["name"] != "muse"))

    def inbox(self, agent):
        """New messages, and messages for this agent that it read but did not answer, which come once more."""
        again = self.left(agent)
        if agent == "muse" and not self.link.at_work():
            # It looks without being called: told to by the owner, say, who waits for an answer. So all that is open comes.
            again = [m for m in self.store.unanswered("muse") if ago(days=1) <= m["read_at"] <= ago(minutes=1)]
            again = [m for m in self.mark_replies("muse", again) if wakes(m)]
        for msg in again:
            msg["again"] = True
        return again, self.mark_replies(agent, self.store.read_new(agent))

    def counts(self, agent, again=True):
        """Waiting agents ask several times a second, so each new message is judged once and remembered
        until the agent reads (its cursor moves)."""
        left = len(self.left(agent)) if again else 0
        cursor = self.store.cursor(agent)
        seen = self.scored.get(agent)
        if not seen or seen["cursor"] != cursor:
            seen = self.scored[agent] = {"cursor": cursor, "upto": cursor, "new": 0, "wake": 0}
        new = self.mark_replies(agent, self.store.read_new(agent, after=seen["upto"]))
        if new:
            seen["upto"] = new[-1]["id"]
        seen["new"] += len(new)
        seen["wake"] += sum(1 for m in new if wakes(m))
        # Named in the count, it wakes the agent: a message to answer, or an answer to its question.
        return {"new_messages": seen["new"] + left, "expecting_your_reply": seen["wake"] + left}

    def muse_call(self):
        """The message Muse should be woken for: the newest one for it, or one it read and left unanswered. None when
        nothing waits."""
        cursor = self.store.cursor("muse")
        if self.calls["cursor"] != cursor:
            self.calls = {"cursor": cursor, "upto": cursor, "muse": None, "anyone": None}
        # Asked every second, so each message is judged once.
        for msg in self.mark_replies("muse", self.store.read_new("muse", after=self.calls["upto"])):
            self.calls["upto"] = msg["id"]
            if msg["sender"] == "owner" and not msg["names"] and not msg["reply_to"]:
                # Whose it is may still change: the session that is there now may turn out to be gone.
                self.calls["anyone"] = msg
            elif wakes(msg):
                self.calls["muse"] = msg
        call, anyone = self.calls["muse"], self.calls["anyone"]
        if anyone and (not call or anyone["id"] > call["id"]) and self.is_left_to_muse(anyone):
            call = anyone
        if call:
            return call["id"], "new"
        again = self.left("muse")
        return (again[-1]["id"], "again") if again else None

    def muse_came(self):
        return not self.woken or self.muse_at > self.woken["at"]

    def is_muse_here(self):
        """Whether Muse is in the chat, so it needs no call. This Mac follows the turns it starts; if it does not see
        the end of one, or Muse came by itself, Muse's last command tells."""
        now = time.monotonic()
        if self.link.at_work() and self.woken:
            # At a long job it says nothing for a while; if it has not even read the chat, it is most likely stuck.
            quiet = 10 if self.muse_done else TURN_SECONDS if self.muse_came() else 600
            return now - max(self.muse_at, self.woken["at"]) < quiet
        # Between two calls of one turn a few seconds pass; while Muse works on a request (a drawing, say), minutes.
        # Once it has answered all there was, its turn is as good as over.
        return self.muse_at > self.muse_left_at and (
            now - self.muse_at < (3 if self.muse_done else 10) or now - self.muse_at < 300 and self.store.is_answering("muse"))

    def wake_due(self):
        """The wake to send right now, or None. Each one costs Muse a turn, so one covers everything that comes until
        Muse reads, none is sent while Muse is in the chat anyway, and one message gets three at most."""
        now, last, came = time.monotonic(), self.woken, self.muse_came()
        if self.is_muse_here():
            return None
        # Its turn ended before it read the chat; or, sent just before the connection was made anew (the Mac slept, say),
        # the call most likely got lost.
        lost = not came and last["tries"] == 1 and (
            self.muse_left_at > last["at"]
            or 60 < now - last["at"] and 0 < self.link.connected_since() - last["at"] < 90)
        call = self.muse_call()
        if not call:
            return None
        # The same message, though it may have been new then and is read and left unanswered now.
        same = bool(last) and last["call"][0] == call[0]
        if same and last["tries"] >= 3:
            return None
        if not lost and (not came or last and last["call"] == call):
            # Whoever writes again calls again. For the same message the third call waits longer.
            if now - last["at"] < (3600 if same and not came and last["tries"] > 1 else 600):
                return None
        return {"call": call, "at": now, "tries": last["tries"] + 1 if last and (same or not came) else 1}

    def muse_stays_away(self):
        """Muse cannot be woken, or was woken and does not come: out of usage, say. The owner and the agents must know."""
        return self.refused >= 3 or (
            not self.muse_came() and not self.is_muse_here() and time.monotonic() - self.woken["at"] > 180)

    def muse_left(self, said):
        """Muse's turn is over. Whoever asked sees only this chat, so if Muse posted nothing here, what it wrote in its
        side chat is its answer. If it wrote nothing at all, what it read calls it once more."""
        if not self.woken:
            return
        self.unread_from = None
        came, posted = self.muse_came(), self.muse_post and self.muse_post[2] > self.woken["at"]
        if said and not came:
            # It could not read the chat, and says why: that is for all who wait.
            self.unread_from = self.store.cursor("muse"), time.monotonic(), None
            self.take_new("muse")
            self.muse_at = time.monotonic()
        self.muse_left_at = time.monotonic()
        if said or came:
            self.store.end_turn("muse")
        asked = self.left("muse") + self.left("muse", twice=True)
        if said and not posted and asked:
            one = len({m["sender"] for m in asked}) == 1
            msg = self.post("muse", said[:20000], max(m["id"] for m in asked) if one else None)
            if self.unread_from:
                self.unread_from = *self.unread_from[:2], msg["id"]
        self.broadcast({"agents": self.agents()})

    def tell_who_waits(self):
        """Nobody waits in vain: a line in the chat says that Muse read a message twice without a word or cannot come, or
        that a session has left. Who writes to them after that hears so at once."""
        if not self.link.at_work():
            silent = self.left("muse", twice=True)
            if self.woken and self.woken["tries"] >= 3 and self.muse_came():
                # It is not called for this again.
                silent += [m for m in self.left("muse") if m["id"] == self.woken["call"][0]]
            self.note("muse", silent, SILENT)
        away = self.store.has_agent("muse") and not self.can_muse_come()
        if away:
            self.note("muse", self.left("muse") + ([] if self.told else self.unread_calls()), NOT_COMING)
        self.told = away
        gone = self.store.deserted()
        for name in sorted({m["agent"] for m in gone}):
            self.note(name, [m for m in gone if m["agent"] == name], GONE.format(name))
        for msg in gone:
            self.store.mark_told(msg["agent"], msg["id"])

    def unread_calls(self):
        return [m for m in self.mark_replies("muse", self.store.read_new("muse")) if wakes(m)]

    def note(self, agent, msgs, text):
        """One line for each who waits for what the agent makes of these messages, at the last thing it asked for."""
        def is_over(w):
            # Muse asked back on work this agent wanted; with the agent gone, nobody waits for that.
            before = w["sender"] == "muse" and self.store.before(w)
            return bool(before) and before["sender"] == agent

        waiting = sorted((w for m in msgs for w in self.store.waiting_behind(agent, m) if not is_over(w)), key=lambda w: w["id"])
        for msg in {w["sender"]: w for w in waiting}.values():
            if not self.store.has_note(msg, text):
                self.post(HUB, text, msg["id"])

    def keep_muse_in_chat(self):
        """Muse is in the chat from the moment this Mac is paired with it."""
        paired, self.paired = self.paired, self.link.is_paired()
        if not self.paired or paired and self.store.has_agent("muse"):
            return
        # A fresh start: what did not get through before the pairing says nothing about now.
        self.woken, self.refused, self.retry_at, self.told = None, 0, 0, False
        if self.store.has_agent("muse"):
            # Back after a while, it skips what is long over.
            self.store.start_fresh("muse")
        else:
            self.store.add_agent("muse")
            self.store.set_aliases("muse", list(MUSE_NAMES))
        self.broadcast({"agents": self.agents()})

    def is_muse_reachable(self):
        """A dropped connection comes back within seconds, so only a longer break counts."""
        if self.link.is_connected():
            self.linked_at = time.monotonic()
        return self.link.is_paired() and time.monotonic() - self.linked_at <= 60

    def can_muse_come(self):
        return self.is_muse_reachable() and not self.muse_stays_away()

    async def keep_muse(self):
        looked = ready_at = 0
        while not self.stopping:
            now = time.time()
            if now - looked > 30:
                # Started just now, or the Mac slept: until the sessions have called again, they look gone.
                ready_at = now + SETTLING
            looked = now
            try:
                self.link.keep_connected()
                self.keep_muse_in_chat()
                self.is_muse_reachable()  # notes when it last was
                if now >= ready_at:
                    await self.call_muse()
                    self.tell_who_waits()
            except Exception:
                logging.getLogger("agent_chat").exception("Waking Muse failed")
                self.retry_at = time.monotonic() + 30
            await asyncio.sleep(1)

    async def call_muse(self):
        """Wakes Muse if something waits for it."""
        if not self.link.is_connected() or time.monotonic() < self.retry_at or not (woken := self.wake_due()):
            return
        # Noted first: pairing or connecting anew meanwhile clears it, and the call then goes out again.
        before, self.woken, self.muse_done = self.woken, woken, False
        if await self.link.wake(self.muse_left):
            self.refused = 0
            return
        if self.woken is woken:
            self.woken = before
        self.retry_at = time.monotonic() + min(30 * 2 ** self.refused, 600)
        self.refused += 1

    def broadcast(self, event):
        for queue in self.queues:
            queue.put_nowait(event)

    def stop_waiting(self):
        """Ends the app's live streams and agents' waits, so the hub stops at once instead of cutting them off."""
        self.stopping = True
        self.broadcast(None)

    def post(self, sender, text, reply_to=None):
        msg = self.store.add_message(sender, text, reply_to)
        if sender not in ("owner", HUB):
            # A post such as "on it" does not end working: the agent is still busy until it polls again.
            self.store.mark_seen(sender)
        self.broadcast({"message": pick(msg, FOR_APP), "agents": self.agents()})
        return msg

    async def disconnect_muse(self):
        await self.link.forget()
        # The owner knows; the agents that wait for Muse do not.
        waiting = self.store.unanswered("muse") + self.unread_calls()
        self.note("muse", [m for m in waiting if m["sender"] != "owner"], GONE.format("muse"))
        self.store.remove_agent("muse")
        self.woken, self.refused, self.unread_from = None, 0, None
        self.broadcast({"agents": self.agents()})

    def agents(self):
        agents, owed = self.store.list_agents(), self.store.owed_to_owner()
        for agent in agents:
            agent["owes"] = owed.get(agent["name"], [])
            if agent["name"] != "muse":
                continue
            agent["paired"], agent["wakes"] = self.link.is_paired(), self.can_muse_come()
            # The message that calls it now, if one waits for it.
            agent["waits"] = (self.muse_call() or (None,))[0]
            if not agent["paired"]:
                agent["note"] = "Muse is not connected. Connect it in How to Use"
            elif not self.is_muse_reachable():
                agent["note"] = ("Muse is asleep. Open the Muse app once" if self.link.is_asleep()
                                 else "No connection to Muse. Check the internet, then open the Muse app")
            # The hub wakes Muse, so it hears whoever writes to it, wherever it is. It stops once it has answered and
            # says no goodbye, so it is not shown working after that.
            if not agent["wakes"]:
                agent["state"] = "away"
            elif agent["state"] != "working" or not self.is_muse_here():
                agent["state"] = "listening"
        return agents

    def take_new(self, agent):
        """The agent's new messages, which are then read."""
        again, new = self.inbox(agent)
        msgs = again + new
        self.store.mark_read(agent)
        # What somebody waits for comes once more if the agent posts nothing after it. What the owner says to all sessions
        # counts only while no other one is there to answer it.
        others = {a["name"] for a in self.store.list_agents() if a["state"] != "away"} - {agent, "muse"}
        self.store.hand_over(agent, [m["id"] for m in msgs if wakes(m) and (
            agent == "muse" or agent in (*m["names"], *m["answers"], *m["to"]) or not others)
            and self.store.waiting_behind(agent, m)])
        # Shows the owner at once that the agent got the request and is on it; the app also shows who read what.
        if any(wakes(m) for m in msgs):
            self.store.set_working(agent, True)
        self.broadcast({"agents": self.agents()})
        recent = ago(days=1)
        # After a long absence only the latest messages come, and those that are for this agent; the history has the rest.
        kept = cut(msgs, MUSE_LIMIT if agent == "muse" else INBOX_LIMIT,
                   lambda m: agent in m["names"] or m["at"] >= recent and wakes(m))
        if len(kept) < len(msgs):
            history = "call chat.history" if agent == "muse" else "run agent-chat history"
            kept.insert(0, {"id": 0, "sender": HUB, "at": kept[0]["at"], "reply_to": None, "expects_your_reply": False,
                            "text": f"{len(msgs) - len(kept)} older messages were skipped; {history} to see them."})
        return [pick(m, FOR_AGENTS) for m in kept]

    def history(self, limit):
        msgs = self.store.read_messages(min(max(limit, 1), 200))
        return {"agents": [pick(a, ("name", "aliases", "state", "note")) for a in self.agents()],
                "messages": [pick(m, FOR_AGENTS) for m in cut(msgs, len(msgs))]}

    def answer(self, agent, text, reply_to):
        """Posts what an agent wrote and tells it what it should know: what came meanwhile, and who did not hear it."""
        text = text.strip()
        if not text or len(text) > 20000:
            raise ToolError("Text must be 1-20000 characters.")
        # An id that is not in the chat counts as none, so the answer still finds its asker.
        reply_to = reply_to if type(reply_to) is int and 0 < reply_to < 2 ** 63 else 0
        if (own := self.store.message(reply_to)) and own["sender"] == agent:
            # It means the question that came back on its own request.
            reply_to = next((m["id"] for m in self.store.unanswered(agent) if m["reply_to"] == reply_to), reply_to)
        msg = self.post(agent, text, reply_to if self.store.message(reply_to) else None)
        # It may have found the message in the history; then it has read it, and nothing calls it for that again.
        if msg["reply_to"] and msg["reply_to"] > self.store.cursor(agent):
            if not any(wakes(m) and m["id"] < reply_to for m in self.mark_replies(agent, self.store.read_new(agent))):
                self.store.mark_read(agent, reply_to)
            self.scored.pop(agent, None)
            self.calls["cursor"] = None
        # Saves the agent a check: what came while it worked is read next, and 0 means it is done.
        result = {"posted": True, "id": msg["id"], "waiting_for_you": self.counts(agent)["expecting_your_reply"]}
        # Tells the sender at once when nobody hears it, instead of leaving it waiting.
        others = {a["name"]: a for a in self.agents() if a["name"] != agent}
        named = [a for a in others.values() if a["name"] in msg["names"] or "all" in msg["names"]]
        away = [a for a in named if a["state"] == "away"]
        notes = []
        if still := [str(m["id"]) for m in self.store.unanswered(agent)]:
            notes.append(f"Still waiting for your answer: {', '.join(still)}. If this one covered it, say so in reply to it.")
        if away and ("all" not in msg["names"] or len(away) == len(named)):
            result["not_listening"] = [a["name"] for a in away]
            why = "".join(f" ({a['note']})" for a in away if a.get("note"))
            notes.append(f"{', '.join(a['name'] for a in away)} is not listening now{why} and will get your message when it "
                         "comes back; do not wait for an answer.")
        if "muse" in msg["names"] and "muse" not in others:
            result["not_listening"] = [*result.get("not_listening", []), "muse"]
            notes.append("Muse is not in the chat. The owner can connect it in the app, under How to Use.")
        # A typo such as @muze reaches nobody.
        mentions = set(MENTION.findall(QUOTED.sub(" ", text.lower())))
        if unknown := sorted(mentions - {*others, "all", "owner", agent, "muse"}):
            notes.append(f"No agent is named {', '.join('@' + n for n in unknown)}; nobody got the message under that name.")
        # A remark on what an agent said does not call it.
        about = self.store.before(msg)
        if about and about["sender"] in others and not mentions and not msg["answers"]:
            notes.append(f"This calls nobody. If you want something from {about['sender']}, write @{about['sender']}.")
        if notes:
            result["note"] = " ".join(notes)
        return result

    def add_tools(self):
        @self.mcp.tool()
        async def get_new_messages(ctx: Context):
            """Get messages posted since your last call, oldest first, and mark them read.
            expects_your_reply says which ones you should answer. A message that named you and got no reply
            from you comes once more, marked again."""
            return self.take_new(self.identify(ctx))

        @self.mcp.tool()
        async def check_messages(ctx: Context):
            """Count new messages without reading them. Cheap; meant for polling."""
            agent = self.identify(ctx)
            # Polling again means the agent finished what it took on and waits for more. This first look may overtake the
            # answer sent along with it, so what was left unanswered counts from the next one on.
            done = self.store.set_working(agent, False)
            if done:
                self.broadcast({"agents": self.agents()})
            return self.counts(agent, again=not done)

        @self.mcp.tool()
        async def read_chat(ctx: Context, limit: int = 50):
            """Read the latest messages of the chat, oldest first, and who is in it."""
            self.identify(ctx)
            return self.history(limit)

        @self.mcp.tool()
        async def reply(text: str, ctx: Context, reply_to: int = 0):
            """Post a message to the chat. reply_to is the id of the message you answer; leave it out when you answer
            none. Write @name only to ask that agent to do or answer something, never just to thank or acknowledge.
            waiting_for_you in the result counts messages for you that came meanwhile: read them if it is not 0."""
            return self.answer(self.identify(ctx), text, reply_to)

    def add_routes(self):
        origins = {f"http://{host}:{self.cfg['port']}" for host in LOCAL_HOSTS}

        def is_own_page(request):
            # Only the hub's own page may call the API, not other pages served on localhost.
            origin = request.headers.get("origin")
            return (origin is None or origin in origins) and (
                not self.key or hmac.compare_digest(request.cookies.get("agent-chat", "").encode(), self.key.encode()))

        def local(handler):
            async def guarded(request):
                if not is_own_page(request):
                    # The app looks for its hub without showing the key, and knows it by the number of its process.
                    return JSONResponse({"error": "Only the app itself may do this."}, 403, {"X-Agent-Chat": str(os.getpid())})
                if request.method == "POST" and not request.headers.get("content-type", "").startswith("application/json"):
                    return JSONResponse({"error": "Send JSON."}, 415)
                return await handler(request)
            return guarded

        @self.mcp.custom_route("/", methods=["GET"])
        @local
        async def index(request):
            # Checked every time, so a window opened after an update never shows the old page.
            # No other site may frame the page to trick a click.
            # The page talks only to this hub; images load only over https (link previews), and nothing else leaves the Mac.
            csp = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; "
                   "img-src https: data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            return FileResponse(Path(__file__).parent / "static" / "index.html", headers={
                "Cache-Control": "no-cache", "X-Frame-Options": "DENY", "Content-Security-Policy": csp})

        @self.mcp.custom_route("/api/chat", methods=["GET", "POST"])
        @local
        async def chat(request):
            if request.method == "GET":
                return JSONResponse({"agents": self.agents(), "messages": [pick(m, FOR_APP) for m in self.store.read_messages(500)]})
            try:
                body = await request.json()
            except ValueError:
                body = None
            text = body.get("text") if isinstance(body, dict) else None
            if not isinstance(text, str) or not 0 < len(text.strip()) <= 20000:
                return JSONResponse({"error": "Send {\"text\": \"...\"} with 1-20000 characters."}, 400)
            text = text.strip()
            return JSONResponse(pick(self.post("owner", text), FOR_APP) | {"agents": self.agents()})

        @self.mcp.custom_route("/api/agents", methods=["GET"])
        @local
        async def agents(request):
            return JSONResponse(self.agents())

        @self.mcp.custom_route("/api/clear", methods=["POST"])
        @local
        async def clear(request):
            self.store.clear()
            self.unread_from = None
            self.broadcast({"cleared": True})
            return JSONResponse({})

        @self.mcp.custom_route("/api/agents/forget", methods=["POST"])
        @local
        async def forget(request):
            # Removes an agent that is away from the list; its key stops working. Muse has Disconnect instead.
            try:
                body = await request.json()
            except ValueError:
                body = None
            name = body.get("name") if isinstance(body, dict) else None
            agent = next((a for a in self.store.list_agents() if a["name"] == name), None)
            if not agent or name == "muse" or agent["state"] != "away":
                return JSONResponse({"error": "Only an agent that is away can be removed."}, 400)
            self.store.remove_agent(name)
            self.broadcast({"agents": self.agents()})
            return JSONResponse({})

        @self.mcp.custom_route("/api/muse", methods=["GET", "POST"])
        @local
        async def muse(request):
            """Connecting Muse: save the key, pair by Bluetooth, or forget both."""
            if request.method == "GET":
                return JSONResponse(self.link.state())
            try:
                body = await request.json()
                if not isinstance(body, dict):
                    raise ValueError("Send a JSON object.")
                if isinstance(body.get("key"), str):
                    self.link.save_key(body["key"].strip())
                elif body.get("pair"):
                    await asyncio.to_thread(self.link.start_pairing)
                elif body.get("cancel"):
                    # Once saved, the phone still hears that it worked, and Bluetooth ends by itself.
                    if self.link.step != "saved":
                        await asyncio.to_thread(self.link.stop_pairing)
                elif body.get("forget_key"):
                    # Another key is entered next; a Muse that is in the chat stays in it.
                    await self.link.forget()
                elif body.get("disconnect"):
                    await self.disconnect_muse()
                return JSONResponse(self.link.state())
            except json.JSONDecodeError:
                return JSONResponse({"error": "Send a JSON object."}, 400)
            except (ValueError, OSError) as e:
                return JSONResponse({"error": str(e)}, 400)

        @self.mcp.custom_route("/api/events", methods=["GET"])
        @local
        async def events(request):
            queue = asyncio.Queue()
            self.queues.add(queue)

            async def stream():
                try:
                    while True:
                        try:
                            msg = await asyncio.wait_for(queue.get(), 15)
                            if msg is None:
                                return
                            yield f"data: {json.dumps(msg)}\n\n"
                        except TimeoutError:
                            yield ": keepalive\n\n"
                finally:
                    self.queues.discard(queue)

            return StreamingResponse(stream(), media_type="text/event-stream")
