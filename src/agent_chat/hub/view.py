import contextlib
import time
from datetime import UTC, datetime

from ..agents.sessions.claude import LOGS
from ..chat.clock import ago
from ..chat.lines import (
    DOES_NOT_COME,
    MUSE_ASLEEP,
    MUSE_OFFLINE,
    NO_MUSE,
    NOT_ALONE,
    NOT_OPENED,
    NOT_YET,
    PAUSED,
)
from ..chat.messages import CODEX, GUESTS, MUSE, PICKLE, wants
from ..store.agents import runs
from .messages.inbox import pick

# What the app gets of a message, and what the agents get.
FOR_APP = ("id", "sender", "text", "at", "reply_to", "to", "news", "kind")
FOR_WALL = ("id", "sender", "at", "n", "path", "copy", "small", "width", "height")
# How many of the latest messages are looked at for what the owner is told of on their phone.
PHONE_NEWS = 200


class View:
    """What the owner's page and phone show."""

    def why_away(self, row, state):
        """What keeps an agent from coming, or what the owner has to do for it; None if nothing."""
        name, kind = row["name"], row["kind"]
        if kind == MUSE and not self.link.is_paired():
            return NO_MUSE
        if kind == MUSE and not self.is_muse_reachable():
            return MUSE_ASLEEP if self.link.is_asleep() else MUSE_OFFLINE
        if kind == PICKLE and (problem := self.pickle.problem()):
            return problem
        if kind == PICKLE and not row["seen"]:
            return NOT_YET
        if state != "away" or not row["key_hash"] or self.claude.is_running(name):
            return None
        if self.is_closed(row):
            turn = self.turns[name]
            return self.obstacle(row) or self.last_trouble(row) or (None if self.opens(row) else NOT_OPENED if turn.refused else NOT_ALONE if turn.was_opened else None)
        if not runs(row):
            return None
        if kind == CODEX and self.codex.is_paused(row):
            return PAUSED
        return self.turns[name].trouble or (DOES_NOT_COME[kind] if kind == PICKLE or self.stays_away(name) else None)

    def news_after(self, id):
        """What the owner is told of on their phone: the messages after this one that are for them and that they have not seen."""
        after, asking = max(id, self.store.number("owner_seen")), self.store.open_questions()
        msgs = [m for m in self.store.read_messages(PHONE_NEWS) if m["news"] and m["id"] > after]
        found = self.store.pictures(msgs[0]["id"], msgs[-1]["id"]) if msgs else {}
        return [pick(m, ("id", "sender")) | {
            "kind": m["sender"] if m["sender"] in GUESTS else m.get("kind"), "text": m["text"][:1000], "asks": m["id"] in asking,
            "small": next((p["small"] for p in found.get(m["id"], []) if p["small"]), None)} for m in msgs]

    def for_app(self, msgs):
        found = self.store.pictures(msgs[0]["id"], msgs[-1]["id"]) if msgs else {}
        def asks(m):
            return any(wants(m, name) for name in m["names"]) if m["names"] else m["sender"] == "owner" and not m.get("thanks")
        # about: the message it goes back to, also where its sender did not say so. asks: it wants something of an agent.
        return [pick(m, FOR_APP) | {"about": (self.store.before(m) or {"id": None})["id"], "asks": asks(m), "pictures": found.get(m["id"], [])}
                for m in msgs]

    def wall(self, limit, before):
        """The pictures of the chat, each with what was asked for, or else what came with it."""
        found = []
        for picture in self.store.all_pictures(limit, before):
            asked = self.store.before(picture)
            # Muse draws what the owner asked for. A session tells the owner itself what it shows.
            if asked and asked["sender"] == "owner" and picture["sender"] != MUSE:
                asked = None
            found.append(pick(picture, FOR_WALL) | {"asked": (asked or picture)["text"][:300]})
        return found

    def last_sign(self, name):
        """When a session last did anything. Claude Code and Codex write down all that a session does, and add nothing while it
        waits for the owner's yes in its own window. None if there is no such log."""
        looked, at = self.signs.get(name, (float("-inf"), None))
        if time.monotonic() - looked > 10:
            at, row = None, self.store.row(name)
            with contextlib.suppress(OSError):
                if row and row["kind"] == CODEX:
                    at = self.codex.last_sign(row)
                elif row and row["session"]:
                    logs = list(LOGS.expanduser().glob(f"*/{row['session']}.jsonl"))
                    # Its helpers write down theirs beside it.
                    signs = [file.stat().st_mtime for log in logs for file in (log, *log.with_suffix("").glob("subagents/**/*.jsonl"))]
                    at = datetime.fromtimestamp(max(signs), UTC).isoformat(timespec="seconds") if signs else None
            self.signs[name] = time.monotonic(), at
        return at

    def agents(self):
        """What the page shows of the agents, the same for all."""
        # While its turn goes on, an agent may still be at what its last answer seems to cover.
        owed = {is_at_it: self.store.owed_to_owner(covered=is_at_it) for is_at_it in (True, False)}
        waits, rows = self.store.waits_for(), {r["name"]: r for r in self.store.rows()}
        agents = self.store.list_agents()
        for agent in agents:
            name, row = agent["name"], rows[agent["name"]]
            task = self.store.message(agent["task"]) if (agent["task"] or 0) > self.store.number("cleared_after") else None
            agent["task"] = pick(task, ("id", "sender")) | {"text": task["text"][:300]} if task else None
            if agent["state"] == "working" and not self.is_here(name):
                # Its turn is over, though it did not say so.
                agent["state"] = self.store.state(row | {"working": None})
            agent["owes"], agent["waits_for"] = owed[agent["state"] == "working"].get(name, []), waits.get(name, [])
            if agent["state"] == "working" and agent["kind"] not in GUESTS:
                # What it does all the time is no news each time.
                sign = self.last_sign(name)
                agent["heard"], agent["asked"] = "now" if sign and sign > ago(minutes=5) else sign, self.asked_at(row)
            if note := self.why_away(row, agent["state"]):
                agent["note"] = note
            agent["opens"] = agent["state"] == "away" and self.opens(row)
            agent["unseen"], agent["closed"] = self.claude.is_running(name), self.is_closed(row)
            # The message that calls it now, if one waits for it.
            agent["waits"] = (self.call_for(name) or (None,))[0]
            if agent["opens"]:
                asked = self.asked_by_name(name)
                agent["waits"] = asked[-1]["id"] if asked else None
            if name == MUSE:
                agent["paired"] = self.link.is_paired()
            if name == PICKLE:
                agent["quick"] = self.is_pickle_quick
        return agents
