from ..chat.clock import ago
from ..chat.messages import HUB, asks, asks_owner, ends_with_question, is_for, is_for_anyone

# How many days an agent's question to the owner is shown as open.
OPEN_DAYS = 3
# What stands under `told` of a request once a later answer may cover it: with the end of that turn it is over, unless the
# agent answers it by itself before.
COVERED = 2
# How many days what the owner wrote to an agent by name waits for it. What agents ask of each other is over after one.
OWNER_DAYS = 7


class Requests:
    """What an agent or the owner got and has not answered, though somebody waits for it."""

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

    def end_turn(self, agent):
        """The agent is known to be done: it is not working, and what it left unanswered need not wait five minutes."""
        self.set_working(agent, False)
        self.db.execute("update requests set read_at = min(read_at, ?) where agent = ?", (ago(minutes=5), agent))

    def drop(self, agent, whoever=False):
        """The owner stopped the agent or sent it away: what they asked of it is over. whoever: what the others asked as well."""
        self.db.execute("delete from requests where agent = ? and (? or id in (select id from messages where sender = 'owner'))", (agent, whoever))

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
