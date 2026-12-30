import hashlib
import json
import re
import secrets

from ..agents.sessions import codex
from ..agents.sessions.process import alive, started
from ..chat.clock import ago, later
from ..chat.messages import CLAUDE, CODEX, GUESTS, HUB, NICKNAMES

NAME = re.compile(r"[a-z0-9_-]{1,32}")
RESERVED = {"owner", "all", "you"}
# How many days a session that the owner has sent out of the chat still stands in the list, and what is kept of it.
OUT_DAYS = 30
KEPT = ("name", "kind", "key_hash", "cursor", "began", "seen", "aliases", "folder", "session", "program", "pid", "born")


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


class Agents:
    """Who is in the chat."""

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

    def remove_agent(self, name, is_over=False):
        """is_over: the owner knows that nothing comes of what it had begun; else another one may do that."""
        if not is_over:
            self.free(name)
        # What it had read was its: the next new one does not get it again.
        row = self.row(name)
        if row and row["cursor"] > (row["began"] or 0):
            self.set_meta("read_by_removed", str(max(row["cursor"], self.number("read_by_removed"))))
        self.db.execute("delete from agents where name = ?", (name,))
        # Nobody has to answer it any more either.
        self.db.execute("delete from requests where agent = ? or id in (select id from messages where sender = ?)", (name, name))

    def send_out(self, name):
        """The owner sends an agent out of the chat. What it was is kept, so that its key is still known and they can bring it back."""
        with self.db:
            self.db.execute("begin immediate")
            row = self.row(name)
            self.remove_agent(name, is_over=True)
            self.set_meta("sent_out", json.dumps(self.sent_out() | {row["key_hash"]: {key: row[key] for key in KEPT} | {"out": ago()}}))

    def sent_out(self):
        """All that the owner has sent out, as they were, by the hash of their key; out: since when."""
        return json.loads(self.meta("sent_out") or "{}")

    def is_sent_out(self, key):
        return hash_key(key) in self.sent_out() and not self.find_agent(key)

    def outside(self):
        """Those of them that the owner can bring back, by name. Not one whose name another has by now, nor a session of long ago."""
        return {row["name"]: row for row in self.sent_out().values() if not self.has_agent(row["name"]) and (
            row["kind"] in GUESTS or row["out"] >= ago(days=OUT_DAYS))}

    def bring_back(self, key_hash):
        """One that was sent out is in the chat again, with the key that it had. Returns its name; None if it was not sent out, or another
        has the name by now."""
        row = self.sent_out().get(key_hash)
        if is_back := bool(row) and not self.has_agent(row["name"]):
            self.db.execute(f"insert into agents({', '.join(KEPT)}) values ({', '.join('?' * len(KEPT))})", [row[key] for key in KEPT])
            self.start_fresh(row["name"], was_out=True)
        self.forget_out(key_hash)
        return row["name"] if is_back else None

    def hide(self, name):
        """The owner takes one that they have sent out off the list as well. Its key stays known, so it does not come back by itself."""
        self.set_meta("sent_out", json.dumps({key: row | ({"out": ""} if row["name"] == name else {}) for key, row in self.sent_out().items()}))

    def forget_out(self, which):
        """It does not matter any more that this one was sent out. which: the hash of its key, or a name."""
        self.set_meta("sent_out", json.dumps({key: row for key, row in self.sent_out().items() if which not in (key, row["name"])}))

    def has_agent(self, name):
        return self.db.execute("select 1 from agents where name = ?", (name,)).fetchone() is not None

    def is_in_chat(self, sender):
        """Whether the sender of a message is still in the chat. One that is not waits for no answer."""
        return sender in ("owner", HUB) or self.has_agent(sender)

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
            self.settle_covered(name)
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

    def has_begun(self, name):
        """Whether the agent has announced that it is at work, and has not answered yet what it got before that."""
        return self.db.execute("select 1 from requests join messages on sender = agent and messages.id > requests.id where agent = ? "
                               "and times > 0 and not told and route like '%\"progress\"%'", (name,)).fetchone() is not None

    def set_aliases(self, name, aliases):
        self.db.execute("update agents set aliases = ? where name = ?", (" ".join(aliases) or None, name))

    def nicknames(self):
        """What agents answer to besides their names, written in any language: whom each means (who), and whether the owner may
        leave out its @ at the start of a message (opens). Two sessions in one folder have the same; it means the one that is
        there. "claude" and "codex" mean all of that kind that are there, or else the one that was last."""
        # Those that are there come last, and of the others the one that was there last. One that was sent out is meant if no other is.
        agents = [*map(self.facts, self.outside().values()), *sorted(self.list_agents(), key=lambda a: (a["state"] != "away", a["seen"] or ""))]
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
        def moved(at):
            return at and later(at, seconds=seconds)

        with self.db:
            self.db.execute("begin immediate")
            for agent in self.db.execute("select * from agents").fetchall():
                working = agent["working"] if self.has_posted_since(agent) else moved(agent["working"])
                self.db.execute("update agents set seen = ?, working = ? where name = ?", (moved(agent["seen"]), working, agent["name"]))
            for agent, id, read_at in self.db.execute("select agent, id, read_at from requests").fetchall():
                self.db.execute("update requests set read_at = ? where agent = ? and id = ?", (moved(read_at), agent, id))

    def list_agents(self):
        return [self.facts(r) for r in self.rows()]

    def facts(self, r):
        return {"name": r["name"], "kind": r["kind"], "state": self.state(r), "seen": r["seen"], "read_upto": r["cursor"],
                "began": r["began"] or 0, "folder": r["folder"], "aliases": (r["aliases"] or "").split(),
                "working_since": r.get("working"), "task": r.get("task"), "left": not r["key_hash"]}

    def state(self, agent):
        """working; listening: it comes when it is called; or away."""
        if not agent["key_hash"] or "out" in agent or not runs(agent):
            return "away"
        seen = agent["seen"] or ""
        # One that answered half an hour ago and gave no sign since (the owner stopped it, say) hears nothing.
        if is_working(agent) and not (seen < ago(minutes=30) and self.has_posted_since(agent)):
            return "working"
        # Waiting sessions call the hub every few seconds.
        return "listening" if self.comes(agent, seen >= ago(minutes=2)) else "away"

    def cursor(self, agent):
        row = self.db.execute("select cursor from agents where name = ?", (agent,)).fetchone()
        return row["cursor"] if row else 0

    def began(self, agent):
        """Up to where the chat had gone when the agent came into it, or back into it."""
        row = self.db.execute("select began from agents where name = ?", (agent,)).fetchone()
        return row and row["began"] or 0

    def mark_read(self, agent, upto=None):
        self.db.execute("update agents set cursor = coalesce(?, (select max(id) from messages), 0) where name = ?", (upto, agent))

    def leave(self, agent):
        """The agent is away from now on, and its key opens nothing any more. Only what others asked of it is still open."""
        self.db.execute("update agents set seen = ?, working = null, pid = null, session = null, key_hash = '' where name = ?", (ago(), agent))
        self.forget_covered(agent)
        self.drop(agent)
        self.free(agent)
