import json
import re

from ..chat.clock import ago
from ..chat.messages import CLAUDE, CODEX, HUB, MUSE, NICKNAMES, PICKLE, is_question, is_to
from .routes import NOBODY


class Messages:
    """What was said."""

    def add_message(self, sender, text, reply_to=None, progress=False, sizes=None, named=()):
        """Posts a message. Whom it is for is worked out here, once, and kept with it. progress only says that the sender
        is at work: it answers nothing and calls nobody. sizes: how large its pictures are, by path, as far as the sender knows.
        named: what else an agent answers with it."""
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
                msg |= {"reply_to": None, "names": [], "answers": [], "news": False, "progress": True, "about": reply_to}
                self.db.execute("update messages set reply_to = null, route = ? where id = ?",
                                (json.dumps({key: msg[key] for key in (*NOBODY, "progress", "about")}), msg["id"]))
                self.still_at_it(sender, (msg["about"], *named))
            elif sender != HUB:
                if sender != "owner" and (covered := self.settle(msg, named)):
                    msg["covers"] = covered
                self.expect(msg)
                self.ask_owner(msg)
            self.add_pictures(msg["id"], text, sizes or {})
        return msg

    def read(self, row):
        msg = dict(row)
        return msg | json.loads(msg.pop("route"))

    def add_to_route(self, id, **facts):
        """Notes something about a message that has come up since it was posted."""
        route = json.loads(self.db.execute("select route from messages where id = ?", (id,)).fetchone()["route"])
        self.db.execute("update messages set route = ? where id = ?", (json.dumps(route | facts), id))

    def message(self, id):
        row = self.db.execute("select * from messages where id = ?", (id,)).fetchone()
        return self.read(row) if row else None

    def last_of(self, sender, answer=False):
        """The last message of this sender, or None. answer: not one that only says that work has begun."""
        row = self.db.execute("select * from messages where sender = ? and not (? and coalesce(json_extract(route, '$.progress'), 0)) "
                              "order by id desc limit 1", (sender, answer)).fetchone()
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

    def read_new(self, agent, after=0):
        """Unread messages from others; with after, only those past that id. Of what was said before the agent came into the chat, or back
        into it, only what goes to it itself."""
        rows = self.db.execute("select * from messages where id > max((select cursor from agents where name = ?), ?) "
                               "and sender != ? order by id", (agent, after, agent))
        began = self.began(agent)
        return [m for m in map(self.read, rows) if m["id"] > began or is_to(m, agent)]

    def count_after(self, id):
        return self.db.execute("select count(*) from messages where id > ?", (id,)).fetchone()[0]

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
