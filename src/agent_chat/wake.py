"""Wakes Muse. This Mac is paired once with the owner's Muse as a gadget, through Meta's Muse Gadget SDK; from then on
it can post one fixed sentence in the owner's Muse chat, which makes Muse come and read. Muse can run nothing here.

Bluetooth and verify_and_save are adapted from github.com/rjohnt/muse-gadget-macos (Apache-2.0, see mac/THIRD-PARTY.txt)."""
import asyncio
import base64
import json
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from musegadget import config, identity, muse_api, network, service
from musegadget.ble_framing import CHUNK_STAGGER_S
from musegadget.ble_setup import ProvisionFailed, SetupController
from musegadget.pairing import PairingSession

# It never carries chat text: Muse reads that itself, with its own key.
SENTENCE = ("New message in agent-chat. Call get_new_messages, do what it asks, and answer in that chat "
            "with reply, not here.")
KEY = re.compile(r"mgst_[A-Za-z0-9_-]{43}")
PAIRING_SECONDS = 600

# A gadget has to name a command; this one does nothing, and every call to it is refused.
service.COMMAND_SPECS = {"agent_chat.status": {
    "description": "Agent Chat only posts messages. This does nothing.", "required": {}, "optional": {}}}
# The SDK's log lines name the owner's Muse and account addresses.
logging.getLogger("musegadget").setLevel(logging.CRITICAL + 1)
log = logging.getLogger("agent_chat")


class NoCommands:
    def run(self, command, params, timeout_ms=None):
        return {"ok": False, "error": "This device runs no commands."}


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
    is_online = staticmethod(network.is_online)

    @staticmethod
    def current_connection_entry():
        # The Mac is online already; the phone neither sees nor sends a Wi-Fi name or password.
        return {"ssid": network.CURRENT_CONNECTION_LABEL, "rssi": -40, "secure": False}


class Waker:
    def __init__(self, folder, helper):
        self.folder = Path(folder)
        self.helper = helper
        self.service = self.task = None
        self.started_at = float("-inf")
        # How pairing goes, for the app: waiting, phone, saved; or why it ended: off, denied, failed, expired.
        self.step = None
        self.bluetooth = None
        # Start and Close may be pressed quickly one after the other; one helper runs at most.
        self.pairing_lock = threading.RLock()

    def key(self):
        try:
            return (self.folder / config.SDK_TOKEN_FILE).read_text().strip()
        except OSError:
            return None

    def save_key(self, key):
        if not KEY.fullmatch(key):
            raise ValueError("This is not a wake key: it starts with mgst_ and has 48 characters.")
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.folder / config.SDK_TOKEN_FILE
        fresh = path.with_suffix(".tmp")
        with os.fdopen(os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            f.write(key)
        os.replace(fresh, path)

    def is_paired(self):
        return config.load_json(config.PAIRING_FILE, self.folder) is not None

    def is_connected(self):
        session = self.service and self.service._current
        return bool(session and session.registered_at)

    def state(self):
        """For the app; it never holds the key."""
        paired = self.is_paired()
        # A pairing that Muse removed later has to be made again.
        step = None if self.step == "saved" and not paired else self.step
        return {"available": bool(self.helper), "key": bool(self.key()), "paired": paired,
                "connected": self.is_connected(), "step": step,
                "name": identity.load_or_create(self.folder).ble_name if self.key() else None}

    def keep_connected(self, wanted):
        """Called every second: connected while Muse is in the chat and this Mac is paired."""
        running = self.task and not self.task.done()
        wanted = wanted and self.is_paired()
        if wanted and not running and time.monotonic() - self.started_at > 10:
            self.started_at = time.monotonic()
            # The SDK reads its files from the folder this names.
            os.environ[config.STATE_DIR_ENV] = str(self.folder)
            self.service = service.Service(identity.load_or_create(self.folder), NoCommands(), sdk_token=self.key(),
                                           display_name="Agent Chat")
            self.task = asyncio.create_task(self.service.run())
        elif running and not wanted:
            self.service.stop()

    async def wake(self):
        """Posts the sentence in the owner's Muse chat; returns whether it got there."""
        session = self.service and self.service._current
        if not session or not session.registered_at:
            return False
        try:
            result = await session.send_chat(SENTENCE)
            if not result["ok"]:
                log.warning("Muse could not be woken: HTTP %s", result["status"])
            return result["ok"]
        except (TimeoutError, ConnectionError, ValueError):
            # Sent, but the answer was lost or too long. A second one would cost Muse a second turn.
            return True
        except Exception as e:
            log.warning("Muse could not be woken: %s", type(e).__name__)
            return False

    async def stop(self, longest=4):
        await asyncio.to_thread(self.stop_pairing)
        if self.task:
            # It may be saving a renewed pairing, without which the owner would have to pair again.
            self.service.stop()
            await asyncio.wait({self.task}, timeout=longest)

    async def forget(self):
        # Gone first, so nothing connects again; and again after what was still being saved.
        config.delete_json(config.PAIRING_FILE, self.folder)
        await self.stop(longest=20)
        for name in (config.PAIRING_FILE, config.SDK_TOKEN_FILE):
            config.delete_json(name, self.folder)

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
            raise ValueError("Save the wake key first.")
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
            verify_and_save(credentials, commit, self.folder)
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
            pairing=PairingSession(node_id=ident.node_id, device_id=ident.device_id, mac=ident.mac,
                                   firmware_version="0.1.0-macos", sdk_token=self.key()),
            identity=ident, version="0.1.0-macos", transport=bluetooth, network=CurrentNetwork(), provision=save,
            # The phone still has to hear that it worked.
            on_complete=lambda: bluetooth.disconnect(2))
        controller.start()
        bluetooth.controller = controller
        self.bluetooth, self.step = bluetooth, "waiting"
        bluetooth.start()
        timer = threading.Timer(PAIRING_SECONDS, expire)
        timer.daemon = True
        timer.start()


def verify_and_save(credentials, commit, folder):
    """Keeps what the phone sent only if it points to Meta's own servers and they accept it."""
    host = credentials.noise_host or service.DEFAULT_NOISE_HOST
    if muse_api.api_root(credentials.api_url_v2) != muse_api.API_BASE or not re.fullmatch(r"[a-z0-9.-]+\.metaaivm\.com", host):
        raise ProvisionFailed("auth_failed")
    if not muse_api.fetch_vms_with_status(credentials.access_token)[0]:
        raise ProvisionFailed("auth_failed")

    def save():
        config.save_json(config.PAIRING_FILE, {
            "access_token": credentials.access_token, "refresh_token": credentials.refresh_token,
            "api_url_v2": muse_api.API_BASE, "noise_host": host, "access_token_saved_at": int(time.time()),
            "token_type": "device"}, folder)
        return True
    if not commit(save):
        raise ProvisionFailed("error_storage")
