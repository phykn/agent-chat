import hashlib
import json
import os
import re
import secrets
import sqlite3
from datetime import UTC, datetime, timedelta

NAME = re.compile(r"[a-z0-9_-]{1,32}")
RESERVED = {"owner", "all", "you"}
# Signs the lines the hub itself writes in the chat. No agent can have this name.
HUB = "Agent Chat"
# The lookbehind keeps e-mail addresses such as x@all.com from waking agents; other scripts may touch the @.
MENTION = re.compile(r"(?<![A-Za-z0-9_./])@([a-z0-9_-]+)")
# Text in code or quotes never names anyone: a pasted log or a quoted message must not wake agents.
QUOTED = re.compile(r"```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)|`[^`\n]*`|^[ \t]*>[^\n]*", re.S | re.M)
# A question mark after a word, not the one inside a web address.
QUESTION = re.compile(r"[?\uff1f](?![A-Za-z0-9_/=&%-])")
# After a nickname that opens a message: nothing more of the word but -ya, -a or -nim, which call someone in Korean.
CALLING = r"[\uc57c\uc544\ub2d8]?(?![\w'\u2019-])"

SCHEMA = """
create table if not exists agents(name text primary key, key_hash text not null, cursor integer not null,
    seen text, working text, aliases text, pid integer, began integer);
create table if not exists messages(id integer primary key, sender text not null, text text not null,
    at text not null, reply_to integer, route text);
create index if not exists messages_by_sender on messages(sender);
create table if not exists requests(agent text not null, id integer not null, times integer not null,
    read_at text not null, told integer not null, primary key(agent, id));
create table if not exists meta(key text primary key, value text not null)
"""
# Columns that a chat of an older version does not have yet.
ADDED = {"agents": ("seen text", "working text", "aliases text", "pid integer", "began integer"),
         "messages": ("reply_to integer", "route text")}
NOBODY = {"names": [], "answers": [], "to": [], "news": False}


def ago(**time):
    return (datetime.now(UTC) - timedelta(**time)).isoformat(timespec="seconds")


def alive(pid):
    """Whether a process runs; True when unknown (Muse, or a session that did not say)."""
    if not pid:
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def is_working(agent):
    """Whether an agent read a message meant for it and has not polled since: for up to 30 minutes, or 4 hours while
    its Claude Code is known to run. A session whose Claude Code has quit is not working, whatever it read last."""
    return bool(agent["working"]) and alive(agent["pid"]) and agent["working"] >= ago(hours=4 if agent["pid"] else 0.5)


def hash_key(key):
    return hashlib.sha256(key.encode()).hexdigest()


def is_question(text):
    return bool(QUESTION.search(QUOTED.sub(" ", text)))


def is_for(msg, agent):
    """Whether msg speaks to this agent. What the owner says without a name is for the one whose question it
    answers, else for everyone, so a first "hello" is never lost."""
    return bool({agent, "all"} & set(msg["names"])) or (
        msg["sender"] == "owner" and not msg["names"] and (not msg["to"] or agent in msg["to"]))


def gives(msg, agent):
    """Whether msg only hands the agent what it asked for ("@web here is the logo"), and wants nothing back."""
    return bool(msg["reply_to"]) and agent in msg["answers"] and not is_question(msg["text"])


def wants(msg, agent):
    """Whether msg wants something from this agent."""
    return is_for(msg, agent) and not gives(msg, agent)


def asks(msg, agent):
    """Whether what the agent says in reply to msg is an answer that its sender waits for: msg wants something from it,
    or asks it back without a name."""
    return wants(msg, agent) or not msg["names"] and agent in msg["answers"] and is_question(msg["text"])


