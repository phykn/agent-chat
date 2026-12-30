import asyncio
import functools
import json
import logging
import time

from ...agents.sessions import claude
from ...agents.sessions.hook import add_start_hook
from ...agents.sessions.process import alive, started
from ...chat.clock import ago
from ...chat.lines import (
    FAILED,
    LOGGED_OUT,
    NO_FOLDER,
    NOT_ALONE,
    NOT_OPENED,
    OUT_OF_REACH,
    USED_UP,
)
from ...chat.messages import CLAUDE, is_for_anyone
from ...store.requests import OWNER_DAYS
from .calls import COMES_WITHIN, LATER, SOON

# How many seconds pass between two looks at which windows of Claude Code are open, while some seem closed.
WINDOWS = 600


class ClosedSessions:
    """The Claude Code sessions whose window is closed: the app opens them for a turn."""

    def keep_sessions_in_reach(self, settings=None):
        """Has every Claude Code session of the chat listen again when it is opened. Once: who takes the hook out of the settings
        does not want it. settings: where Claude Code keeps them, as the app says; without it, where it said."""
        self.settings_path = settings or self.settings_path
        if self.settings_path and self.settings_path.parent.is_dir() and not self.store.meta("start_hook"):
            if add_start_hook(self.settings_path):
                self.store.set_meta("start_hook", "1")
            else:
                logging.getLogger("agent_chat").warning("No hook added to %s: it is not as expected", self.settings_path)

    def is_closed(self, row):
        """Whether this is a Claude Code session whose window is closed, as far as the app knows. It can open that for a turn."""
        if row["kind"] != CLAUDE or not row["key_hash"] or not row["session"] or self.claude.is_running(row["name"]):
            return False
        # Without a known process, one that was heard from just now is still there.
        return not alive(row["pid"]) if row["pid"] else (row["seen"] or "") < ago(minutes=2)

    def obstacle(self, row):
        """Why the app cannot open a closed session, None if nothing speaks against it."""
        if self.claude.is_open(row["session"]):
            # A window has it after all, but nothing listens there.
            return OUT_OF_REACH
        if self.claude.folders.get(row["session"], "") is None:
            return NO_FOLDER
        return None if claude.command(row) else NOT_OPENED

    def last_trouble(self, row):
        """Why the last turn of a closed session failed, if that will not be better in the next one: what went wrong in its own
        window says little."""
        turn = self.turns[row["name"]]
        return turn.trouble if turn.was_opened or turn.trouble == USED_UP else None

    def opens(self, row, msg=None):
        """Whether a closed session comes when somebody calls it by name, or is on its way. msg: whether it comes for this one."""
        name, turn = row["name"], self.turns[row["name"]]
        if not turn.came() and time.monotonic() - turn.woken["at"] > COMES_WITHIN or msg and not self.calls_closed(row, msg):
            return False
        return self.claude.is_running(name) or self.is_closed(row) and not (self.obstacle(row) or turn.refused >= 3 or self.last_trouble(row))

    @staticmethod
    def calls_closed(row, msg):
        """Whether a message opens a closed session. Not what the owner says to everyone, which is for those that are there, nor what
        is long over; and @all means those that were there today, as the page folds up the others."""
        if is_for_anyone(msg) or msg["at"] < ago(days=OWNER_DAYS if msg["sender"] == "owner" else 1):
            return False
        return row["name"] in msg["names"] or "all" not in msg["names"] or (row["seen"] or "") >= ago(days=1)

    async def look_at_windows(self):
        """Finds out in the background which windows are open and which folders are there, now and then while some seem closed: the
        app looks again before it opens one. And it ends the turn of a closed session that hangs: it did not even read the chat, or
        it has written nothing down for an hour."""
        self.claude.bury()
        for name in [*self.claude.running]:
            turn = self.turns[name]
            called = time.monotonic() - turn.woken["at"] if turn.woken else 0
            if called > SOON and not turn.came() or called > LATER and (self.last_sign(name) or "") < ago(seconds=LATER):
                self.claude.stop(name)
        if time.monotonic() - self.counted_at > 60:
            self.counted_at = time.monotonic()
            for row in self.store.rows():
                # Not heard of for a while: the number of its process may be that of another program by now.
                if row["kind"] == CLAUDE and row["pid"] and row["born"] and (row["seen"] or "") < ago(minutes=10) and alive(row["pid"]) and started(row["pid"]) not in (None, row["born"]):
                    self.store.set_process(row["name"], None)
        closed = [row for row in self.store.rows() if self.is_closed(row)]
        sessions = [row["session"] for row in closed]
        is_known = self.claude.folders.keys() >= {*sessions}
        if closed and time.monotonic() - self.claude.looked_at > (WINDOWS if is_known else 60):
            self.claude.looked_at = time.monotonic()

            async def look():
                self.claude.folders = dict(zip(sessions, await asyncio.to_thread(lambda: [*map(self.claude.folder, sessions)]), strict=True))
                if program := claude.command(closed[0]):
                    await self.claude.look(program)
                self.tell_app()
            self.looking = asyncio.create_task(look())

    def asked_by_name(self, name):
        """What a closed session is opened for."""
        row = self.store.row(name)
        return [m for m in self.left(name) + self.score(name)[1] if self.calls_closed(row, m)]

    async def open_window(self, row):
        try:
            await self.call(row["name"], functools.partial(self.claude.wake, row))
        except Exception:
            logging.getLogger("agent_chat").exception("Opening a closed Claude Code failed")
        finally:
            # If it was sent out and is back, another one may be on its way already.
            if self.opening.get(row["name"]) is asyncio.current_task():
                del self.opening[row["name"]]

    def window_changed(self):
        """A turn has begun or ended for which the app opens a session. A hub that starts anew has to know."""
        self.store.set_meta("opened", json.dumps(self.claude.running))
        now = {name: pid for name, (pid, _) in self.claude.running.items()}
        for name in now.keys() - self.shown.keys():
            # Only once: its window may be opened while the turn runs, and is what counts then.
            self.store.set_process(name, now[name])
        self.shown = now
        self.tell_app()

    def window_over(self, name, error=None, **how):
        """The turn is over for which the app had opened a session."""
        turn = self.turns[name]
        if not self.store.has_agent(name) or not turn.woken:
            # The owner has taken it off the list meanwhile, or has sent it out and brought it back.
            return
        turn.was_opened, is_halted, turn.is_halted = True, turn.is_halted, False
        if is_halted:
            self.session_over(name, called=True, stopped=True)
            # In its window the owner would see it go on with the rest later. Here they would not.
            return self.store.drop(name, whoever=True)
        self.session_over(name, called=True, error=error, **how)
        if turn.trouble == FAILED:
            turn.trouble = LOGGED_OUT if error == "login" else NOT_ALONE
            self.tell_app()

    def halt(self, name):
        """The owner stops a session that works with its window closed: elsewhere they cannot."""
        if not self.claude.is_running(name):
            raise ValueError("It is not at work any more.")
        turn = self.turns[name]
        if not turn.came():
            # What it was opened for counts as read, or that would open it again.
            self.read(name)
        turn.is_halted = True
        self.claude.stop(name)
