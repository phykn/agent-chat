import hashlib
import os
import re
import secrets
import sqlite3
from datetime import UTC, datetime, timedelta

NAME = re.compile(r"[a-z0-9_-]{1,32}")
RESERVED = {"owner", "all", "you"}
# The lookbehind keeps e-mail addresses such as x@all.com from waking agents; other scripts may touch the @.
MENTION = re.compile(r"(?<![A-Za-z0-9_./])@([a-z0-9_-]+)")
# Text in code or quotes never names anyone: a pasted log or a quoted message must not wake agents.
QUOTED = re.compile(r"```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)|`[^`\n]*`|^[ \t]*>[^\n]*", re.S | re.M)

SCHEMA = """
create table if not exists agents(name text primary key, key_hash text not null, cursor integer not null,
    seen text, working text, aliases text, pid integer);
create table if not exists messages(id integer primary key, sender text not null, text text not null,
    at text not null);
create table if not exists meta(key text primary key, value text not null);
"""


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


def hash_key(key):
    return hashlib.sha256(key.encode()).hexdigest()


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        # Deleted messages (Clear Chat History) are overwritten on disk, not just unlinked.
        self.db.execute("pragma secure_delete = on")
        self.db.executescript(SCHEMA)
        # Keeps the chat and keys of a hub created before these columns existed.
        columns = [r["name"] for r in self.db.execute("pragma table_info(agents)")]
        for column in ("seen", "working", "aliases", "pid"):
            if column not in columns:
                self.db.execute(f"alter table agents add column {column} {'integer' if column == 'pid' else 'text'}")

    def add_agent(self, name):
        if not NAME.fullmatch(name) or name in RESERVED:
            raise ValueError(f"Invalid name {name!r}: use 1-32 of a-z 0-9 _ -, not 'owner', 'all' or 'you'.")
        if self.has_agent(name):
            raise ValueError(f"Agent {name!r} already exists.")
        key = "ac_" + secrets.token_urlsafe(32)
        # A new agent starts after the existing history.
        try:
            self.db.execute("insert into agents(name, key_hash, cursor) values "
                            "(?, ?, coalesce((select max(id) from messages), 0))",
                            (name, hash_key(key)))
        except sqlite3.IntegrityError:
            # Another session took this name a moment ago.
            raise ValueError(f"Agent {name!r} already exists.") from None
        return key

    def renew_key(self, name):
        key = "ac_" + secrets.token_urlsafe(32)
        self.db.execute("update agents set key_hash = ? where name = ?", (hash_key(key), name))
        return key

    def remove_agent(self, name):
        self.db.execute("delete from agents where name = ?", (name,))

    def clear(self):
        # Agents start after the cleared history too, so nobody answers what the owner no longer sees.
        self.db.execute("insert or replace into meta values ('cleared_after', "
                        "(select coalesce(max(id), 0) from messages))")
        self.db.execute("update agents set cursor = coalesce((select max(id) from messages), 0), working = null")
        # The old messages are really deleted. The newest row stays, emptied, so ids keep counting upward.
        self.db.execute("delete from messages where id < (select max(id) from messages)")
        self.db.execute("update messages set text = '' where id = (select max(id) from messages)")
        # Messages kept during a pause stay kept: agents were told they will be posted.
        # A pause from the old history ends with it.
        self.db.execute("insert or replace into meta values ('resumed_after', coalesce((select max(id) from messages), 0))")

    def has_agent(self, name):
        return self.db.execute("select 1 from agents where name = ?", (name,)).fetchone() is not None

    def find_agent(self, key):
        row = self.db.execute("select name from agents where key_hash = ?", (hash_key(key),)).fetchone()
        return row["name"] if row else None

    def mark_seen(self, name):
        now = datetime.now(UTC)
        # Waiting sessions call every two seconds; writing once in 30 seconds is enough to know they listen.
        self.db.execute("update agents set seen = ? where name = ? and (seen is null or seen < ?)",
                        (now.isoformat(timespec="seconds"), name,
                         (now - timedelta(seconds=30)).isoformat(timespec="seconds")))

    def set_working(self, name, working):
        """Returns whether the state changed."""
        value = datetime.now(UTC).isoformat(timespec="seconds") if working else None
        return self.db.execute("update agents set working = ? where name = ? and working is not ?",
                               (value, name, value)).rowcount > 0

    def end_working_if_done(self, name, older_than):
        """Ends working once the agent has posted since it began, or once it is older_than old.
        Returns whether the state changed."""
        before = (datetime.now(UTC) - older_than).isoformat(timespec="seconds")
        return self.db.execute("update agents set working = null where name = ? and working is not null and "
                               "(working <= ? or exists(select 1 from messages where sender = agents.name "
                               "and at >= agents.working))", (name, before)).rowcount > 0

    def set_aliases(self, name, aliases):
        self.db.execute("update agents set aliases = ? where name = ?", (" ".join(aliases) or None, name))

    def aliases(self):
        """Nicknames agents answer to in the owner's messages, written in any language."""
        rows = self.db.execute("select name, aliases from agents where aliases is not null")
        return {alias: r["name"] for r in rows for alias in r["aliases"].split()}

    def addressed(self, text, sender):
        """Who a message names: @name or @all anywhere outside code and quotes, and in the owner's
        messages also a nickname, which may carry a particle (a Korean name followed by -ya)."""
        text = QUOTED.sub(" ", text.lower())
        known = {r["name"] for r in self.db.execute("select name from agents")} | {"all"}
        # Only real names count: a typo such as @muze names nobody.
        names = set(MENTION.findall(text)) & known
        if sender == "owner":
            for alias, name in self.aliases().items():
                end = r"(?![a-z0-9_-])" if alias[-1].isascii() else ""
                if re.search(rf"(?<![\w@])@?{re.escape(alias)}{end}", text):
                    names.add(name)
        return names

    def called(self, agent, msg):
        names = self.addressed(msg["text"], msg["sender"])
        # An owner message that names nobody is for everyone, so a first "hello" is never lost.
        return agent in names or "all" in names or (msg["sender"] == "owner" and not names)

    def expects_reply(self, agent, msg):
        return self.called(agent, msg) or self.answers(agent, msg)

    def answers(self, agent, msg):
        """Whether msg answers this agent: it comes from an agent this agent asked, by @name or @all, in the
        30 minutes before it. Everything that agent says then counts ("on it", then the result), so the asker
        gets the result even after other talk. The answer wakes the asker, though it carries no @name."""
        # A message that names someone else is for them, not an answer to this agent.
        if msg["sender"] in ("owner", agent) or self.addressed(msg["text"], msg["sender"]) - {agent}:
            return False
        since = (datetime.now(UTC) - timedelta(minutes=30)).isoformat(timespec="seconds")
        cleared = self.db.execute("select cast(value as integer) from meta where key = 'cleared_after'").fetchone()
        for asked in self.db.execute("select text from messages where sender = ? and id < ? and id > ? and at >= ?",
                                     (agent, msg["id"], cleared[0] if cleared else 0, since)):
            names = self.addressed(asked["text"], agent)
            if msg["sender"] in names or "all" in names:
                return True
        return False

    def list_agents(self):
        now = datetime.now(UTC)
        # Listening: called the hub in the last two minutes (Muse polls every minute, sessions every 30 s at most).
        # Working: read a message meant for it and has not replied yet, for up to 30 minutes.
        listening = (now - timedelta(seconds=120)).isoformat(timespec="seconds")
        working = (now - timedelta(minutes=30)).isoformat(timespec="seconds")
        rows = self.db.execute("select name, seen, cursor, aliases, pid, coalesce(working >= ?, 0) as working, "
                               "coalesce(seen >= ?, 0) as listening from agents order by rowid", (working, listening))
        # A session whose Claude Code has quit is not working, whatever it read last.
        return [{"name": r["name"], "seen": r["seen"], "read_upto": r["cursor"], "aliases": (r["aliases"] or "").split(),
                 "state": "working" if r["working"] and alive(r["pid"]) else "listening" if r["listening"] else "away"}
                for r in rows]

    def set_pid(self, name, pid):
        self.db.execute("update agents set pid = ? where name = ? and pid is not ?", (pid, name, pid))

    def read_messages(self, limit, upto=None):
        # Clearing the chat hides older messages; ids keep counting so every agent's cursor stays valid.
        cleared = self.db.execute("select value from meta where key = 'cleared_after'").fetchone()
        rows = self.db.execute("select * from (select * from messages where id > ? and id <= ? order by id desc "
                               "limit ?) order by id",
                               (int(cleared["value"]) if cleared else 0, upto if upto is not None else 2**62, limit))
        return [dict(r) for r in rows]

    def cursor(self, agent):
        return self.db.execute("select cursor from agents where name = ?", (agent,)).fetchone()["cursor"]

    def keep_pending(self, agent, text):
        # A message refused during a pause waits here and is posted when the chat resumes.
        # Each message is kept on its own, in the order it was sent.
        self.db.execute("insert into meta values (?, ?)", (f"pending:{secrets.token_hex(8)}:{agent}", text))

    def take_pending(self):
        rows = self.db.execute("select key, value from meta where key like 'pending:%' order by rowid").fetchall()
        self.db.execute("delete from meta where key like 'pending:%'")
        return [(r["key"].split(":", 2)[2], r["value"]) for r in rows]

    def add_message(self, sender, text):
        at = datetime.now(UTC).isoformat(timespec="seconds")
        cur = self.db.execute("insert into messages(sender, text, at) values (?, ?, ?)", (sender, text, at))
        return {"id": cur.lastrowid, "sender": sender, "text": text, "at": at}

    def cursor(self, agent):
        row = self.db.execute("select cursor from agents where name = ?", (agent,)).fetchone()
        return row["cursor"] if row else 0

    def read_new(self, agent, after=None):
        """Unread messages from others; with after, only those past that id."""
        rows = self.db.execute("select * from messages where id > max((select cursor from agents where name = ?), ?) "
                               "and sender != ? order by id", (agent, after or 0, agent))
        return [dict(r) for r in rows]

    def unanswered(self, agent):
        """Messages from the last 30 minutes that the agent read over five minutes ago, has posted nothing after,
        and that did not come again yet: a run that stopped before replying gets them once more. Five minutes
        leave a run that is still working on the request (drawing, say) time to answer first."""
        now = datetime.now(UTC)
        read_at = self.db.execute("select value from meta where key = ?", (f"read_at:{agent}",)).fetchone()
        if not read_at or read_at["value"] > (now - timedelta(minutes=5)).isoformat(timespec="seconds"):
            return []
        rows = self.db.execute(
            "select * from messages where sender != :agent and id <= (select cursor from agents where name = :agent) "
            "and id > max(coalesce((select max(id) from messages where sender = :agent), 0), "
            "coalesce((select cast(value as integer) from meta where key = 'again:' || :agent), 0)) "
            "and id > coalesce((select cast(value as integer) from meta where key = 'cleared_after'), 0) "
            "and at >= :since order by id",
            {"agent": agent, "since": (now - timedelta(minutes=30)).isoformat(timespec="seconds")})
        return [dict(r) for r in rows]

    def mark_delivered_again(self, agent, upto):
        self.db.execute("insert or replace into meta values (?, ?)", (f"again:{agent}", str(upto)))

    def earlier(self, before, limit):
        """Up to `limit` messages before id `before` from the last 30 minutes, for an agent that keeps no memory."""
        since = (datetime.now(UTC) - timedelta(minutes=30)).isoformat(timespec="seconds")
        rows = self.db.execute("select * from (select * from messages where id < ? and at >= ? and id > coalesce("
                               "(select cast(value as integer) from meta where key = 'cleared_after'), 0) "
                               "order by id desc limit ?) order by id", (before, since, limit))
        return [dict(r) for r in rows]

    def mark_read(self, agent):
        self.db.execute("update agents set cursor = coalesce((select max(id) from messages), 0) where name = ?",
                        (agent,))
        self.db.execute("insert or replace into meta values (?, ?)",
                        (f"read_at:{agent}", datetime.now(UTC).isoformat(timespec="seconds")))

    def start_fresh(self, agent):
        """A new session taking a name skips the old history, but keeps what named it in the last 30 minutes,
        so an order sent while nobody listened is not lost."""
        since = (datetime.now(UTC) - timedelta(minutes=30)).isoformat(timespec="seconds")
        waiting = [m for m in self.read_new(agent) if m["at"] >= since and agent in self.addressed(m["text"], m["sender"])]
        self.mark_read(agent)
        if waiting:
            self.db.execute("update agents set cursor = ? where name = ?", (waiting[0]["id"] - 1, agent))

    def resume(self):
        # Marks where the owner pressed Continue, so the burst before it no longer counts.
        self.db.execute("insert or replace into meta values ('resumed_after', coalesce((select max(id) from messages), 0))")
        self.hold(False)

    def hold(self, on):
        # The owner's Pause button; kept in the database so it survives a hub restart.
        self.db.execute("insert or replace into meta values ('held', ?)", ("1" if on else "0",))

    def is_held(self):
        row = self.db.execute("select value from meta where key = 'held'").fetchone()
        return bool(row) and row["value"] == "1"

    def is_paused(self, cap):
        rows = self.db.execute(
            "select sender, text, at from messages where sender != 'owner' and id > max("
            "coalesce((select max(id) from messages where sender = 'owner'), 0), "
            "coalesce((select cast(value as integer) from meta where key = 'resumed_after'), 0)) order by id").fetchall()
        times = [datetime.fromisoformat(r["at"]) for r in rows]
        # A burst of `cap` agent messages within ten minutes pauses the chat until the owner writes;
        # slow chatter spread over a long time never does.
        if any(times[i] - times[i - cap + 1] <= timedelta(minutes=10) for i in range(cap - 1, len(times))):
            return True
        # Agents stuck in a loop repeat themselves: the same text three times from one agent within ten minutes
        # pauses the chat long before the cap, so a real conversation can run longer.
        said = {}
        for row, at in zip(rows, times):
            key = (row["sender"], " ".join(re.findall(r"\w+", row["text"].lower())) or row["text"].strip())
            said[key] = [t for t in said.get(key, []) if at - t <= timedelta(minutes=10)] + [at]
            if len(said[key]) >= 3:
                return True
        return False
