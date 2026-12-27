import hashlib
import json
import os
import re
import secrets
import sqlite3
from datetime import UTC, datetime, timedelta

from . import codex, pictures
from .process import alive, started

NAME = re.compile(r"[a-z0-9_-]{1,32}")
RESERVED = {"owner", "all", "you"}
# The AIs of the chat, all on the same level, and what the owner calls them. There is one Muse and one Pickle, whose names are
# these; of the other two each session is one, and the nickname means every one that is there.
MUSE, PICKLE, CLAUDE, CODEX = "muse", "pickle", "claude", "codex"
GUESTS = (MUSE, PICKLE)
NICKNAMES = {MUSE: ("muse", "뮤즈"), PICKLE: ("pickle", "피클"), CLAUDE: ("claude", "클로드"), CODEX: ("codex", "코덱스")}
# Signs the lines the hub itself writes in the chat. No agent can have this name.
HUB = "Agent Chat"
# The lookbehind keeps e-mail addresses such as x@all.com from waking agents; other scripts may touch the @.
MENTION = re.compile(r"(?<![A-Za-z0-9_./])@([a-z0-9_-]+)")
# Text in code or quotes never names anyone: a pasted log or a quoted message must not wake agents.
QUOTED = re.compile(r"```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)|`[^`\n]*`|^[ \t]*>[^\n]*", re.S | re.M)
# A question mark after a word, not the one inside a web address.
QUESTION = re.compile(r"[?\uff1f](?![A-Za-z0-9_/=&%-])")
# A question that only ends a message politely: nobody has to answer it.
CLOSING = re.compile(r"(?<!\S)(?:더|또|다른)\s+(?:필요한|궁금한|도와|도울|부탁|시키)[^.!?\n]{0,24}[?\uff1f]|\banything else\b[^.!?\n]{0,40}\?", re.I)
# What is nothing but thanks or praise calls nobody: one word of the first kind, and all others of the second.
THANKS = re.compile(r"고마(?:워|워요|웠어|웠어요)|고맙(?:다|습니다|네|네요)|감사(?:해|해요|합니다|드려요|드립니다)?|땡큐|수고(?:해|해요|하세요|했어|했어요|했다|하셨어요|하셨습니다|많았어|많았어요)?|"
                    r"잘했(?:어|어요|다|네|네요)|최고(?:야|다|예요|네|네요)?|완벽(?:해|해요|하다|하네|하네요|합니다)?|굿|나이스|thanks|thank|thx|great|perfect|awesome|excellent|nice|bravo")
AROUND_THANKS = re.compile(r"정말|진짜|너무|아주|다들|모두|역시|덕분에|덕분이야|오늘|오늘도|와+|우와|오+|ㅋ+|ㅎ+|you|so|very|really|much|all|everyone|job|work|a|lot|oh|wow|that|it|this|is|was|s")
# After a nickname that opens a message: nothing more of the word but -ya, -a or -nim, which call someone in Korean; and no "pickle.load".
CALLING = r"[\uc57c\uc544\ub2d8]?(?![\w'\u2019-]|\.\w)"

SCHEMA = """
create table if not exists agents(name text primary key, key_hash text not null, cursor integer not null,
    seen text, working text, aliases text, pid integer, began integer, folder text, task integer, kind text, session text, program text, born text);
create table if not exists messages(id integer primary key, sender text not null, text text not null,
    at text not null, reply_to integer, route text);
create index if not exists messages_by_sender on messages(sender);
create index if not exists messages_by_reply on messages(reply_to, sender);
create table if not exists requests(agent text not null, id integer not null, times integer not null,
    read_at text not null, told integer not null, primary key(agent, id));
create table if not exists pictures(id integer not null, n integer not null, path text not null, place text not null,
    copy text, small text, width integer, height integer, primary key(id, n));
create table if not exists meta(key text primary key, value text not null)
"""
# Columns that a chat of an older version does not have yet.
ADDED = {"agents": ("seen text", "working text", "aliases text", "pid integer", "began integer", "folder text", "task integer",
                    "kind text", "session text", "program text", "born text"),
         "messages": ("reply_to integer", "route text")}
# How many questions without a name may go back and forth about one request. After that they are politeness ("anything
# else?"), and two agents would answer each other forever.
MOST_ASKED_BACK = 4
# The same for all their questions within half an hour, also those with a name: real work asks less in that time.
MOST_ASKED = 12
NOBODY = {"names": [], "answers": [], "to": [], "news": False}
# How many days an agent's question to the owner is shown as open.
OPEN_DAYS = 3
# What stands under `told` of a request once a later answer may cover it: with the end of that turn it is over, unless the
# agent answers it by itself before.
COVERED = 2
# A line of a list.
ITEM = re.compile(r"\s*(?:[-*\u2022]|\d{1,2}[.)])\s")
# How many days what the owner wrote to an agent by name waits for it. What agents ask of each other is over after one.
OWNER_DAYS = 7


class Refused(Exception):
    """What an agent asked cannot be done; the text says why, and goes to the agent."""


def ago(**time):
    return (datetime.now(UTC) - timedelta(**time)).isoformat(timespec="seconds")


def runs(agent):
    """Whether the program of a session still has it open. True when unknown, as with Muse and Pickle."""
    return codex.is_open(agent) if agent["kind"] == CODEX else alive(agent["pid"])


def is_working(agent):
    """Whether an agent read a message meant for it and is not known to be done since. That may take a session four hours,
    if it still runs; of the others the end is not always seen, so it counts for 30 minutes."""
    longest = 4 if agent["pid"] or agent["kind"] == CODEX else 0.5
    return bool(agent["working"]) and agent["working"] >= ago(hours=longest) and runs(agent)


def hash_key(key):
    return hashlib.sha256(key.encode()).hexdigest()


def is_question(text):
    return bool(QUESTION.search(QUOTED.sub(" ", text)))


