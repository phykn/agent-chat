"""Muse's way into the chat. This Mac is paired once with the owner's Muse as a gadget, through Meta's Muse Gadget SDK.
From then on Muse reads and writes the chat with the three commands below. To call it, the Mac posts one fixed sentence in
a side chat of the Muse app that is only for this, and follows that chat until Muse is done. It never reads the owner's
own Muse chats. The Mac connects outward, so it needs no public address. Muse can do nothing else here.

What takes the SDK's network and Bluetooth parts is in gadget.py, loaded when it is first needed."""
import asyncio
import importlib
import logging
import os
import re
import threading
import time
import uuid
from pathlib import Path

from musegadget import config, identity

from ..rules import MARKS, RULES

# It never carries chat text: Muse reads that itself.
SENTENCE = ("New message in Agent Chat. On the device \"Agent Chat\", call chat.read, do what it asks, and answer there "
            "with chat.post, not here. Use only that device for it, no agent-chat MCP server.")
KEY = re.compile(r"mgst_[A-Za-z0-9_-]{43}")
PAIRING_SECONDS = 600
SIDE_CHAT_FILE = "side_chat"
# How long a turn of Muse is followed (a picture or a page takes it minutes), and how long the Mac waits until it can.
TURN_SECONDS = 1800
OPENING_SECONDS = 30

# All that Muse can do on this Mac. It reads these descriptions, so its rules for the chat are here.
COMMANDS = {
    "chat.read": {
        "description": f"""\
Read what is new for you (muse) in Agent Chat, the group chat of the owner and their AIs: Pickle, Muse, Claude Code and Codex.

1. Do what is asked.
2. Answer with chat.post. In reply_to, name every message that your answer settles, and no other: "12,13".
3. Stop. This Mac calls you when something new comes, so never wait or check for it by yourself.

Marks on a message:
{MARKS}

Rules:
{RULES}
- Before you ask the owner something, look in chat.history: they may have said it already.
- If you cannot or will not do something, say so and why in one line.""",
        "required": {}, "optional": {}},
    "chat.post": {
        "description": """\
Post a message in Agent Chat. To show a picture or file, post a link to it, never its bytes. If another device of yours can save files on the owner's Mac, save it there and post its full path in backticks instead, one path for each picture.

Then look at the result:
1. If there is a note, do what it says.
2. If waiting_for_you is not 0, call chat.read.
3. Otherwise stop, and write nothing more in the side chat.""",
        "required": {"text": {"type": "string", "description": "The message."}},
        "optional": {
            "reply_to": {"type": "string", "description": "The id of the message that you answer, or of several: \"12,13\". Leave it out only for something new."},
            "working": {"type": "boolean", "description": (
                "true: this only says that you have started, for a message marked also_for. Post the result later without it.")}}},
    "chat.history": {
        "description": """\
Read the latest messages of Agent Chat, also those that are not for you, and who is in it.

The state of each AI: listening (answers now), asleep (comes when you ask it by name), working (answers when it is done), away (gets your message when it is back).""",
        "required": {},
        "optional": {"limit": {"type": "integer", "description": "How many messages, 1-200. Default 50."}}},
}
# What this device is, which Muse can read as well.
GUIDE = """# Agent Chat

The group chat of the owner and their AIs: Pickle, Muse, Claude Code and Codex. The owner reads all of it in an app on this Mac.

When a message waits for you, this Mac writes "New message in Agent Chat" in a side chat of its own. Then:

1. Call chat.read.
2. Do what is asked.
3. Answer with chat.post, not in the side chat.

Limits:

- chat.read, chat.post and chat.history are all this device can do. It runs no commands and opens no files.
- It answers only while the Mac is awake and the app is open.
"""
# The SDK's log lines name the owner's Muse and account addresses.
logging.getLogger("musegadget").setLevel(logging.CRITICAL + 1)
log = logging.getLogger("agent_chat")


def load_gadget():
    return importlib.import_module(".gadget", __package__)


