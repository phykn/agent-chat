import asyncio
import contextlib
import time

from ...agents.sessions.process import alive

# How many seconds one call of a waiting session is held while nothing comes, and how often what only time changes is looked at.
WAIT, LOOK = 25, 5


class Waiting:
    """How long a call of a session is held."""

    async def wait(self, key, folder, beside=False):
        """Holds the call of a waiting session until it is called or should copy pictures, or for WAIT seconds. beside: a hook
        waits beside its work, and tells when a turn is over; else, waiting means that it is done with what it took on. gone:
        the Claude Code that it waits for has quit. Returns None when the hub is about to end."""
        until, done = time.monotonic() + WAIT, None
        while not self.stopping:
            if self.store.is_sent_out(key):
                # Just now. It calls again, and is held as one that is outside.
                return {"expecting_your_reply": 0, "bring": [], "gone": False}
            # Looked up each time: another session may have taken the name, or the owner removed it.
            agent = self.identify(key)
            turn = self.turns[agent]
            if turn.was_opened:
                # Its window is open now, so how it went without one says nothing any more.
                turn.trouble, turn.was_opened = None, False
            if done is None and not beside:
                turn.over_at = time.monotonic()
                # Not if its answer was held back. This first look may overtake the answer sent along with it, so what was
                # left unanswered counts from the next one on.
                done = not turn.held and self.store.set_working(agent, False)
                if done:
                    self.tell_app()
            gone = not alive(self.store.pid(agent))
            # Not while the app has it at work unseen: two programs in one conversation lose each other's turns.
            call = None if gone or self.claude.is_running(agent) else self.due(agent, again=not done)
            # Copying takes a moment, and a call has none to lose.
            bring = [] if call else self.to_bring(folder)
            if call or bring or gone or time.monotonic() >= until:
                if call:
                    self.called(agent, call)
                return {"expecting_your_reply": int(bool(call)), "bring": bring, "gone": gone}
            await self.anything(LOOK)
            done = False

    def look(self, agent):
        """One look of an agent that asks again and again, as the sessions of version 1 do."""
        done = self.store.set_working(agent, False)
        if done:
            self.tell_app()
        return self.counts(agent, again=not done)

    async def anything(self, seconds):
        """Returns when something new is in the chat, or after some seconds."""
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self.news.wait(), seconds)
