import itertools
import json
import logging
import time

from ...agents.guests.pickle import GUIDE
from ...chat.clock import ago
from ...chat.lines import SENT_OUT
from ...chat.messages import CLAUDE, MUSE, NICKNAMES, PICKLE
from ...store import Refused
from ..turn import Turn
from .waiting import LOOK

log = logging.getLogger("agent_chat")

# How many seconds one look of Pickle, or of a script that listens for it, may last.
PICKLE_WAIT = 50
# Its scripts listen in turn whether it is called, so it comes at once, if none begins later than this after the one before: one
# that is missing now and then changes nothing. A Pickle that got its invitation before that has one that asks every five
# minutes. After how many seconds without any it does not come: of the first kind, and of the second.
PICKLE_GAP, PICKLE_LISTENS, PICKLE_CHECKS = 170, 360, 900
# How many seconds after it last did something it goes on looking for more, before it leaves: as above. While it is here it
# answers within seconds, and looking uses no AI.
PICKLE_STAYS, PICKLE_WAITS = 170, 260


class Guests:
    """Muse and Pickle, which come from outside this Mac."""

    async def muse_command(self, command, params):
        """Runs one of the commands in muse.py for Muse."""
        if not self.store.has_agent(MUSE):
            raise Refused(SENT_OUT if MUSE in self.store.outside() else "Muse is not in the chat.")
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
        wait = params.get("wait") or "0"
        wait = min(int(wait), PICKLE_WAIT) if wait.isdecimal() else 0
        if command == "waiting":
            return await self.pickle_waits(wait)
        if command == "read":
            return await self.pickle_reads(wait)
        if not self.store.has_agent(PICKLE):
            raise Refused(SENT_OUT)
        if command == "post":
            return self.pickle_posts(params.get("body"))
        raise Refused("There is only waiting, read and post.")

    async def pickle_waits(self, wait):
        until = time.monotonic() + wait
        self.pickle_asks(listens=wait > 0)
        # Of several that listen, one hears the call. None does while the owner has sent Pickle out.
        while not (call := self.store.has_agent(PICKLE) and self.due(PICKLE)) and time.monotonic() < until and not self.stopping:
            await self.anything(min(LOOK, until - time.monotonic()))
        if call:
            self.called(PICKLE, call)
            log.info("Pickle is called for message %s (%s)", call["call"][0], call["tries"] + call.get("lost", 0))
        return {"waiting": self.counts(PICKLE)["expecting_your_reply"] if call else 0, "agents": self.colleagues(PICKLE)}

    async def pickle_reads(self, wait):
        turn, until = self.turns[PICKLE], time.monotonic() + wait
        # A Pickle that has just come gets all that is new, also what expects no answer, and the rules.
        if has_come := not self.is_here(PICKLE) or not turn.came():
            turn.at, turn.knows_rules = time.monotonic(), False
            log.info("Pickle has come")
        turn.has_left, msgs = False, []
        # Looking again means that it is done with what it took on, as with a session.
        done = self.store.set_working(PICKLE, False)
        while True:
            if not self.store.has_agent(PICKLE):
                # No error, or it would ask again and again.
                return {"messages": [], "stay": False, "agents": {}, "note": SENT_OUT}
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
        if turn.has_left:
            log.info("Pickle has left")
        answer = {"messages": msgs, "stay": stays, "agents": self.colleagues(PICKLE)}
        if msgs and not turn.knows_rules:
            answer["rules"], turn.knows_rules = GUIDE, True
        return answer

    def pickle_posts(self, body):
        try:
            body = json.loads(body or "")
        except ValueError:
            body = None
        if not isinstance(body, dict) or not isinstance(body.get("text"), str):
            raise Refused('Send JSON: {"text": "...", "reply_to": 12}.')
        self.turns[PICKLE].has_left = False
        return self.answer(PICKLE, body["text"], body.get("reply_to"), body.get("working"))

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
        log.info("What was for Pickle did not reach the relay")
        turn = self.turns[PICKLE]
        if body.get("posted") is False:
            # Nor does it know why its post was held back.
            turn.shown.clear()
        if body.get("messages") and turn.taken:
            self.give_back(PICKLE)
            # If it does not look again by itself, it is called as one that has not come.
            turn.knows_rules, turn.read_at = False, float("-inf")
        elif body.get("waiting"):
            self.called(PICKLE, None)
            self.stir()

    def colleagues(self, agent):
        """Whom an agent can ask: the names of the others that come when they are called, and what each is. Pickle cannot look
        into the history, so it learns only here who is in the chat."""
        agents = self.agents() if self.store.has_agent(agent) else ()
        return {a["name"]: a["kind"] or CLAUDE for a in agents if a["name"] != agent and (a["state"] != "away" or a["opens"])}

    def keep_muse_in_chat(self):
        """Muse is in the chat from the moment this Mac is paired with it, unless the owner sends it out."""
        paired, self.paired = self.paired, self.link.is_paired()
        if not self.paired or paired and (self.store.has_agent(MUSE) or MUSE in self.store.outside()):
            return
        self.store.forget_out(MUSE)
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

    def keep_pickle_in_chat(self):
        """Pickle is in the chat while it has a relay, unless the owner sends it out."""
        if self.pickle.is_set_up() == (self.store.has_agent(PICKLE) or PICKLE in self.store.outside()):
            return
        if self.pickle.is_set_up():
            self.store.add_agent(PICKLE)
            self.store.set_aliases(PICKLE, NICKNAMES[PICKLE])
        else:
            self.dismiss(PICKLE, self.disconnected)

    async def connect_pickle(self, token="", replace=False):
        await self.pickle.set_up(token, replace)
        self.pickle_checked, self.is_pickle_quick = float("-inf"), False
        self.pickle_listens.clear()
        for name in ("pickle_checked", "pickle_quick"):
            self.store.set_meta(name, "")
        self.store.forget_out(PICKLE)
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
        self.dismiss(MUSE, self.disconnected)
        self.tell_app()

    def disconnected(self, name):
        self.store.remove_agent(name)
        self.store.forget_out(name)

    def pickle_state(self):
        """How far the connection is, for the app."""
        row = self.store.row(PICKLE) or self.store.outside().get(PICKLE) or {}
        # A relay set up by hand does not say Pickle's key here.
        return {"ready": self.pickle.is_ready(), "set_up": self.pickle.is_set_up(), "connected": self.pickle.line is not None,
                "came": bool(row.get("seen")), "invites": "pickle_key" in self.pickle.kept(), "old": self.pickle.old(),
                "left_behind": self.pickle.kept().get("left_behind", "")}
