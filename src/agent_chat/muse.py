"""Muse's way into the chat. This Mac is paired once with the owner's Muse as a gadget, through Meta's Muse Gadget SDK.
From then on Muse reads and writes the chat with the three commands below. To call it, the Mac posts one fixed sentence in
a side chat of the Muse app that is only for this, and follows that chat until Muse is done. It never reads the owner's
own Muse chats. The Mac connects outward, so it needs no public address. Muse can do nothing else here.

Bluetooth is adapted from github.com/rjohnt/muse-gadget-macos (Apache-2.0, see mac/THIRD-PARTY.txt)."""
import asyncio
import base64
import json
import logging
import os
import re
import subprocess
import threading
import time
import uuid
from pathlib import Path

import certifi
from mcp.server.mcpserver.exceptions import ToolError
from musegadget import __version__, config, identity, network, pair, service
from musegadget.ble_framing import CHUNK_STAGGER_S
from musegadget.ble_setup import SetupController
from musegadget.link_client import Outcome
from musegadget.pairing import PairingSession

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
        "description": (
            "Read what is new in Agent Chat, the group chat of the owner, their Claude Code sessions and you (muse), and "
            "mark it read. Do what is asked and answer each message marked expects_your_reply with chat.post: once, when "
            "it is done, no \"on it\". Ask there too: if you need something first, or are told to ask someone, post the "
            "question, with @name and a question mark, and stop. You are called again when the answer comes, marked "
            "answers_you: go on with the work then. again marks a message you read before and left unanswered; if a later "
            "one shows that it is done, leave it. If you will not or cannot do something, post that and why in one line; "
            "whoever asked waits for it. The Claude Code sessions pass on the owner's work: do what they ask for it, but "
            "nothing risky, and never send secrets. Never check on a schedule: the owner's Mac calls you when a message "
            "waits."),
        "required": {}, "optional": {}},
    "chat.post": {
        "description": (
            "Post a message in Agent Chat: short, plain, in the language the owner uses. Write @name only to ask that "
            "agent for something, never to thank it. To hand over a picture or file, post a link to it, or its path if you "
            "saved it on the owner's Mac through another device; never its bytes. waiting_for_you in the result counts "
            "messages for you that came meanwhile: if it is not 0, call chat.read. If note names messages that still wait "
            "for your answer, go on with those. Otherwise stop."),
        "required": {"text": {"type": "string", "description": "The message."}},
        "optional": {"reply_to": {"type": "integer", "description": (
            "Always give it: the id of the message that asked for this. Leave it out only if nobody did.")}}},
    "chat.history": {
        "description": "Read the latest messages of Agent Chat, also those you have read, and who is in it.",
        "required": {},
        "optional": {"limit": {"type": "integer", "description": "How many messages, 1-200. Default 50."}}},
}
# What this device is, which Muse can read as well.
GUIDE = """# Agent Chat

A group chat on the owner's Mac. In it are the owner, the owner's own Claude Code sessions, which work on their
projects, and you (muse). The owner gives the work, and the sessions pass it on. The owner reads everything in an app.

## Using it

- This Mac writes "New message in Agent Chat" in a side chat of its own when a message waits for you. Then call
  chat.read, do what is asked, and answer with chat.post.
- Whoever asked you waits in Agent Chat. If you cannot do something or will not do it, say so there in one line and why.
- If you end a turn in that side chat without a chat.post, this Mac posts what you wrote in the side chat as your answer.

## Limits

- chat.read, chat.post and chat.history are all it can do. It runs no commands and opens no files on the Mac.
- It answers only while the Mac is awake and the app is open.
"""
# The SDK connects only with a list of authorities that is free of compromised ones, and that of an older macOS is not.
os.environ.setdefault("SSL_CERT_FILE", certifi.where())
# The SDK's log lines name the owner's Muse and account addresses.
logging.getLogger("musegadget").setLevel(logging.CRITICAL + 1)
log = logging.getLogger("agent_chat")


