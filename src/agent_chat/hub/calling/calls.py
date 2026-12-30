import asyncio
import functools
import json
import logging
import time
from datetime import datetime

from ...agents.guests.muse import TURN_SECONDS, load_gadget
from ...agents.sessions import codex
from ...agents.sessions.process import alive
from ...chat.clock import ago
from ...chat.lines import LOGGED_OUT, NOT_ALONE, USED_UP
from ...chat.messages import CLAUDE, CODEX, MUSE, PICKLE
from ...store.agents import is_working
from ..turn import Turn
from .guests import PICKLE_CHECKS, PICKLE_LISTENS

# How many seconds the sessions get to call again after a start or a sleep of the Mac; they do so within five.
SETTLING = 15
# How many seconds after a call the next one goes out for the same thing, and the third one; and how many there are at most.
SOON, LATER, MOST_CALLS = 600, 3600, 3
# How many seconds an agent has to come once it is called.
COMES_WITHIN = 180
# How many seconds after its last sign Muse still counts as at work on a request: when this Mac follows its turns, and
# when it no longer can, because the hub started anew meanwhile.
AT_WORK, RESUMED = 300, 900
# The same for Pickle, whose turns end unseen: when something new waits for it, and when nothing does.
PICKLE_BUSY, PICKLE_AT_WORK = 180, 600
# A Pickle whose scripts always listen has read within half a minute. After how many seconds a call counts as lost on the way,
# and how many are made up for before one counts as a try.
PICKLE_COMES, MOST_LOST = 75, 2


class Calls:
    """When an agent is called, and whether it comes."""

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
                turn.woken, turn.resumed = {"call": tuple(woken["call"]), "at": awake(woken["at"]), "tries": woken["tries"],
                                            "lost": woken.get("lost", 0), "pid": woken.get("pid")}, True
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
        if row["kind"] == PICKLE:
            return self.is_pickle_here(row)
        if row["kind"] == CODEX:
            # Its log tells, also of a turn that the owner began there. What is called meanwhile waits for the end of that.
            return self.codex.is_running(row)
        return is_working(row) and not (turn.rests_at and time.monotonic() - turn.rests_at > SOON)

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

    def is_pickle_here(self, row):
        """It may end its turn without a word, so its last sign tells: between two looks some seconds pass, and while it works on a
        request, minutes. What takes longer it announces."""
        seen = row["seen"] or ""
        if not self.turns[PICKLE].has_left and seen >= ago(seconds=40):
            return True
        return is_working(row) and (self.store.has_begun(PICKLE) or seen >= ago(seconds=PICKLE_BUSY if self.score(PICKLE)[1] else PICKLE_AT_WORK))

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
        if kind == PICKLE and not came and (not same or self.is_pickle_quick and last["tries"] == 1 and last.get("lost", 0) < MOST_LOST):
            # That call was lost. For a new message it all begins anew.
            return {"call": call, "at": now, "tries": 1, "lost": last.get("lost", 0) + 1 if same else 0} if now - last["at"] >= PICKLE_COMES else None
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
        is_called = await ring()
        if self.turns[name] is not turn:
            # The owner has sent it out meanwhile.
            return
        if is_called:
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
