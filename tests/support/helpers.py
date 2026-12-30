"""What several of the tests need."""
import asyncio
import struct
import time
import zlib

from agent_chat.chat.clock import ago


def until(done, seconds=5):
    end = time.monotonic() + seconds
    while not (result := done()):
        assert time.monotonic() < end, "it did not happen"
        time.sleep(0.02)
    return result


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


PNG = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 30, 20, 8, 2, 0, 0, 0))
       + chunk(b"IDAT", zlib.compress((b"\0" + b"\x40\x80\xc0" * 30) * 20)) + chunk(b"IEND", b""))


def read_minutes_ago(store, agent, minutes=6):
    """As if the agent had read its messages that long ago."""
    store.db.execute("update requests set read_at = ? where agent = ?", (ago(minutes=minutes), agent))


def said_minutes_ago(hub, minutes):
    """As if all that is in the chat had been said that long ago."""
    hub.store.db.execute("update messages set at = ?", (ago(minutes=minutes),))
    hub.scored.clear()


def command(hub, name, **params):
    return asyncio.run(hub.muse_command(name, params))


class FakeLink:
    def __init__(self, wake=None):
        self.paired = self.connected = True
        self.wake = wake
        self.since = float("-inf")
        self.busy = self.asleep = False

    def at_work(self):
        return self.busy

    def is_asleep(self):
        return self.asleep

    def connected_since(self):
        return self.since

    def keep_connected(self):
        pass

    def is_paired(self):
        return self.paired

    def is_connected(self):
        return self.connected

    async def forget(self):
        self.paired = self.connected = False


def woken_for(hub):
    due = hub.due("muse")
    return due and due["call"]


def call_muse(hub):
    """This Mac calls Muse and follows its turn."""
    hub.called("muse", hub.due("muse"))
    hub.link.busy = True
    return hub.turns["muse"].woken


def later(hub, seconds, name="muse"):
    """As if so many seconds had passed since this agent did anything."""
    turn = hub.turns[name]
    for at in ("read_at", "at", "over_at", "took_at", "posted_at"):
        setattr(turn, at, getattr(turn, at) - seconds)
    if turn.woken:
        turn.woken["at"] -= seconds


def end_turn(hub, said):
    hub.link.busy = False
    hub.turn_over("muse", said)


def new(messages):
    """Of what an agent gets, the messages that are for it, without what only lets it follow the talk."""
    return [m for m in messages if not m.get("context")]


def last(store):
    return store.read_messages(1)[0]


def leave(store, name):
    store.db.execute("update agents set seen = ? where name = ?", (ago(minutes=3), name))
