import asyncio
import collections
import json
import os
import shutil
import time
from pathlib import Path

from ..agents.guests.muse import MuseLink
from ..agents.guests.pickle import PickleLink
from ..agents.sessions.claude import ClaudeSessions
from ..agents.sessions.codex import CodexSessions
from ..agents.sessions.process import boot_id
from ..chat.clock import ago
from ..chat.lines import CLEARED, COME_BACK, SENT_OUT, title
from ..chat.messages import CLAUDE, HUB, MUSE, NICKNAMES
from ..remote.phone import PhoneLink
from ..store import Refused
from .calling.calls import Calls
from .calling.closed import ClosedSessions
from .calling.ends import Ends
from .calling.guests import Guests
from .calling.out import SentOut
from .calling.waiting import Waiting
from .messages.answers import Answers
from .messages.inbox import Inbox
from .messages.pictures import Pictures
from .turn import Turn
from .view import View


class Hub(Waiting, Inbox, Answers, Calls, ClosedSessions, Ends, Guests, SentOut, Pictures, View):
    """What happens in the chat, whoever asks. Each part of it has a file of its own."""

    def __init__(self, cfg, store, home):
        self.cfg = cfg
        self.store = store
        self.home = Path(home)
        store.note_boot(boot_id())
        self.queues = set()
        # What the app got last of the agents and their questions, so that it hears only of changes.
        self.told_app = None
        # Set, and then replaced, when something new is in the chat.
        self.news = asyncio.Event()
        # How often somebody was asked to copy a picture, and when last.
        self.looked_for = {}
        # What each agent has not read yet.
        self.scored = {}
        # When the sessions last did something, and when that was looked up.
        self.signs = {}
        self.stopping = False
        # The app shares a key with its hub and its page. Anyone else who finds the port, such as another user of this Mac,
        # can neither read the chat there nor write as the owner.
        self.key = os.environ.pop("AGENT_CHAT_KEY", "")
        self.started_at = time.monotonic()
        # The app names its Bluetooth helper; without the app this Mac cannot be paired with Muse.
        self.link = MuseLink(self.home / "muse-wake", os.environ.get("AGENT_CHAT_PAIRING"), self.muse_command)
        self.linked_at, self.paired = time.monotonic(), self.link.is_paired()
        self.codex = CodexSessions(self.session_over)
        self.claude = ClaudeSessions(self.window_changed, self.window_over, json.loads(store.meta("opened") or "{}"))
        # The turns whose process is noted with their session, and when the processes of the others were looked at last.
        self.shown, self.counted_at = {name: pid for name, (pid, _) in self.claude.running.items()}, float("-inf")
        # The closed sessions that are just being opened; and where Claude Code has its settings, if the app may add its hook there.
        self.opening, self.settings_path = {}, None
        # When a script of Pickle's last asked, when those came that listen, and whether these leave no gap. If one did before this
        # start, it asks again within minutes.
        self.pickle_checked = self.started_at if store.meta("pickle_checked") >= ago(days=1) else float("-inf")
        self.pickle_listens, self.is_pickle_quick = collections.deque(maxlen=20), bool(store.meta("pickle_quick"))
        self.pickle = PickleLink(self.home / "pickle.json", self.pickle_command, self.lost_by_pickle)
        # The owner's phone, on which the same page shows.
        self.phone = PhoneLink(self.home / "phone.json", self.tell_app)
        self.pickle.other, self.phone.other = self.phone, self.pickle
        self.pickle.known = bool(store.meta("pickle_checked"))
        # A session that joined with an older version did not say which one it is, but its key has its name.
        for key in (self.home / "sessions").glob("*"):
            if not key.suffix and (name := store.find_agent(key.read_text())) and not store.row(name)["session"]:
                store.set_session(name, CLAUDE, key.name)
        self.turns = collections.defaultdict(Turn)
        self.resume_calls()
        store.comes, store.opens = self.comes, self.opens
        # A Muse that joined with an older version loses its key, and gets the names built in since.
        if muse := store.row(MUSE):
            store.renew_key(MUSE)
            store.set_aliases(MUSE, list(dict.fromkeys([*NICKNAMES[MUSE], *(muse["aliases"] or "").split()]))[:5])
        self.keep_pickle_in_chat()

    def identify(self, key):
        """The agent that this key belongs to."""
        name = self.store.find_agent(key)
        if not name:
            raise Refused(f"{SENT_OUT} {COME_BACK}" if self.store.is_sent_out(key) else
                          "Unknown or missing agent key: another session has taken this name, or the owner removed it "
                          "from the list. Run: agent-chat join")
        self.store.mark_seen(name)
        # It is there, whatever kept it from coming before.
        self.turns[name].refused = self.turns[name].retry_at = 0
        session = self.store.row(name)["session"]
        if self.turns[name].session not in (None, session):
            # Another one goes on under this name; what the last one was called for does not count for it.
            self.turns[name] = Turn()
        if self.turns[name].session != session:
            self.turns[name].session = session
            self.keep_sessions_in_reach()
        return name

    def broadcast(self, event):
        for queue in self.queues:
            queue.put_nowait(event)

    def state(self):
        """What the app shows beside the messages: who is in the chat, and which questions wait for the owner."""
        asked = [msg for id in self.store.open_questions() if (msg := self.store.message(id))]
        nicknames = {nick: meant | {"who": sorted(meant["who"])} for nick, meant in self.store.nicknames().items()}
        return {"agents": self.everyone(), "questions": self.for_app(asked), "nicknames": nicknames}

    def changed(self):
        """The parts of the state that are not as the app was told last."""
        told, self.told_app = self.told_app or {}, self.state()
        return {part: now for part, now in self.told_app.items() if part not in told or now != told[part]}

    def tell_app(self):
        """Brings the app up to date with the agents, if anything changed."""
        if self.queues and (changed := self.changed()):
            self.broadcast(changed)

    def stir(self):
        """Something new is in the chat: whoever waits for that looks."""
        news, self.news = self.news, asyncio.Event()
        news.set()

    def stop_waiting(self):
        """Ends the app's live streams and agents' waits, so the hub stops at once instead of cutting them off."""
        self.stopping = True
        self.broadcast(None)
        self.stir()

    def post(self, sender, text, reply_to=None, progress=False, sizes=None, named=()):
        msg = self.store.add_message(sender, text, reply_to, progress, sizes, named)
        if sender not in ("owner", HUB):
            self.store.mark_seen(sender)
            turn = self.turns[sender]
            turn.at = time.monotonic()
            if not progress:
                turn.posted_at = turn.at
        if self.queues:
            self.broadcast({"message": self.for_app([msg])[0], **self.changed()})
        self.stir()
        return msg

    def owner_says(self, text, reply_to=None, once=None, late=False):
        """Posts what the owner wrote. once: a number of the page's own for it, so that it is there once however often it is sent,
        also if this app has started anew meanwhile. late: it has waited for a connection and comes by itself. If it answers a
        question that is settled by now, it is not posted, and None comes back."""
        said = json.loads(self.store.meta("said") or "{}")
        if once and (msg := self.store.message(said.get(once, 0))):
            return msg
        if late and reply_to and self.store.is_settled(reply_to):
            return None
        msg = self.post("owner", text, reply_to)
        if once:
            self.store.set_meta("said", json.dumps(dict([*said.items(), (once, msg["id"])][-50:])))
        return msg

    def clear(self):
        """Deletes the whole history, with the copies of its pictures. An agent that waits for an answer to what another has
        not even read has to ask again."""
        unread = {a["name"]: [m for m in self.unread_calls(a["name"]) if m["sender"] not in ("owner", HUB)] for a in self.store.list_agents()}
        self.store.clear([m["id"] for msgs in unread.values() for m in msgs])
        self.told_app, self.looked_for = None, {}
        for turn in self.turns.values():
            turn.unread_from = turn.taken = turn.post = None
            turn.got = []
        shutil.rmtree(self.home / "pictures", ignore_errors=True)
        self.broadcast({"cleared": True})
        for name, msgs in unread.items():
            self.note(name, msgs, CLEARED.format(title(name)))

    def settings(self):
        return json.loads(self.store.meta("settings") or "{}")

    def change_settings(self, **changes):
        self.store.set_meta("settings", json.dumps(self.settings() | changes))