def ends_with_question(text):
    """Whether a message leaves a question open. One further up in a report ("Why did it fail? The port was taken.") does
    not count, and neither does "anything else?". What there is to choose from may follow as a list."""
    lines = CLOSING.sub(" ", QUOTED.sub(" ", text)).strip().split("\n")
    while len(lines) > 1 and (not lines[-1].strip() or ITEM.match(lines[-1]) and not QUESTION.search(lines[-1])):
        lines.pop()
    last = "\n".join(lines).strip().split("\n\n")[-1]
    asked = [m.end() for m in QUESTION.finditer(last)]
    return bool(asked) and len(last) - asked[-1] <= 160


def is_thanks(text):
    """Whether a message only thanks or praises. In doubt it does not: a request must never pass for that."""
    words = re.findall(r"[^\W_]+", MENTION.sub(" ", text.lower().replace("well done", "great")))
    return len(words) <= 12 and any(map(THANKS.fullmatch, words)) and all(THANKS.fullmatch(w) or AROUND_THANKS.fullmatch(w) for w in words)


def asks_owner(text):
    """Whether a message turns to the owner by name and asks: then no agent has to answer it."""
    return "owner" in MENTION.findall(QUOTED.sub(" ", text.lower())) and is_question(text)


def is_for_anyone(msg):
    """Whether the owner says this to nobody in particular. Everyone gets it, and one answer is enough."""
    return msg["sender"] == "owner" and not msg["to"]


def is_for(msg, agent):
    """Whether msg speaks to this agent. What the owner says without a name is for the one whose question it
    answers, else for everyone."""
    return bool({agent, "all"} & set(msg["names"])) or (
        msg["sender"] == "owner" and not msg["names"] and (agent in msg["to"] or not msg["to"]))


def gives(msg, agent):
    """Whether msg only hands the agent what it asked for ("@web here is the logo"), and wants nothing back."""
    return bool(msg["reply_to"]) and agent in msg["answers"] and not is_question(msg["text"])


def wants(msg, agent):
    """Whether msg wants something from this agent."""
    return is_for(msg, agent) and not gives(msg, agent) and not msg.get("polite") and not msg.get("thanks")


def concerns(msg, agent):
    """Whether msg is for this agent or goes back to it. It is handed nothing else: the rest would only fill its memory, and
    what Muse and Pickle read leaves this Mac."""
    return bool({agent, "all"} & {*msg["names"], *msg["answers"], *msg["to"]}) or is_for_anyone(msg)


def asks(msg, agent):
    """Whether what the agent says in reply to msg is an answer that its sender waits for: msg wants something from it,
    or asks it back without a name."""
    return wants(msg, agent) or (
        not msg["names"] and not msg.get("polite") and agent in msg["answers"] and is_question(msg["text"]))


def is_request(msg):
    """Whether msg wants something from anyone."""
    return is_question(msg["text"]) or any(wants(msg, name) for name in msg["names"])


