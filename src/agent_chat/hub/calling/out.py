import time

from ...agents.sessions.process import alive
from ...chat.lines import GONE, title
from ...chat.messages import GUESTS, MUSE
from ..turn import Turn
from .waiting import LOOK, WAIT


class SentOut:
    """The agents that the owner sends out of the chat and brings back. A connection stays as it is meanwhile."""

    def send_out(self, name):
        """The agent can neither read nor write in the chat from now on, and nothing calls it."""
        row = self.store.row(name)
        if not row or not row["key_hash"]:
            raise ValueError("It is not in the chat any more.")
        if self.claude.is_running(name):
            self.claude.stop(name)
        elif opening := self.opening.pop(name, None):
            opening.cancel()
        self.dismiss(name, self.store.send_out)
        self.tell_app()

    def bring_back(self, name):
        """It gets what was written to it meanwhile."""
        row = self.store.outside().get(name)
        if not row:
            raise ValueError("It cannot be brought back any more.")
        self.store.bring_back(row["key_hash"])
        # A Pickle that was here just before it was sent out has gone since, so it has to be called.
        self.turns[name].has_left = True
        self.scored.clear()
        self.stir()
        self.tell_app()

    def take_off_list(self, name):
        """The owner takes a session off the list that is not in the chat. Muse and Pickle have Disconnect instead."""
        away = [a["name"] for a in self.store.list_agents() if a["state"] == "away"]
        if name in GUESTS or name not in [*away, *self.store.outside()]:
            raise ValueError("Only an agent that is away can be removed.")
        if name in away:
            if self.claude.is_running(name):
                self.claude.stop(name)
            self.store.remove_agent(name)
        else:
            self.store.hide(name)
        self.tell_app()

    def dismiss(self, name, remove):
        """The owner has sent an agent out, or ended the connection to it. They know; the agents that wait for it do not."""
        waiting = self.store.unanswered(name) + self.unread_calls(name)
        self.note(name, waiting, GONE.format(title(name)), but="owner")
        remove(name)
        # What it asked the others calls them no more.
        self.scored.clear()
        self.turns[name] = Turn()
        self.called(name, None)

    async def wait_outside(self, key, pid):
        """Holds the call of a session that was sent out as wait does, but only so that it is in reach as soon as it is back."""
        until = time.monotonic() + WAIT
        while (is_there := alive(pid)) and self.store.is_sent_out(key) and time.monotonic() < until and not self.stopping:
            await self.anything(LOOK)
        return None if self.stopping else {"expecting_your_reply": 0, "bring": [], "gone": not is_there}

    def everyone(self):
        """What the page shows of the agents: of those in the chat, and after them of those that the owner has sent out."""
        idle = {"owes": [], "waits_for": [], "waits": None, "opens": False, "unseen": False, "closed": False}
        return self.agents() + [self.store.facts(row) | idle | {"out": row["out"]} | ({"paired": self.link.is_paired()} if name == MUSE else {})
                                for name, row in self.store.outside().items()]
