"""What the link to Muse needs of the Muse Gadget SDK's network and Bluetooth parts. Loading them takes a while, so the hub
does it once it answers.

Bluetooth is adapted from github.com/rjohnt/muse-gadget-macos (Apache-2.0, see mac/THIRD-PARTY.txt)."""
import asyncio
import base64
import json
import logging
import os
import subprocess
import threading
import time

import certifi

# muse.py takes some of these from here, so that it loads none of them itself.
from musegadget import __version__, network, pair, service
from musegadget.ble_framing import CHUNK_STAGGER_S
from musegadget.ble_setup import SetupController
from musegadget.link_client import Outcome
from musegadget.pairing import PairingSession

from ..core.store import Refused
from .muse import COMMANDS

# The SDK connects only with a list of authorities that is free of compromised ones, and that of an older macOS is not.
os.environ.setdefault("SSL_CERT_FILE", certifi.where())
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
        except Refused as e:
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