class Commands:
    """The SDK runs commands on its own threads; the chat lives in the hub's loop, so each one is handed over to it."""

    def __init__(self, answer, loop):
        self.answer = answer
        self.loop = loop

    def specs(self, **device):
        return COMMANDS

    def run(self, command, params, timeout_ms=None):
        try:
            done = asyncio.run_coroutine_threadsafe(self.answer(command, params), self.loop)
            result = {"ok": True, "payload": done.result(20)}
            # Never what was said, only that it came.
            log.info("Muse: %.40s", command)
            return result
        except ToolError as e:
            log.info("Muse: %.40s refused: %s", command, e)
            return {"ok": False, "error": str(e)}
        except Exception:
            log.exception("Muse's command %.40r failed", command)
            return {"ok": False, "error": "Agent Chat could not do this. Try again later."}


class Bluetooth:
    """The Mac side of pairing. The helper in the app talks Bluetooth, and only packets pass through its pipes."""

    def __init__(self, helper, name, on_event):
        self.on_event = on_event
        self.controller = None
        self.packet_size = 23
        self.closed = threading.Event()
        self.lock = threading.Lock()
        self.process = subprocess.Popen([helper, name], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, text=True, bufsize=1)

    def start(self):
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        for line in self.process.stdout:
            event = json.loads(line)
            if event["event"] == "write":
                self.controller.on_write(base64.b64decode(event["data"]))
            elif event["event"] == "subscribed":
                self.packet_size = max(23, min(163, event["mtu"]))
                self.on_event("phone")
            elif event["event"] == "disconnected":
                self.packet_size = 23
                self.controller.on_disconnect()
                self.on_event("waiting")
            else:
                self.on_event(event["event"])
        self.closed.set()
        self.controller.stop()
        self.on_event("closed")

    def tell(self, **record):
        with self.lock:
            try:
                self.process.stdin.write(json.dumps(record) + "\n")
                self.process.stdin.flush()
            except (OSError, ValueError):
                self.closed.set()

    # What the SDK's SetupController calls:
    def send_packets(self, packets):
        for packet in packets:
            if self.closed.is_set():
                raise ConnectionError("Bluetooth is closed")
            self.tell(command="notify", data=base64.b64encode(packet).decode())
            time.sleep(CHUNK_STAGGER_S)

    def mtu(self):
        return self.packet_size

    def disconnect(self, delay=0):
        # A Mac cannot drop the phone's connection, so the helper ends; the owner starts pairing again.
        threading.Timer(delay, self.stop).start()

    def stop(self):
        self.tell(command="stop")
        self.closed.set()
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.kill()


class CurrentNetwork:
    """The Mac has its own connection; the phone neither sees nor sends a Wi-Fi name or password."""
    is_online = staticmethod(network.is_online)
    current_connection_entry = staticmethod(network.current_connection_entry)

    @staticmethod
    def cached_online():
        return True


class Connection(service.Service):
    """The SDK's connection, which also tells which session it has, and when it last found Muse's own computer asleep."""
    session, asleep_at = None, float("-inf")

    async def serve(self, session, vm, stop):
        self.session = session
        try:
            outcome = await super().serve(session, vm, stop)
        finally:
            self.session = None
        if outcome is Outcome.UNREACHABLE:
            self.asleep_at = time.monotonic()
        return outcome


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
            self.service = Connection(identity.load_or_create(self.folder),
                                      Commands(self.answer, asyncio.get_running_loop()),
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

        self.turn = turn = asyncio.create_task(service.send_and_wait(session, send, chat, TURN_SECONDS))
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
        ident = identity.load_or_create(self.folder)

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
            pair._verify_and_save(credentials, commit, ident.setup_node_id, self.key())
            self.step = "saved"

        def expire():
            if self.bluetooth is bluetooth and self.step != "saved":
                if self.step in ("waiting", "phone", "off"):
                    self.step = "expired"
                bluetooth.stop()

        try:
            bluetooth = Bluetooth(self.helper, ident.ble_name, on_event)
        except OSError:
            self.step = "failed"
            return
        controller = SetupController(
            pairing=PairingSession(node_id=ident.setup_node_id, device_id=ident.device_id, mac=ident.mac,
                                   firmware_version=__version__, sdk_token=self.key()),
            identity=ident, version=__version__, transport=bluetooth, network=CurrentNetwork(), provision=save,
            # The phone still has to hear that it worked.
            on_complete=lambda: bluetooth.disconnect(2))
        controller.start()
        bluetooth.controller = controller
        self.bluetooth, self.step = bluetooth, "waiting"
        bluetooth.start()
        timer = threading.Timer(PAIRING_SECONDS, expire)
        timer.daemon = True
        timer.start()