def is_request(msg):
    """Whether msg wants something from anyone."""
    return is_question(msg["text"]) or any(wants(msg, name) for name in msg["names"])


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        # Deleted messages (Clear Chat History) are overwritten on disk, not just unlinked.
        self.db.execute("pragma secure_delete = on")
        with self.db:
            # One at a time: a session may open the chat of an older version in the same moment as the hub.
            self.db.execute("begin immediate")
            for statement in SCHEMA.split(";"):
                self.db.execute(statement)
            for table, columns in ADDED.items():
                there = {r["name"] for r in self.db.execute(f"pragma table_info({table})")}
                for column in columns:
                    if column.split()[0] not in there:
                        self.db.execute(f"alter table {table} add column {column}")
            for row in self.db.execute("select * from messages where route is null order by id").fetchall():
                self.set_route(dict(row))

    # Agents

    def add_agent(self, name):
        if not NAME.fullmatch(name) or name in RESERVED:
            raise ValueError(f"Invalid name {name!r}: use 1-32 of a-z 0-9 _ -, not 'owner', 'all' or 'you'.")
        if self.has_agent(name):
            raise ValueError(f"Agent {name!r} already exists.")
        key = "ac_" + secrets.token_urlsafe(32)
        # A new agent starts after the existing history.
        self.db.execute("insert into agents(name, key_hash, cursor, began) select ?, ?, newest, newest from "
                        "(select coalesce(max(id), 0) as newest from messages)", (name, hash_key(key)))
        return key

    def renew_key(self, name):
        key = "ac_" + secrets.token_urlsafe(32)
        self.db.execute("update agents set key_hash = ? where name = ?", (hash_key(key), name))
        return key

    def remove_agent(self, name):
        # What it had read was its: nobody else is called for that later.
        self.db.execute("insert or replace into meta values ('read_by_removed', ?)",
                        (str(max(self.cursor(name), self.number("read_by_removed"))),))
        self.db.execute("delete from agents where name = ?", (name,))
        self.db.execute("delete from requests where agent = ?", (name,))

    def has_agent(self, name):
        return self.db.execute("select 1 from agents where name = ?", (name,)).fetchone() is not None

    def find_agent(self, key):
        row = self.db.execute("select name from agents where key_hash = ?", (hash_key(key),)).fetchone()
        return row["name"] if row else None

    def mark_seen(self, name):
        # Waiting sessions call every two seconds; writing once in 30 seconds is enough to know they listen.
        self.db.execute("update agents set seen = ? where name = ? and (seen is null or seen < ?)",
                        (ago(), name, ago(seconds=30)))

    def set_working(self, name, working):
        """Returns whether the state changed."""
        value = ago() if working else None
        return self.db.execute("update agents set working = ? where name = ? and working is not ?",
                               (value, name, value)).rowcount > 0

    def is_answering(self, name):
        """Whether the agent took a request and has posted nothing since."""
        row = self.db.execute("select * from agents where name = ? and working is not null", (name,)).fetchone()
        return row is not None and not self.has_posted_since(row)

    def has_posted_since(self, agent):
        """Whether the agent has posted since it took a request."""
        return self.db.execute("select 1 from messages where sender = ? and at >= ?",
                               (agent["name"], agent["working"])).fetchone() is not None

    def set_aliases(self, name, aliases):
        self.db.execute("update agents set aliases = ? where name = ?", (" ".join(aliases) or None, name))

    def aliases(self):
        """Nicknames agents answer to, written in any language."""
        rows = self.db.execute("select name, aliases from agents where aliases is not null")
        return {alias: r["name"] for r in rows for alias in r["aliases"].split()}

    def pid(self, name):
        row = self.db.execute("select pid from agents where name = ?", (name,)).fetchone()
        return row["pid"] if row else None

    def set_pid(self, name, pid):
        self.db.execute("update agents set pid = ? where name = ? and pid is not ?", (pid, name, pid))

    def list_agents(self):
        rows = self.db.execute("select * from agents order by rowid").fetchall()
        return [{"name": r["name"], "seen": r["seen"], "read_upto": r["cursor"], "began": r["began"] or 0,
                 "aliases": (r["aliases"] or "").split(), "working_since": r["working"], "state": self.state(r)}
                for r in rows]

    def state(self, agent):
        seen = agent["seen"] or ""
        # One that answered half an hour ago and never waited again (the owner stopped it, say) hears nothing.
        if is_working(agent) and not (seen < ago(minutes=30) and self.has_posted_since(agent)):
            return "working"
        # Waiting sessions call the hub every few seconds, Muse only when it is woken.
        return "listening" if seen >= ago(minutes=2) and alive(agent["pid"]) else "away"

    # Messages

    def add_message(self, sender, text, reply_to=None):
        """Posts a message. Whom it is for is worked out here, once, and kept with it."""
        with self.db:
            self.db.execute("begin immediate")
            if sender == "owner":
                reply_to = self.question_for_owner(text)
            msg = {"sender": sender, "text": text, "at": ago(), "reply_to": reply_to}
            msg["id"] = self.db.execute("insert into messages(sender, text, at, reply_to) "
                                        "values (:sender, :text, :at, :reply_to)", msg).lastrowid
            msg |= self.set_route(msg)
            if sender != HUB:
                self.settle(msg)
                self.expect(msg)
        return msg

    def read(self, row):
        msg = dict(row)
        return msg | json.loads(msg.pop("route"))

    def message(self, id):
        row = self.db.execute("select * from messages where id = ?", (id,)).fetchone()
        return self.read(row) if row else None

    def earlier(self, msg):
        """The messages before msg, newest first."""
        for row in self.db.execute("select * from messages where id < ? order by id desc", (msg["id"],)):
            yield self.read(row)

    def read_messages(self, limit):
        # Clearing the chat hides older messages; ids keep counting so every agent's cursor stays valid.
        rows = self.db.execute("select * from (select * from messages where id > ? order by id desc limit ?) "
                               "order by id", (self.number("cleared_after"), limit))
        return [self.read(r) for r in rows]

    def cursor(self, agent):
        row = self.db.execute("select cursor from agents where name = ?", (agent,)).fetchone()
        return row["cursor"] if row else 0

    def read_new(self, agent, after=0):
        """Unread messages from others; with after, only those past that id."""
        rows = self.db.execute("select * from messages where id > max((select cursor from agents where name = ?), ?) "
                               "and sender != ? order by id", (agent, after, agent))
        return [self.read(r) for r in rows]

    def mark_read(self, agent, upto=None):
        self.db.execute("update agents set cursor = coalesce(?, (select max(id) from messages), 0) where name = ?", (upto, agent))

    def clear(self):
        with self.db:
            self.db.execute("begin immediate")
            self.db.execute("insert or replace into meta select 'cleared_after', coalesce(max(id), 0) from messages")
            # Agents start after the cleared history too, so nobody answers what the owner no longer sees.
            self.db.execute("update agents set cursor = coalesce((select max(id) from messages), 0), working = null")
            self.db.execute("delete from requests")
            # The old messages are really deleted. The newest row stays, emptied, so ids keep counting upward.
            self.db.execute("delete from messages where id < (select max(id) from messages)")
            self.db.execute("update messages set text = '', reply_to = null, route = ?", (json.dumps(NOBODY),))

    def number(self, key):
        row = self.db.execute("select value from meta where key = ?", (key,)).fetchone()
        return int(row["value"]) if row else 0

    def start_fresh(self, agent, new=False):
        """A new session skips the history, but gets what still waits for it: from the last day, what names it, what the
        session before it read and never answered, and what the owner said to everyone that nobody has taken. So the
        owner may write before anyone is there."""
        yesterday = ago(days=1)
        after = max(self.number("cleared_after"), self.number("read_by_removed")) if new else self.cursor(agent)
        recent = self.db.execute("select * from messages where id > ? and at >= ? order by id", (after, yesterday)).fetchall()
        waiting = [m["id"] for m in map(self.read, recent) if agent in (*m["names"], *m["answers"], *m["to"])
                   or m["sender"] == "owner" and is_for(m, agent) and not self.is_taken(m, agent)]
        self.mark_read(agent)
        if waiting:
            self.db.execute("update agents set cursor = ? where name = ?", (waiting[0] - 1, agent))
        self.db.execute("update agents set began = cursor, working = null where name = ?", (agent,))
        self.db.execute("delete from requests where agent = ? and id in (select id from messages where at < ?)", (agent, yesterday))
        self.db.execute("update requests set times = min(times, 1), read_at = ? where agent = ?", (ago(minutes=5), agent))

    def is_taken(self, msg, agent):
        """Whether another agent has read msg, or any has posted since."""
        return self.db.execute("select 1 from agents where name != ? and coalesce(began, 0) < ? and cursor >= ? union all "
                               "select 1 from messages where id > ? and sender not in ('owner', ?)",
                               (agent, msg["id"], msg["id"], msg["id"], HUB)).fetchone() is not None

    def session_posted_after(self, id):
        """Whether an agent other than Muse posted after message id."""
        return self.db.execute("select 1 from messages where id > ? and sender not in ('owner', 'muse', ?)",
                               (id, HUB)).fetchone() is not None

    # Whom a message is for

    def addressed(self, text, sender):
        """Who a message names: @name, @nickname or @all anywhere outside code and quotes. The owner may leave out the @
        of a nickname that opens the message ("muse, draw a cat"). Elsewhere it only talks about its agent: "make a
        page, with a logo from muse" is for the session that makes the page."""
        text = QUOTED.sub(" ", text.lower())
        known = {r["name"] for r in self.db.execute("select name from agents")} | {"all", "muse"}
        # Only real names count: a typo such as @muze names nobody. What was meant for a Muse that left stays its.
        names = set(MENTION.findall(text)) & known
        may_open = sender == "owner" and not names
        for alias, name in self.aliases().items():
            nick = re.escape(alias)
            end = r"(?![a-z0-9_-])" if alias[-1].isascii() else ""
            if re.search(rf"(?<![\w@])@{nick}{end}", text) or may_open and re.match(rf"\s*{nick}{CALLING}", text):
                names.add(name)
        return names

    def set_route(self, msg):
        """Keeps with a message whom it is for. names: the agents it names, or "all". answers: the agents that waited for
        it, which it wakes though it may name nobody. to and news: whom the app shows it for, and whether it tells the
        owner something, not just an agent."""
        sender, before = msg["sender"], self.message(msg["reply_to"])
        agents = {r["name"] for r in self.db.execute("select name from agents")} - {sender}
        names, answers, to, news = set(), set(), set(), False
        if sender == "owner":
            names = self.addressed(msg["text"], sender)
            to = names or ({before["sender"]} if before else set())
        elif sender == HUB:
            # Why there is no answer, for the one that asked. A request that names no agent was Muse's.
            if before:
                answers, news = {before["sender"]} & agents, before["sender"] == "owner"
                to = (set(before["names"]) - {"all"} or {"muse"}) | answers
        else:
            names = self.addressed(msg["text"], sender) - {sender}
            if before:
                waiting = [m for m in self.waiting_behind(sender, before) if m["sender"] in agents]
                answers = {m["sender"] for m in waiting}
                if names and is_question(msg["text"]):
                    # It asks someone else on the way to its answer.
                    answers &= names
                if before["sender"] != sender and not asks(before, sender) and (
                        sender != "muse" or self.opener(before, sender) == sender):
                    # It had asked, and got its answer: whom it names now, it asks for something new. Muse may also name
                    # the one that it hands its result to.
                    answers -= names
                to = names | answers | {before["sender"]} & agents
                # What no agent waits for is news as well: it may be the work itself.
                news = before["sender"] == "owner" or not waiting
            else:
                # A message that names someone else is for them, not an answer to this agent.
                # What it had read and not answered is settled by this, however long ago that was.
                open = {m["sender"] for read in self.unanswered(sender) for m in self.waiting_behind(sender, read)}
                answers = {a for a in agents if not names - {a} and (a in open or self.asked_lately(a, msg))}
                shown = {a for a in answers if self.is_still_answering(a, msg)}
                to, news = names | shown, not shown
            # What opens with an agent's name is for that agent alone; a report may name one later, to hand on work.
            opening = "".join(msg["text"].split(None, 1)[:1])
            news = news and not self.addressed(opening, sender) or "all" in names or (
                "owner" in MENTION.findall(QUOTED.sub(" ", msg["text"].lower())))
        route = {"names": sorted(names), "answers": sorted(answers), "to": ["all"] if "all" in to else sorted(to), "news": news}
        self.db.execute("update messages set route = ? where id = ?", (json.dumps(route), msg["id"]))
        return route

    def before(self, msg):
        """The message that msg goes back to: the one it replies to; else the last one that named or answered its sender, if msg is
        the first thing its sender says after it."""
        if msg["reply_to"] or msg["sender"] in ("owner", HUB):
            return self.message(msg["reply_to"])
        for earlier in self.earlier(msg):
            if earlier["sender"] == msg["sender"] or earlier["id"] < msg["id"] - 200:
                return None
            if {msg["sender"], "all"} & {*earlier["names"], *earlier["answers"]}:
                return earlier
        return None

    def waiting_behind(self, sender, msg):
        """The messages that wait for what the sender says in reply to msg. A logo in reply to "blue" is for the request on
        which the question "which color?" came back, so the sender's own questions are followed to what they were about."""
        waiting, start = [], True
        while msg:
            before = self.before(msg)
            if msg["sender"] != sender:
                start = False
                if asks(msg, sender):
                    waiting.append(msg)
                if not before or before["sender"] != sender:
                    break
            elif not start and not is_request(msg):
                break
            msg = before
        return waiting

    def opener(self, msg, other):
        """Which of the two, msg's sender or the other, asked first in the exchange that led to msg."""
        sender, first = msg["sender"], None
        while msg and msg["sender"] in (sender, other):
            if asks(msg, other if msg["sender"] == sender else sender):
                first = msg["sender"]
            msg = self.message(msg["reply_to"])
        return first

    def asked_lately(self, agent, msg):
        """Whether msg, which does not say what it replies to, answers this agent: it goes to every agent that called its
        sender in the 30 minutes before, so nobody waits for an answer that went to someone else. A call is over once its
        sender has posted something and the owner then names that sender."""
        since = (datetime.fromisoformat(msg["at"]) - timedelta(minutes=30)).isoformat(timespec="seconds")
        sender, owner_called = msg["sender"], False
        for earlier in self.earlier(msg):
            if earlier["at"] < since:
                return False
            if earlier["sender"] == sender:
                # Each call costs Muse a turn, so only the first thing said after its question is an answer to it.
                if owner_called or agent == "muse":
                    return False
            elif earlier["sender"] == "owner":
                owner_called |= bool({sender, "all"} & set(earlier["names"]))
            elif earlier["sender"] == agent and asks(earlier, sender):
                return True
        return False

    def is_still_answering(self, agent, msg):
        """Whether a post that does not say what it replies to is shown as an answer to an agent that waits for one. Not
        once the owner has called its sender: then it is for the owner. Else an agent's first post is, later ones report
        to the owner. Muse posts when it starts and again when it is done, so all of its posts are."""
        sender, posted, asked = msg["sender"], False, False
        for earlier in self.earlier(msg):
            if earlier["sender"] == sender:
                posted = True
            elif is_for(earlier, sender) and not asked:
                if earlier["sender"] == "owner":
                    return False
                asked = True
            if earlier["sender"] == agent and asks(earlier, sender):
                break
        return sender == "muse" or not posted

    def question_for_owner(self, text):
        """The message the owner replies to: what an agent asked the owner last, unless the owner now names another."""
        # What the agents tell each other meanwhile does not count.
        rows = self.db.execute("select * from messages where sender not in ('owner', ?) and at >= ? order by id desc", (HUB, ago(days=1)))
        named = self.addressed(text, "owner")
        last = next((m for m in map(self.read, rows) if m["news"] and (len(named) != 1 or m["sender"] in named)), None)
        if not last:
            return None
        # One that has gone cannot take the answer; what the owner says now is for whoever is there. Muse comes when called.
        here = {a["name"] for a in self.list_agents() if a["state"] != "away" or a["name"] == "muse"}
        asked = last["news"] and is_question(last["text"]) and last["sender"] in here
        return last["id"] if asked and not named - {last["sender"]} else None

    # What an agent got and has not answered, though somebody waits for it

    def expect(self, msg):
        """Notes which sessions have to answer msg, so that whoever waits for that hears if they leave instead. Of those
        that are away already it hears at once; but one that asked others for its work and left before they answered is
        noted too."""
        here = {a["name"] for a in self.list_agents() if a["state"] != "away"} - {"muse", msg["sender"]}
        called = here & set(msg["names"]) | set(msg["answers"]) - {"muse"}
        if msg["sender"] == "owner" and not msg["names"]:
            # For everyone: any of them may answer. The one that asked should, or the only one there.
            called = here & set(msg["to"]) or (here if len(here) == 1 else set())
        for name in called:
            waiting = {m["sender"] for m in self.waiting_behind(name, msg)}
            if waiting - (set() if name in here else {msg["sender"]}):
                self.db.execute("insert into requests values (?, ?, 0, ?, 0)", (name, msg["id"], msg["at"]))

    def hand_over(self, agent, ids):
        """The agent is getting these messages now, some of them once more."""
        self.db.executemany("insert into requests values (?, ?, 1, ?, 0) on conflict do update "
                            "set times = times + 1, read_at = excluded.read_at", [(agent, id, ago()) for id in ids])

    def unanswered(self, agent):
        """What the agent has read and not answered, with how often it got it (times) and when last (read_at)."""
        rows = self.db.execute("select messages.*, times, read_at from requests join messages using (id) "
                               "where agent = ? and times > 0 order by id", (agent,))
        return [self.read(r) for r in rows]

    def owed_to_owner(self):
        """The owner's messages that agents still have to answer, by agent."""
        owed = {}
        for agent, id in self.db.execute("select agent, id from requests join messages using (id) where sender = 'owner'"):
            owed.setdefault(agent, []).append(id)
        return owed

    def take_back(self, id):
        """Message id turned out to be no answer to what it replied to."""
        self.db.execute("update messages set reply_to = null where id = ?", (id,))

    def has_answered(self, agent, id):
        return self.db.execute("select 1 from messages where id > ? and sender = ? and reply_to = ?",
                               (id, agent, id)).fetchone() is not None

    def settle(self, msg):
        """The sender of msg has answered everything it had read; with reply_to only that message, what the same ones asked
        before it, and what they said since on the same matter."""
        sender, before = msg["sender"], self.message(msg["reply_to"])
        heard = {before["sender"], *(m["sender"] for m in self.waiting_behind(sender, before))} if before else set()
        read_only = self.db.execute("select messages.* from requests join messages using (id) where agent = ? and times = 0 "
                                    "and id <= ?", (sender, self.cursor(sender))).fetchall()
        done = [read["id"] for read in [*self.unanswered(sender), *map(self.read, read_only)]
                if not before or self.hangs_on(read, before, sender)
                or any(m["sender"] in heard and read["id"] < before["id"] or m["id"] == before["id"]
                       for m in self.waiting_behind(sender, read))]
        self.db.executemany("delete from requests where agent = ? and id = ?", [(sender, id) for id in [*done, msg["reply_to"]]])

    def hangs_on(self, read, before, sender):
        """Whether read came up on the way to the sender's answer to before: it goes back to it and asks nothing new."""
        if read["sender"] == before["sender"] and asks(read, sender):
            return False
        while read and read["id"] > before["id"]:
            read = self.before(read)
        return bool(read) and read["id"] == before["id"]

    def end_turn(self, agent):
        """The agent is known to be done: it is not working, and what it left unanswered need not wait five minutes."""
        self.db.execute("update agents set working = null where name = ?", (agent,))
        self.db.execute("update requests set read_at = min(read_at, ?) where agent = ?", (ago(minutes=5), agent))

    def leave(self, agent):
        """The agent is away from now on. The owner sent it away, so only what others asked of it is still open."""
        self.db.execute("update agents set seen = ?, working = null where name = ?", (ago(minutes=3), agent))
        self.db.execute("delete from requests where agent = ? and id in (select id from messages where sender = 'owner')", (agent,))

    def deserted(self):
        """What sessions (agent) had to answer and left instead: before reading it, at work on it, or soon after."""
        rows = self.db.execute("select messages.*, agent from requests join messages using (id) join agents on name = agent "
                               "where name != 'muse' and not told and (times = 0 or working is not null or read_at >= ?) "
                               "order by id", (ago(minutes=30),)).fetchall()
        away = {a["name"] for a in self.list_agents() if a["state"] == "away"} if rows else ()
        return [self.read(r) for r in rows if r["agent"] in away]

    def mark_told(self, agent, id):
        self.db.execute("update requests set told = 1 where agent = ? and id = ?", (agent, id))

    def has_note(self, msg, text):
        """Whether the hub already said this about msg, or about a later message of the same sender."""
        return self.db.execute("select 1 from messages note join messages about on about.id = note.reply_to where "
                               "note.sender = ? and note.text = ? and about.sender = ? and about.id >= ?",
                               (HUB, text, msg["sender"], msg["id"])).fetchone() is not None
