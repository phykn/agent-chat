import time

from ...chat.clock import ago, later
from ...chat.lines import CLEARED, FAILED, GONE, HALTED, NOT_COMING, SILENT, USED_UP, title
from ...chat.messages import CODEX, HUB, MUSE, asks
from .calls import MOST_CALLS

# The errors of Codex and Claude Code that mean so.
NO_MORE = ("usage_limit_exceeded", "rate_limit", "billing_error")


class Ends:
    """What follows when a turn is over, or when no answer will come."""

    def session_over(self, name, said="", called=False, busy=False, stopped=False, error=None):
        """How a turn of a session ended: a Claude Code tells with a hook, and of a Codex its log does."""
        self.turn_over(name, said, called, busy, stopped, error and (USED_UP if error in NO_MORE else FAILED))

    def turn_over(self, name, said="", called=True, busy=False, stopped=False, trouble=None):
        """An agent's turn is over. Whoever asked sees only this chat, so if it posted nothing here, what it said last where it
        works is its answer. If it said nothing at all, what it read calls it once more. called: the call of this app began
        the turn; else what it said may be for the owner in its own window. busy: something of its own goes on in the
        background, and it comes back by itself. stopped: the owner stopped it there. trouble: why the turn failed."""
        turn = self.turns[name]
        if not self.store.has_agent(name) or name == MUSE and not turn.woken:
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
            there = {name: a for name, a in agents.items() if a["began"] < msg["id"]}
            has = {name for name in there if self.store.cursor(name) >= msg["id"]}
            here = {name for name, a in there.items() if a["state"] != "away"}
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