class Store:
    def __init__(self, path):
        # Whether an agent comes when it is called. The hub knows more than that it was heard from lately.
        self.comes = lambda agent, is_heard: is_heard
        # Whether it is a closed session that the app opens for this message.
        self.opens = lambda agent, msg: False
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        # Deleted messages (Clear Chat History) are overwritten on disk, not just unlinked.
        self.db.execute("pragma secure_delete = on")
        with self.db:
            # One at a time: a session may open the chat of an older version in the same moment as the hub.
            self.db.execute("begin immediate")
            tables, indexes = [], []
            for statement in SCHEMA.split(";"):
                (indexes if "create index" in statement else tables).append(statement)
            for statement in tables:
                self.db.execute(statement)
            for table, columns in ADDED.items():
                there = {r["name"] for r in self.db.execute(f"pragma table_info({table})")}
                for column in columns:
                    if column.split()[0] not in there:
                        self.db.execute(f"alter table {table} add column {column}")
            for statement in indexes:
                self.db.execute(statement)
            # Before Codex came, all sessions were Claude Code's.
            self.db.execute("update agents set kind = iif(name in (?, ?), name, ?) where kind is null", (*GUESTS, CLAUDE))
            for row in self.db.execute("select * from messages where route is null order by id").fetchall():
                self.set_route(dict(row))
            if not self.meta("pictures_found"):
                for id, text in self.db.execute("select id, text from messages").fetchall():
                    self.add_pictures(id, text)
                self.set_meta("pictures_found", "yes")

    # Agents

    def add_agent(self, name, kind=None):
        if not NAME.fullmatch(name) or name in RESERVED:
            raise ValueError(f"Invalid name {name!r}: use 1-32 of a-z 0-9 _ -, not 'owner', 'all' or 'you'.")
        if self.has_agent(name):
            raise ValueError(f"Agent {name!r} already exists.")
        key = "ac_" + secrets.token_urlsafe(32)
        # A new agent starts after the existing history.
        self.db.execute("insert into agents(name, key_hash, kind, cursor, began) select ?, ?, ?, newest, newest from "
                        "(select coalesce(max(id), 0) as newest from messages)",
                        (name, hash_key(key), kind or (name if name in GUESTS else CLAUDE)))
        return key

    def renew_key(self, name):
        key = "ac_" + secrets.token_urlsafe(32)
        self.db.execute("update agents set key_hash = ? where name = ?", (hash_key(key), name))
        return key

    def remove_agent(self, name):
        # What it had read was its: the next new one does not get it again.
        row = self.row(name)
        if row and row["cursor"] > (row["began"] or 0):
            self.set_meta("read_by_removed", str(max(row["cursor"], self.number("read_by_removed"))))
        self.db.execute("delete from agents where name = ?", (name,))
        self.db.execute("delete from requests where agent = ? or agent = 'owner' and id in (select id from messages where sender = ?)",
                        (name, name))

    def has_agent(self, name):
        return self.db.execute("select 1 from agents where name = ?", (name,)).fetchone() is not None

    def find_agent(self, key):
        row = self.db.execute("select name from agents where key_hash = ?", (hash_key(key),)).fetchone()
        return row["name"] if row else None

    def mark_seen(self, name):
        # Waiting sessions call every few seconds; writing once in 30 seconds is enough to know they listen. One that has just
        # left (no key) stays away.
        self.db.execute("update agents set seen = ? where name = ? and key_hash != '' and (seen is null or seen < ?)",
                        (ago(), name, ago(seconds=30)))

    def set_never_seen(self, name):
        self.db.execute("update agents set seen = null where name = ?", (name,))

    def set_working(self, name, working):
        """Returns whether the state changed."""
        if not working:
            self.forget_covered(name)
        value = ago() if working else None
        return self.db.execute("update agents set working = ? where name = ? and working is not ?",
                               (value, name, value)).rowcount > 0

    def set_task(self, name, id):
        """Notes what the agent was asked last. An answer to a question of its own is no new task: it goes on with the old one."""
        self.db.execute("update agents set task = ? where name = ?", (id, name))

    def is_answering(self, name):
        """Whether the agent took a request and has posted nothing since."""
        row = self.db.execute("select * from agents where name = ? and working is not null", (name,)).fetchone()
        return row is not None and not self.has_posted_since(row)

    def has_posted_since(self, agent):
        """Whether the agent has posted since it took a request, more than that it is at work."""
        return self.db.execute("select 1 from messages where sender = ? and at >= ? and route not like '%\"progress\"%'",
                               (agent["name"], agent["working"])).fetchone() is not None

    def set_aliases(self, name, aliases):
        self.db.execute("update agents set aliases = ? where name = ?", (" ".join(aliases) or None, name))

    def nicknames(self):
        """What agents answer to besides their names, written in any language: whom each means (who), and whether the owner may
        leave out its @ at the start of a message (opens). Two sessions in one folder have the same; it means the one that is
        there. "claude" and "codex" mean all of that kind that are there, or else the one that was last."""
        # Those that are there come last, and of the others the one that was there last.
        agents = sorted(self.list_agents(), key=lambda a: (a["state"] != "away", a["seen"] or ""))
        # A folder's name is often a common word, so as a nickname it always needs the @.
        found = {alias: {"who": {a["name"]}, "opens": a["kind"] in GUESTS} for a in agents for alias in a["aliases"]}
        for kind, nicks in NICKNAMES.items():
            same = [a for a in agents if a["kind"] == kind]
            meant = {a["name"] for a in same if a["state"] != "away"} or {a["name"] for a in same[-1:]}
            # A session may have such a name itself.
            found |= {nick: {"who": meant, "opens": True} for nick in nicks if meant and (kind in GUESTS or not self.has_agent(nick))}
        return found

    def rows(self):
        return [dict(r) for r in self.db.execute("select * from agents order by rowid")]

    def row(self, name):
        """An agent as it is noted here, without its state."""
        return next((r for r in self.rows() if r["name"] == name), None)

    def kind(self, name):
        row = self.db.execute("select kind from agents where name = ?", (name,)).fetchone()
        return row["kind"] if row else None

    def pid(self, name):
        row = self.db.execute("select pid from agents where name = ?", (name,)).fetchone()
        return row["pid"] if row else None

    def set_session(self, name, kind, session, program=None):
        """Notes which session of Claude Code or Codex an agent is; program: what the app needs to call it (as JSON)."""
        self.db.execute("update agents set kind = ?, session = ?, program = ? where name = ?", (kind, session, program, name))

    def set_process(self, name, pid, program=None):
        """Notes in which process a session runs; program as above, if that may have changed."""
        if pid != self.pid(name):
            # Another program may get the number later, but not with the same beginning.
            self.db.execute("update agents set born = ? where name = ?", (started(pid) if pid else None, name))
        self.db.execute("update agents set pid = ?, program = coalesce(?, program) where name = ? and (pid is not ? or ? is not null)",
                        (pid, program, name, pid, program))

    def set_folder(self, name, folder):
        self.db.execute("update agents set folder = ? where name = ?", (folder, name))

    def note_boot(self, boot):
        """Once the Mac has started anew, no session of before runs, though another program may have its number by now."""
        if self.meta("boot") not in ("", boot):
            self.db.execute("update agents set pid = null, working = null where pid is not null")
            self.set_meta("opened", "")
        self.set_meta("boot", boot)

    def slept(self, seconds):
        """The Mac slept, or the app was closed, for so long. Nobody could work or answer meanwhile, so it counts for
        nothing: who was at work still is, and what waited for an answer still does."""
        def later(at):
            return at and (datetime.fromisoformat(at) + timedelta(seconds=seconds)).isoformat(timespec="seconds")

        with self.db:
            self.db.execute("begin immediate")
            for agent in self.db.execute("select * from agents").fetchall():
                working = agent["working"] if self.has_posted_since(agent) else later(agent["working"])
                self.db.execute("update agents set seen = ?, working = ? where name = ?", (later(agent["seen"]), working, agent["name"]))
            for agent, id, read_at in self.db.execute("select agent, id, read_at from requests").fetchall():
                self.db.execute("update requests set read_at = ? where agent = ? and id = ?", (later(read_at), agent, id))

    def list_agents(self):
        return [{"name": r["name"], "kind": r["kind"], "state": self.state(r), "seen": r["seen"], "read_upto": r["cursor"],
                 "began": r["began"] or 0, "folder": r["folder"], "aliases": (r["aliases"] or "").split(),
                 "working_since": r["working"], "task": r["task"], "left": not r["key_hash"]}
                for r in self.rows()]

    def state(self, agent):
        """working; listening: it comes when it is called; or away."""
        if not agent["key_hash"] or not runs(agent):
            return "away"
        seen = agent["seen"] or ""
        # One that answered half an hour ago and gave no sign since (the owner stopped it, say) hears nothing.
        if is_working(agent) and not (seen < ago(minutes=30) and self.has_posted_since(agent)):
            return "working"
        # Waiting sessions call the hub every few seconds.
        return "listening" if self.comes(agent, seen >= ago(minutes=2)) else "away"

    # Messages

    def add_message(self, sender, text, reply_to=None, progress=False, sizes=None):
        """Posts a message. Whom it is for is worked out here, once, and kept with it. progress only says that the sender
        is at work: it answers nothing and calls nobody. sizes: how large its pictures are, by path, as far as the sender knows."""
        with self.db:
            self.db.execute("begin immediate")
            if sender == "owner":
                # The owner may answer one message, or none (0). Without a word on that it is worked out here.
                answered = self.message(reply_to)
                if not answered or answered["sender"] in ("owner", HUB):
                    reply_to = None if reply_to == 0 else self.question_for_owner(text)
            msg = {"sender": sender, "text": text, "at": ago(), "reply_to": reply_to}
            msg["id"] = self.db.execute("insert into messages(sender, text, at, reply_to) "
                                        "values (:sender, :text, :at, :reply_to)", msg).lastrowid
            msg |= self.set_route(msg)
            if progress:
                msg |= {"reply_to": None, "names": [], "answers": [], "news": False}
                self.db.execute("update messages set reply_to = null, route = ? where id = ?",
                                (json.dumps({key: msg[key] for key in NOBODY} | {"progress": True}), msg["id"]))
                self.still_at_it(sender)
            elif sender != HUB:
                if sender != "owner" and (covered := self.settle(msg)):
                    msg["covers"] = covered
                self.expect(msg)
                self.ask_owner(msg)
            self.add_pictures(msg["id"], text, sizes or {})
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

    def read_messages(self, limit, before=None, since=None):
        """The latest messages, or the latest before an id; with since, at least those from that id on. Oldest first."""
        # Clearing the chat hides older messages; ids keep counting so every agent's cursor stays valid.
        rows = self.db.execute("select * from (select * from messages where id > ? and id < ? order by id desc limit ?) "
                               "order by id", (self.number("cleared_after"), before or 2 ** 62, limit if since is None else max(
                                   limit, (before or 2 ** 62) - since) if before else limit))
        return [self.read(r) for r in rows]

    def read_after(self, id, limit):
        """The messages after this one; None if it is not in the chat any more, or more than the limit came since."""
        rows = self.db.execute("select * from messages where id > ? and id >= ? order by id limit ?", (self.number("cleared_after"), id, limit + 2)).fetchall()
        return [self.read(r) for r in rows[1:]] if rows and rows[0]["id"] == id and len(rows) < limit + 2 else None

    def newest(self):
        """The id of the last message, 0 if there is none."""
        row = self.db.execute("select max(id) as id from messages where id > ?", (self.number("cleared_after"),)).fetchone()
        return row["id"] or 0

    def has_before(self, id):
        return self.db.execute("select 1 from messages where id > ? and id < ?", (self.number("cleared_after"), id)).fetchone() is not None

    def search(self, text, limit):
        """The messages that hold all these words, oldest first: the latest that the owner wrote or was told, and the latest
        that the agents told each other, each up to the limit. What an agent wrote is found by its name, too, and by all that the
        owner calls it."""
        words, wanted, values = text.split()[:8], "", []
        for word in words:
            like = re.sub(r"([\\%_])", r"\\\1", word)
            wanted += f" and (text like ? escape '\\' or sender like ? escape '\\'{self.written_by(word)})"
            values += [f"%{like}%", f"{like}%"]
        found = []
        for is_owners in (1, 0):
            found += self.db.execute(f"select * from messages where id > ? and text != ''{wanted}"
                                     " and (sender = 'owner' or route like '%\"news\": true%' or route like '%\"to\": []%') = ?"
                                     " order by id desc limit ?", (self.number("cleared_after"), *values, is_owners, limit))
        return sorted(map(self.read, found), key=lambda m: m["id"])

    def written_by(self, word):
        """SQL for the messages of those whom the owner calls so, in any language and also if it is only begun."""
        def begins(names):
            return any(name.lower() == word.lower() or len(word) > 1 and name.lower().startswith(word.lower()) for name in names)
        codex_wrote = f"route like '%\"kind\": \"{CODEX}\"%'"
        by = {CODEX: codex_wrote, CLAUDE: f"sender not in ('owner', '{HUB}', '{MUSE}', '{PICKLE}') and not {codex_wrote}"}
        who = [by.get(kind, f"sender = '{kind}'") for kind, nicks in NICKNAMES.items() if begins(nicks)]
        # Their names are plain letters (NAME).
        return "".join(f" or {one}" for one in who + [f"sender = '{a['name']}'" for a in self.list_agents() if begins(a["aliases"])])

    def pictures_for(self, ids):
        """The messages that answer one of these with a picture, oldest first."""
        rows = self.db.execute(f"select * from messages where reply_to in ({', '.join('?' * len(ids))}) and id in (select id from pictures) "
                               "order by id", ids)
        return [self.read(r) for r in rows]

    def cursor(self, agent):
        row = self.db.execute("select cursor from agents where name = ?", (agent,)).fetchone()
        return row["cursor"] if row else 0

    def read_new(self, agent, after=0):
        """Unread messages from others; with after, only those past that id."""
        rows = self.db.execute("select * from messages where id > max((select cursor from agents where name = ?), ?) "
                               "and sender != ? order by id", (agent, after, agent))
        return [self.read(r) for r in rows]

    def count_after(self, id):
        return self.db.execute("select count(*) from messages where id > ?", (id,)).fetchone()[0]

    def mark_read(self, agent, upto=None):
        self.db.execute("update agents set cursor = coalesce(?, (select max(id) from messages), 0) where name = ?", (upto, agent))

    def clear(self, unread=()):
        """Deletes the history. What an agent is still at work on for another stays without its text, as do these unread
        messages, so that whoever waits for an answer gets it, or can be told."""
        with self.db:
            self.db.execute("begin immediate")
            newest = self.db.execute("select max(id) from messages").fetchone()[0] or 0
            self.db.execute("delete from requests where agent = 'owner' or times = 0 or id in (select id from messages where sender = 'owner')")
            kept = set()
            for msg in map(self.message, [*unread, *(r["id"] for r in self.db.execute("select id from requests"))]):
                while msg and msg["id"] not in kept:
                    kept.add(msg["id"])
                    msg = self.before(msg)
            self.set_meta("cleared_after", str(newest))
            # Agents start after the cleared history too, so nobody answers what the owner no longer sees.
            self.db.execute("update agents set cursor = ?", (newest,))
            self.db.execute("delete from pictures")
            # The newest row stays as well, so ids keep counting upward.
            for id, text in self.db.execute("select id, text from messages").fetchall():
                if id in kept or id == newest:
                    # Whether it asked something tells whom an answer to it is for.
                    self.db.execute("update messages set text = ? where id = ?", ("?" if id in kept and is_question(text) else "", id))
                else:
                    self.db.execute("delete from messages where id = ?", (id,))

    def number(self, key):
        return int(self.meta(key) or 0)

    def meta(self, key):
        row = self.db.execute("select value from meta where key = ?", (key,)).fetchone()
        return row["value"] if row else ""

    def set_meta(self, key, value):
        self.db.execute("insert or replace into meta values (?, ?)", (key, value))

    def start_fresh(self, agent, new=False):
        """A new session skips the history, but gets what still waits for it: from the last day, what names it, what the
        session before it read and never answered, and what the owner said to everyone that nobody has taken. So the
        owner may write before anyone is there. What the owner wrote to it by name waits for a week."""
        yesterday, last_week = ago(days=1), ago(days=OWNER_DAYS)
        after = max(self.number("cleared_after"), self.number("read_by_removed")) if new else self.cursor(agent)
        recent = self.db.execute("select * from messages where id > ? and at >= ? and (at >= ? or sender = 'owner') order by id",
                                 (after, last_week, yesterday)).fetchall()
        waiting = [m["id"] for m in map(self.read, recent) if agent in (*m["names"], *m["answers"], *m["to"])
                   or m["sender"] == "owner" and m["at"] >= yesterday and is_for(m, agent) and not self.is_taken(m, agent)]
        self.mark_read(agent)
        if waiting:
            self.db.execute("update agents set cursor = ? where name = ?", (waiting[0] - 1, agent))
        self.db.execute("update agents set began = cursor, working = null where name = ?", (agent,))
        self.remind(agent)

    def remind(self, agent):
        """The agent is back: what it read and never answered comes once more, and at once, unless it is long over."""
        self.db.execute("delete from requests where agent = ? and id in (select id from messages where at < iif(sender = 'owner', ?, ?))",
                        (agent, ago(days=OWNER_DAYS), ago(days=1)))
        self.forget_covered(agent)
        self.db.execute("update requests set times = min(times, 1), read_at = ?, told = 0 where agent = ?", (ago(minutes=5), agent))

    def first_answer(self, id, but):
        """The first answer to message id that is not of this agent."""
        row = self.db.execute("select * from messages where reply_to = ? and sender not in ('owner', ?, ?) order by id limit 1",
                              (id, HUB, but)).fetchone()
        return self.read(row) if row else None

    def taken_by(self, id, agent):
        """Which other agent has answered message id, or has it to do."""
        if answer := self.first_answer(id, agent):
            return answer["sender"]
        row = self.db.execute("select agent from requests where id = ? and times > 0 and agent not in ('owner', ?)", (id, agent)).fetchone()
        return row["agent"] if row else None

    def take(self, agent, id):
        """The agent takes on what the owner said to everyone."""
        self.db.execute("insert into requests values (?, ?, 1, ?, 0) on conflict do update set times = 1", (agent, id, ago()))
        self.leave_it(agent, id)

    def leave_it(self, agent, id):
        """The agent has or answers what the owner said to everyone, so nobody else has to who has not even read it."""
        self.db.execute("delete from requests where id = ? and times = 0 and agent not in ('owner', ?)", (id, agent))

    def assign(self, agent, id):
        """The agent gets what the owner said to everyone once more, and now it alone has to answer."""
        self.db.execute("insert or ignore into requests values (?, ?, 1, ?, 0)", (agent, id, ago(minutes=5)))

    def left_lying(self):
        """What the owner said to everyone in the last hours that nobody has answered, taken on, or been told about."""
        rows = self.db.execute(
            "select * from messages m where sender = 'owner' and id > ? and at >= ? "
            "and not exists (select 1 from requests where id = m.id) and not exists (select 1 from messages n where n.reply_to = m.id) "
            "order by id", (self.number("cleared_after"), ago(hours=6)))
        msgs = [m for m in map(self.read, rows) if is_for_anyone(m) and not m.get("thanks")]
        if not msgs:
            return []
        # A report to the owner that names no message may be the answer.
        later = self.db.execute("select * from messages where id > ? and sender not in ('owner', ?) and reply_to is null", (msgs[0]["id"], HUB))
        told = max((m["id"] for m in map(self.read, later) if m["news"]), default=0)
        return [m for m in msgs if m["id"] > told]

    def is_taken(self, msg, agent):
        """Whether another agent has msg to do, or any has posted since: none can without reading what the owner wrote."""
        return self.taken_by(msg["id"], agent) is not None or self.db.execute(
            "select 1 from messages where id > ? and sender not in ('owner', ?, ?)", (msg["id"], HUB, agent)).fetchone() is not None

    # The pictures in them

    def add_pictures(self, id, text, sizes={}):
        for n, path in enumerate(pictures.find(text)):
            place = pictures.place(path)
            width, height = sizes.get(path) or (None if place else pictures.size(path)) or (None, None)
            self.db.execute("insert or ignore into pictures(id, n, path, place, width, height) values (?, ?, ?, ?, ?, ?)",
                            (id, n, os.path.expanduser(path), place, width, height))

    def pictures(self, first, last):
        """The pictures of the messages from one id to another, by message; without those that are known not to be there."""
        found = {}
        for r in self.db.execute("select * from pictures where id between ? and ? and copy is not '' order by id, n", (first, last)):
            found.setdefault(r["id"], []).append({key: r[key] for key in ("n", "path", "copy", "small", "width", "height")})
        return found

    def picture(self, id, n):
        row = self.db.execute("select * from pictures where id = ? and n = ?", (id, n)).fetchone()
        return dict(row) if row else None

    def all_pictures(self, limit, before=None):
        """The pictures of the whole chat, the latest first, up to about this many; each message with all of its own."""
        rows = self.db.execute("select messages.*, n, path, copy, small, width, height from pictures join messages using (id) "
                               "where copy is not '' and id < ? order by id desc, n", (before or 2 ** 62,))
        found = []
        for row in rows:
            if len(found) >= limit and found[-1]["id"] != row["id"]:
                break
            found.append(self.read(row))
        return found

    def missing_pictures(self, place):
        """Those in this place that nobody has copied yet, the latest first."""
        return [dict(r) for r in self.db.execute(
            "select id, n, path from pictures where copy is null and place = ? order by id desc, n", (place,))]

    def set_picture(self, id, n, found):
        """Notes the copy of a picture, or that it is not there."""
        found = found or {"copy": "", "small": None, "width": None, "height": None}
        self.db.execute("update pictures set copy = :copy, small = :small, width = :width, height = :height "
                        "where id = :id and n = :n", {**found, "id": id, "n": n})

    def copies(self):
        """The files of all copies, the latest first."""
        return [name for r in self.db.execute("select copy, small from pictures where copy > '' order by id desc, n") for name in r]

    # Whom a message is for

    def addressed(self, text, sender):
        """Who a message names: @name, @nickname or @all anywhere outside code and quotes. The owner may leave out the @
        of a nickname that opens the message ("muse, draw a cat"). Elsewhere it only talks about its agent: "make a
        page, with a logo from muse" is for the session that makes the page."""
        text = QUOTED.sub(" ", text.lower())
        known = {r["name"] for r in self.db.execute("select name from agents")} | {"all", *GUESTS}
        # Only real names count: a typo such as @muze names nobody. What was meant for a Muse that left stays its.
        names = set(MENTION.findall(text)) & known
        may_open = sender == "owner" and not names
        for called, meant in self.nicknames().items():
            nick = re.escape(called.lower())
            end = r"(?![a-z0-9_-])" if called[-1].isascii() else ""
            if re.search(rf"(?<![\w@])@{nick}{end}", text) or may_open and meant["opens"] and re.match(rf"\s*{nick}{CALLING}", text):
                names |= meant["who"]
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
            if names and before:
                # An answer to one agent that names another as well is for both.
                names.add(before["sender"])
            to = names or ({before["sender"]} if before else set())
        elif sender == HUB:
            # Why there is no answer, for the one that asked. Only the owner can let two agents go on that have asked each
            # other too much.
            if before:
                answers, news = {before["sender"]} & agents, before["sender"] == "owner" or bool(before.get("polite"))
                to = {*before["names"], *before["answers"]} - {"all"} | answers
        else:
            names = self.addressed(msg["text"], sender) - {sender}
            if before:
                waiting = [m for m in self.waiting_behind(sender, before) if m["sender"] in agents]
                answers = {m["sender"] for m in waiting}
                if names and is_question(msg["text"]) or asks_owner(msg["text"]):
                    # It asks someone else on the way to its answer.
                    answers &= names
                if before["sender"] != sender and not asks(before, sender) and self.opener(before, sender) == sender:
                    # It had asked, and got its answer: whom it names now, it asks for something new. One that was asked first
                    # hands over its result.
                    answers -= names
                to = names | answers | {before["sender"]} & agents
                # What no agent waits for is news as well: it may be the work itself.
                news = before["sender"] == "owner" or not waiting
            else:
                # A message that names someone else is for them, not an answer to this agent.
                # What it had read and not answered is settled by this, however long ago that was.
                open = {m["sender"] for read in self.unanswered(sender) for m in self.waiting_behind(sender, read)}
                answers = {a for a in agents if not names - {a} and (a in open or self.asked_lately(a, msg))} if (
                    not asks_owner(msg["text"])) else set()
                shown = {a for a in answers if self.is_still_answering(a, msg)}
                to, news = names | shown, not shown
            # What opens with an agent's name is for that agent alone; a report may name one later, to hand on work.
            opening = "".join(msg["text"].split(None, 1)[:1])
            news = news and not self.addressed(opening, sender) or "all" in names or (
                "owner" in MENTION.findall(QUOTED.sub(" ", msg["text"].lower())))
        polite = sender not in ("owner", HUB) and self.is_polite(msg | {"names": names, "answers": answers})
        route = {"names": sorted(names), "answers": sorted(answers), "to": ["all"] if "all" in to else sorted(to), "news": news}
        if polite:
            route["polite"] = True
        # "Thank you" on a question may still mean yes.
        if is_thanks(msg["text"]) and not (before and is_question(before["text"])):
            route["thanks"] = True
        # The page shows its face also once it has left the list, and then its name may be another's.
        if self.kind(sender) == CODEX:
            route["kind"] = CODEX
        self.db.execute("update messages set route = ? where id = ?", (json.dumps(route), msg["id"]))
        return route

    def is_polite(self, msg):
        """Whether msg asks back once too often: the agents have asked each other enough about the same request since the
        owner last spoke to either of them. A question on a result that was handed over is work, not politeness."""
        if not is_question(msg["text"]):
            return False
        before = self.before(msg)
        two = {msg["sender"], before["sender"]} if before else set()
        since = (datetime.fromisoformat(msg["at"]) - timedelta(minutes=30)).isoformat(timespec="seconds")
        told = next((m["id"] for m in self.earlier(msg) if m["at"] < since or m["sender"] == "owner" and (
            two & {*m["names"], *m["to"]} or not m["to"] or "all" in m["names"])), 0)
        back, unnamed, asked = 0, True, 0
        while msg and msg["sender"] in two - {"owner", HUB}:
            before = self.before(msg)
            unnamed = unnamed and not msg["names"]
            asks_now = is_question(msg["text"]) and not (before and gives(before, msg["sender"]))
            back += unnamed and asks_now and bool(msg["answers"])
            asked += asks_now and msg["id"] > told
            if back > MOST_ASKED_BACK or asked > MOST_ASKED:
                return True
            msg = before
        return False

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
        # The hub's own line says who gave no answer; that one waits for nothing more.
        silent = set(msg["to"]) - set(msg["answers"]) if msg and msg["sender"] == HUB else ()
        while msg:
            before = self.before(msg)
            if msg["sender"] != sender:
                start = False
                if asks(msg, sender) and msg["sender"] not in silent:
                    waiting.append(msg)
                if not before or before["sender"] != sender:
                    break
            elif not start and not is_request(msg):
                break
            msg = before
        return waiting

    def owed(self, agent, msg):
        """Who waits for what the agent makes of msg. The sender of a polite question gets what comes, but waits for
        nothing."""
        return [m for m in self.waiting_behind(agent, msg) if not (msg.get("polite") and m["sender"] == msg["sender"])]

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
        sender has posted something and the owner then names that sender, or once that agent got two answers ("on it", then
        the result)."""
        since = (datetime.fromisoformat(msg["at"]) - timedelta(minutes=30)).isoformat(timespec="seconds")
        sender, owner_called, answered = msg["sender"], False, 0
        for earlier in self.earlier(msg):
            if earlier["at"] < since:
                return False
            if earlier["sender"] == sender:
                if owner_called:
                    return False
                answered += agent in earlier["answers"]
            elif earlier["sender"] == "owner":
                owner_called |= bool({sender, "all"} & set(earlier["names"]))
            elif earlier["sender"] == agent and asks(earlier, sender):
                return answered < 2
        return False

    def is_still_answering(self, agent, msg):
        """Whether a post that does not say what it replies to is shown as an answer to an agent that waits for one. Not
        once the owner has called its sender: then it is for the owner. Else an agent's first post is, later ones report
        to the owner."""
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
        return not posted

    def question_for_owner(self, text):
        """The message the owner replies to, when the page does not say: what an agent asked the owner last, unless the owner
        now names another."""
        # What the agents tell each other meanwhile does not count.
        rows = self.db.execute("select * from messages where sender not in ('owner', ?) and id > ? and at >= ? order by id desc",
                               (HUB, self.number("cleared_after"), ago(days=1)))
        named = self.addressed(text, "owner")
        last = next((m for m in map(self.read, rows) if m["news"] and (len(named) != 1 or m["sender"] in named)), None)
        if not last:
            return None
        if not ends_with_question(last["text"]) or self.is_dropped(last["id"]) or named - {last["sender"]}:
            return None
        # One that has gone cannot take the answer; what the owner says now without a name is for whoever is there.
        here = {a["name"] for a in self.list_agents() if a["state"] != "away"}
        return last["id"] if named or last["sender"] in here else None

    # What waits for an answer from the owner

    def ask_owner(self, msg):
        """Notes a question to the owner. It is open until the owner writes to the one that asked, or that one says
        something new to the owner."""
        if msg["sender"] == "owner":
            heard = set(msg["names"]) | set(msg["to"])
            self.db.execute("delete from requests where agent = 'owner' and told = 1 and id in (select id from messages "
                            f"where ? or sender in ({', '.join('?' * len(heard))}))", ("all" in heard, *heard))
        elif msg["news"]:
            self.db.execute("delete from requests where agent = 'owner' and id in (select id from messages where sender = ?)",
                            (msg["sender"],))
            if ends_with_question(msg["text"]):
                self.db.execute("insert into requests values ('owner', ?, 1, ?, 1)", (msg["id"], msg["at"]))

    def open_questions(self):
        """The ids of the agents' questions that the owner has not answered."""
        return [r["id"] for r in self.db.execute("select id from requests where agent = 'owner' and told = 1 and read_at >= ? "
                                                 "order by id", (ago(days=OPEN_DAYS),))]

    def drop_question(self, id, undo=False):
        """The owner does not want to answer it, so what they say next is no answer to it either. undo: they do after all."""
        return self.db.execute("update requests set told = ? where agent = 'owner' and id = ?", (1 if undo else 2, id)).rowcount > 0

    def is_settled(self, id):
        """Whether it was a question to the owner that waits for no answer any more, or went with the chat that was cleared."""
        msg = self.message(id)
        return not msg or id <= self.number("cleared_after") or msg["news"] and ends_with_question(msg["text"]) and id not in self.open_questions()

    def is_dropped(self, id):
        return self.db.execute("select 1 from requests where agent = 'owner' and id = ? and told = 2", (id,)).fetchone() is not None

    # What an agent got and has not answered, though somebody waits for it

    def expect(self, msg):
        """Notes who has to answer msg, so that whoever waits for that hears if they leave instead. Of those that are away
        already it hears at once; but one that asked others for its work and left before they answered is noted too."""
        here = {a["name"] for a in self.list_agents() if a["state"] != "away"} - {msg["sender"]}
        # A closed session that the app opens for this comes as well.
        come = here | {r["name"] for r in self.rows() if self.opens(r, msg)} - {msg["sender"]}
        called = come & set(msg["names"]) | set(msg["answers"])
        if msg["sender"] == "owner" and "all" in msg["names"]:
            called = come
        elif msg["sender"] == "owner" and not msg["names"]:
            # The one that asked, or the only one there. Of several, any may answer.
            called = come & set(msg["to"]) or (here if len(here) == 1 else set())
        for name in called:
            waiting = {m["sender"] for m in self.owed(name, msg)}
            if waiting - (set() if name in come else {msg["sender"]}):
                self.db.execute("insert into requests values (?, ?, 0, ?, 0)", (name, msg["id"], msg["at"]))

    def hand_over(self, agent, ids):
        """The agent is getting these messages now, some of them once more."""
        with self.db:
            self.db.execute("begin immediate")
            self.db.executemany("insert into requests values (?, ?, 1, ?, 0) on conflict do update "
                                "set times = times + 1, read_at = excluded.read_at, told = 0", [(agent, id, ago()) for id in ids])

    def still_at_it(self, agent):
        """The agent has given a sign, so what it has open comes once more only if nothing comes after that either."""
        self.db.execute("update requests set times = 1, read_at = ? where agent = ? and times > 0", (ago(), agent))

    def give_back(self, agent, cursor, ids):
        """What the agent took never reached it, so it is new again."""
        with self.db:
            self.db.execute("begin immediate")
            self.db.execute("update agents set cursor = min(cursor, ?), working = null, seen = null where name = ?", (cursor, agent))
            self.db.executemany("update requests set times = max(times - 1, 0) where agent = ? and id = ?", [(agent, id) for id in ids])

    def unanswered(self, agent):
        """What the agent has read in the last day and not answered, with how often it got it (times), when last (read_at),
        whether those who wait have heard that no answer comes (told), and whether the owner has deleted it since (cleared)."""
        rows = self.db.execute("select messages.*, times, read_at, told, id <= ? as cleared from requests join messages using (id) "
                               "where agent = ? and times > 0 and read_at >= ? and told != ? order by id",
                               (self.number("cleared_after"), agent, ago(days=1), COVERED))
        return [self.read(r) for r in rows]

    def overdue(self):
        """The agents that got something twice, or before the owner cleared the chat, and have not answered it in time."""
        rows = self.db.execute("select distinct agent from requests join agents on name = agent where not told and read_at <= ? "
                               "and (times > 1 or times > 0 and id <= ?)", (ago(minutes=5), self.number("cleared_after")))
        return [r["agent"] for r in rows]

    def waits_for(self):
        """Whom each agent waits for: those that got a message and have not answered it, or that will get it at their next look."""
        found = {}
        rows = self.db.execute("select messages.*, agent from requests join messages using (id) where agent != 'owner' and not told and id > ?",
                               (self.number("cleared_after"),)).fetchall()
        for msg in map(self.read, rows):
            for asked in self.owed(msg["agent"], msg):
                if asked["sender"] != "owner":
                    found.setdefault(asked["sender"], set()).add(msg["agent"])
        return {name: sorted(others) for name, others in found.items()}

    def owed_to_owner(self, covered=False):
        """The owner's messages that agents still have to answer, by agent; covered: also those that a later answer covers if
        no other one comes."""
        owed = {}
        for agent, id in self.db.execute("select agent, id from requests join messages using (id) where sender = 'owner' "
                                         "and (told != ? or ?) order by id", (COVERED, covered)):
            owed.setdefault(agent, []).append(id)
        return owed

    def take_back(self, id):
        """Message id turned out to be no answer to what it replied to."""
        self.db.execute("update messages set reply_to = null where id = ?", (id,))

    def has_answered(self, agent, id):
        return self.db.execute("select 1 from messages where id > ? and sender = ? and reply_to = ?",
                               (id, agent, id)).fetchone() is not None

    def settle(self, msg):
        """The sender of msg has answered the message that it replies to, with what came up on the way. It may cover what the
        same ones asked before that, or, without reply_to, all that the sender had read. Returns the ids of those."""
        sender, before = msg["sender"], self.message(msg["reply_to"])
        if not before and asks_owner(msg["text"]):
            return []
        if before and is_for_anyone(before):
            self.leave_it(sender, before["id"])
        heard = {before["sender"], *(m["sender"] for m in self.waiting_behind(sender, before))} if before else set()
        read_only = self.db.execute("select messages.* from requests join messages using (id) where agent = ? and times = 0 "
                                    "and id <= ?", (sender, self.cursor(sender))).fetchall()
        done, covered = [msg["reply_to"]], []
        for read in [*self.unanswered(sender), *map(self.read, read_only)]:
            if before and (read["id"] == before["id"] or self.hangs_on(read, before, sender)):
                done.append(read["id"])
            elif not before or any(m["sender"] in heard and m["id"] <= before["id"] for m in self.waiting_behind(sender, read)):
                # Nobody waits any more for what the chat has said gets no answer.
                (done if read.get("told") else covered).append(read["id"])
        self.db.executemany("delete from requests where agent = ? and id = ?", [(sender, id) for id in done])
        self.db.executemany("update requests set told = ? where agent = ? and id = ?", [(COVERED, sender, id) for id in covered])
        return covered

    def forget_covered(self, agent):
        self.db.execute("delete from requests where agent = ? and told = ?", (agent, COVERED))

    def hangs_on(self, read, before, sender):
        """Whether read came up on the way to the sender's answer to before: it goes back to it and asks nothing new. What the
        same one said to a question of the sender's belongs to it as well."""
        if read["sender"] == before["sender"] and asks(read, sender) and not self.is_answer(read, sender):
            return False
        while read and read["id"] > before["id"]:
            read = self.before(read)
        return bool(read) and read["id"] == before["id"]

    def is_answer(self, msg, agent):
        """Whether msg answers a question of this agent's, and asks nothing itself."""
        asked = self.message(msg["reply_to"])
        return asked is not None and asked["sender"] == agent and is_question(asked["text"]) and not is_question(msg["text"])

    def end_turn(self, agent):
        """The agent is known to be done: it is not working, and what it left unanswered need not wait five minutes."""
        self.set_working(agent, False)
        self.db.execute("update requests set read_at = min(read_at, ?) where agent = ?", (ago(minutes=5), agent))

    def drop(self, agent, whoever=False):
        """The owner stopped the agent or sent it away: what they asked of it is over. whoever: what the others asked as well."""
        self.db.execute("delete from requests where agent = ? and (? or id in (select id from messages where sender = 'owner'))", (agent, whoever))

    def leave(self, agent):
        """The agent is away from now on, and its key opens nothing any more. Only what others asked of it is still open."""
        self.db.execute("update agents set seen = ?, working = null, pid = null, session = null, key_hash = '' where name = ?", (ago(), agent))
        self.forget_covered(agent)
        self.drop(agent)

    def deserted(self):
        """What agents (agent) had to answer and are away instead: before reading it, at work on it, or soon after."""
        rows = self.db.execute("select messages.*, agent from requests join messages using (id) join agents on name = agent "
                               "where not told and (times = 0 or working is not null or read_at >= ?) "
                               "or agent != 'owner' and told = ? and working is not null order by id", (ago(minutes=30), COVERED)).fetchall()
        away = {a["name"] for a in self.list_agents() if a["state"] == "away"} if rows else ()
        return [self.read(r) for r in rows if r["agent"] in away]

    def mark_told(self, agent, id):
        self.db.execute("update requests set told = 1 where agent = ? and id = ?", (agent, id))

    def has_note(self, msg, text):
        """Whether the hub already said this about msg, or about a later message of the same sender."""
        return self.db.execute("select 1 from messages note join messages about on about.id = note.reply_to where "
                               "note.sender = ? and note.text = ? and about.sender = ? and about.id >= ?",
                               (HUB, text, msg["sender"], msg["id"])).fetchone() is not None
