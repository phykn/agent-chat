"""Starts the hub of a home: one at a time, on a port and a socket of its own."""
import asyncio
import errno
import fcntl
import functools
import logging
import os
import re
import signal
import socket
import threading
import time
from pathlib import Path

import uvicorn

from ..hub import Hub
from ..store import Store
from .app import build_app
from .config import read_config
from .sessions import serve_session

# How many half seconds to wait for what a hub that is still stopping holds.
PATIENCE = 20


def serve(home, stop_on_eof):
    if stop_on_eof:
        threading.Thread(target=stop_after_stdin, daemon=True).start()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    # Sessions of an older version call the hub every two seconds; per-request logs would grow the log without end.
    logging.getLogger("mcp").setLevel(logging.WARNING)
    lock = lock_home(home)
    cfg = read_config(home)
    cfg["port"] = free_port(home, cfg["port"])
    hub = Hub(cfg, Store(home / "chat.db"), home)
    if stop_on_eof and home == Path("~/.agent-chat").expanduser():
        hub.keep_sessions_in_reach(Path("~/.claude/settings.json").expanduser())

    HubServer(hub, by_app=stop_on_eof).run()
    lock.close()


class HubServer(uvicorn.Server):
    """Serves the app's page over HTTP and the sessions over a socket in the chat's folder. No other user of this Mac and no
    program that takes the port can stand in for either side there."""

    def __init__(self, hub, by_app=False, log_level=None):
        self.hub, self.by_app, self.door, self.tasks = hub, by_app, None, []
        app = build_app(hub)
        hub.phone.app = app
        hub.phone.headers = [(b"host", f"127.0.0.1:{hub.cfg['port']}".encode()), (b"cookie", f"agent-chat={hub.key}".encode())]
        super().__init__(uvicorn.Config(app, host="127.0.0.1", port=hub.cfg["port"], log_level=log_level,
                                        timeout_graceful_shutdown=2, access_log=False))

    async def startup(self, sockets=None):
        await super().startup(sockets)
        if not self.started:
            return
        # One that a crashed hub left is in the way; that hub is gone, or this one would not hold the lock.
        path = self.hub.home / "hub.sock"
        path.unlink(missing_ok=True)
        self.door = await asyncio.start_unix_server(functools.partial(serve_session, self.hub), path, limit=2 ** 24)
        self.tasks = [asyncio.create_task(self.hub.keep_pictures()), asyncio.create_task(self.hub.keep_calling(self.by_app))]
        if self.by_app:
            self.tasks += [asyncio.create_task(link.keep_connected()) for link in (self.hub.pickle, self.hub.phone)]

    async def shutdown(self, sockets=None):
        self.hub.stop_waiting()
        self.door.close()
        await asyncio.gather(self.hub.link.stop(), super().shutdown(sockets))


def lock_home(home):
    """One hub at a time serves a home: two would both call the agents, and Muse's pairing allows one connection."""
    lock = open(home / "hub.lock", "w")
    for _ in range(PATIENCE):
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return lock
        except BlockingIOError:
            time.sleep(0.5)
    raise ValueError("Agent Chat is already running.")


def free_port(home, port):
    """The chat's port. If another program holds it for good, the chat moves to a free one and keeps that."""
    def is_free(port):
        with socket.socket() as sock:
            sock.settimeout(1)
            return sock.connect_ex(("127.0.0.1", port)) == errno.ECONNREFUSED

    for _ in range(PATIENCE):
        if is_free(port):
            return port
        time.sleep(0.5)
    port = next(p for p in range(8100, 9000) if is_free(p))
    path = home / "config.toml"
    lines = path.read_text().splitlines() if path.exists() else []
    path.write_text("\n".join([*(line for line in lines if not re.match(r"\s*port\s*=", line)), f"port = {port}"]) + "\n")
    return port


def stop_after_stdin():
    # The app holds the other end of stdin; when it quits or crashes the pipe closes and the hub stops. Read without
    # Python's buffer: its lock would turn a hub that ends with an error into a crash that hides the error.
    while os.read(0, 1024):
        pass
    os.kill(os.getpid(), signal.SIGTERM)