class MuseLink:
    def __init__(self, folder, helper, answer):
        self.folder = Path(folder)
        self.helper = helper
        # The hub's coroutine that runs a command of Muse.
        self.answer = answer
        self.forgetting = False
        self.service = self.task = None
        # The turn of Muse this Mac started last.
        self.turn = None
        self.started_at = float("-inf")
        # How pairing goes, for the app: waiting, phone, saved; or why it ended: off, denied, failed, expired.
        self.step = None
        self.bluetooth = None
        # Start and Close may be pressed quickly one after the other; one helper runs at most.
        self.pairing_lock = threading.RLock()
        # The SDK keeps its files in the folder this names.
        os.environ[config.STATE_DIR_ENV] = str(self.folder)
        self.name_device()

    def name_device(self):
        """The SDK wants the name this Mac was paired under next to the pairing; versions before 2026-12 left it out."""
        pairing = config.load_json(config.PAIRING_FILE, self.folder)
        if pairing and "node_id" not in pairing:
            ident = identity.load_or_create(self.folder)
            config.save_json(config.PAIRING_FILE, {**pairing, "node_id": f"homelink-{ident.suffix}"}, self.folder)

    def key(self):
        try:
            return (self.folder / config.SDK_TOKEN_FILE).read_text().strip()
        except OSError:
            return None

    def save_key(self, key):
        if not KEY.fullmatch(key):
            raise ValueError("This is not a Muse connection key: it starts with mgst_ and has 48 characters.")
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.folder / config.SDK_TOKEN_FILE
        fresh = path.with_suffix(".tmp")
        with os.fdopen(os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            f.write(key)
        os.replace(fresh, path)

    def is_paired(self):
        return not self.forgetting and config.load_json(config.PAIRING_FILE, self.folder) is not None

    def session(self):
        """The connection, while Muse has this Mac registered on it."""
        session = self.service and self.service.session
        return session if session and session.registered_at else None

    def is_connected(self):
        return self.session() is not None

    def connected_since(self):
        session = self.session()
        return session.registered_at if session else float("-inf")

    def is_asleep(self):
        """Muse's own computer sleeps, and only the Muse app wakes it. The SDK looks again once a minute."""
        return bool(self.service) and not self.is_connected() and time.monotonic() - self.service.asleep_at < 150

    def state(self):
        """For the app; it never holds the key."""
        paired = self.is_paired()
        # A pairing that Muse removed later has to be made again.
        step = None if self.step == "saved" and not paired else self.step
        return {"available": bool(self.helper), "key": bool(self.key()), "paired": paired,
                "connected": self.is_connected(), "step": step,
                "name": identity.load_or_create(self.folder).ble_name if self.key() else None}

    def keep_connected(self):
        """Called every second: connected while this Mac is paired."""
        running = self.task and not self.task.done()
        wanted = self.is_paired()
        if wanted and not running and time.monotonic() - self.started_at > 10:
            self.started_at = time.monotonic()
            gadget = load_gadget()
            self.service = gadget.Connection(identity.load_or_create(self.folder),
                                             gadget.Commands(self.answer, asyncio.get_running_loop()),
                                             sdk_token=self.key(), display_name="Agent Chat",
                                             model_id="agent-chat", model_name="Agent Chat", guide=GUIDE)
            self.task = asyncio.create_task(self.service.run())
        elif running and not wanted:
            self.service.stop()

    def side_chat(self):
        path = self.folder / SIDE_CHAT_FILE
        if not path.exists():
            path.write_text(str(uuid.uuid4()))
        return path.read_text()

    def at_work(self):
        """Whether Muse is known to be at work: this Mac called it, and has not seen its turn end."""
        return self.turn is not None and not self.turn.done()

    async def wake(self, on_end):
        """Posts the sentence in the side chat and returns whether it got there. Once Muse's turn is over, on_end gets
        what Muse wrote in the side chat. If the end is not seen, on_end is not called."""
        session = self.session()
        if not session:
            return False
        if self.turn:
            self.turn.cancel()
        chat, sending = self.side_chat(), asyncio.get_running_loop().create_future()

        def send():
            # However often it is called, the sentence goes out once: each one costs Muse a turn.
            if not sending.done():
                sending.set_result(asyncio.ensure_future(self.send(session, chat)))
            return asyncio.shield(sending.result())

        def over(turn):
            if turn is self.turn and not turn.cancelled() and not turn.exception():
                answer = turn.result()
                if answer.get("reply") is not None and not answer.get("partial"):
                    on_end(answer["reply"])

        self.turn = turn = asyncio.create_task(load_gadget().service.send_and_wait(session, send, chat, TURN_SECONDS))
        turn.add_done_callback(over)
        await asyncio.wait({turn, sending}, timeout=OPENING_SECONDS, return_when=asyncio.FIRST_COMPLETED)
        if turn.cancelled():
            # The app is closing, or the owner disconnected Muse.
            return False
        if not sending.done():
            log.warning("Muse is called without following its turn")
            turn.cancel()
        return (await send())["ok"]

    async def send(self, session, chat):
        try:
            result = await session.send_chat(SENTENCE, chat)
        except (TimeoutError, ConnectionError, ValueError):
            # Sent, but the answer was lost or too long. A second one would cost Muse a second turn.
            return {"ok": True}
        except Exception as e:
            result = {"ok": False, "status": type(e).__name__}
        if not result["ok"]:
            log.warning("Muse could not be woken: %s", result["status"])
            if result["status"] in (400, 404, 409, 410, 422):
                # The owner may have deleted the side chat. The next call starts another.
                config.delete_json(SIDE_CHAT_FILE, self.folder)
        return result

    async def stop(self, longest=9):
        await asyncio.to_thread(self.stop_pairing)
        if self.turn:
            self.turn.cancel()
        if self.task:
            # It may be saving a renewed pairing, without which the owner would have to pair again; the SDK takes up to
            # eight seconds for that.
            self.service.stop()
            await asyncio.wait({self.task}, timeout=longest)

    async def forget(self):
        # Nothing connects again meanwhile, and what was still being saved goes too.
        self.forgetting = True
        try:
            await self.stop(longest=20)
            config.forget_owner(self.folder)
            for name in (config.SDK_TOKEN_FILE, SIDE_CHAT_FILE):
                config.delete_json(name, self.folder)
        finally:
            self.forgetting = False

    def stop_pairing(self):
        with self.pairing_lock:
            bluetooth, self.bluetooth, self.step = self.bluetooth, None, None
            if bluetooth:
                # What the phone still sends is refused.
                bluetooth.controller.on_disconnect()
                bluetooth.stop()

    def start_pairing(self):
        with self.pairing_lock:
            self.start_bluetooth()

    def start_bluetooth(self):
        if not self.helper:
            raise ValueError("Pairing needs the Agent Chat app.")
        if not self.key():
            raise ValueError("Save the Muse connection key first.")
        if self.is_paired():
            raise ValueError("This Mac is already paired with your Muse.")
        self.stop_pairing()
        gadget, ident = load_gadget(), identity.load_or_create(self.folder)

        def on_event(event):
            # Events of an attempt the owner has replaced or stopped change nothing.
            if self.bluetooth is not bluetooth or self.step == "saved":
                return
            if event == "closed":
                if self.step in ("waiting", "phone", "off"):
                    self.step = "failed"
            elif event in ("waiting", "phone", "off", "denied", "failed"):
                self.step = event

        def save(credentials, commit):
            # Kept only if it names Meta's own servers and they accept it.
            gadget.pair._verify_and_save(credentials, commit, ident.setup_node_id, self.key())
            self.step = "saved"

        def expire():
            if self.bluetooth is bluetooth and self.step != "saved":
                if self.step in ("waiting", "phone", "off"):
                    self.step = "expired"
                bluetooth.stop()

        try:
            bluetooth = gadget.Bluetooth(self.helper, ident.ble_name, on_event)
        except OSError:
            self.step = "failed"
            return
        controller = gadget.SetupController(
            pairing=gadget.PairingSession(node_id=ident.setup_node_id, device_id=ident.device_id, mac=ident.mac,
                                          firmware_version=gadget.__version__, sdk_token=self.key()),
            identity=ident, version=gadget.__version__, transport=bluetooth, network=gadget.CurrentNetwork(), provision=save,
            # The phone still has to hear that it worked.
            on_complete=lambda: bluetooth.disconnect(2))
        controller.start()
        bluetooth.controller = controller
        self.bluetooth, self.step = bluetooth, "waiting"
        bluetooth.start()
        timer = threading.Timer(PAIRING_SECONDS, expire)
        timer.daemon = True
        timer.start()

