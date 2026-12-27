import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

from agent_chat import cli
from agent_chat.agents import session
from agent_chat.agents.session import Session
from agent_chat.core.hub import Hub
from agent_chat.core.server import HubServer
from agent_chat.core.store import Store

pytest_plugins = ["page"]
COMMAND = [sys.executable, "-c", "import sys; from agent_chat.cli import main; sys.exit(main())"]


def until(done, seconds=5):
    end = time.monotonic() + seconds
    while not (result := done()):
        assert time.monotonic() < end, "it did not happen"
        time.sleep(0.02)
    return result


@pytest.fixture
def tmp_path():
    # The path of a socket has room for 104 bytes, and pytest's own folders take most of them.
    with tempfile.TemporaryDirectory(prefix="chat-", dir="/tmp", ignore_cleanup_errors=True) as folder:
        yield Path(folder).resolve()


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "chat.db")


@pytest.fixture
def start_hub(store, tmp_path):
    servers = []

    def start():
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        # With a connection of its own, as in real life: one cannot be used from two threads at once.
        server = HubServer(Hub({"port": port}, Store(tmp_path / "chat.db"), tmp_path), log_level="warning")
        threading.Thread(target=server.run, daemon=True).start()
        servers.append(server)
        while not server.door:
            time.sleep(0.01)
        return port

    yield start
    for server in servers:
        server.should_exit = True


@pytest.fixture
def muse_hub(store, tmp_path, monkeypatch):
    monkeypatch.setattr("agent_chat.core.hub.calls.SETTLING", 0)
    store.add_agent("alpha")
    store.add_agent("muse")
    return Hub({"port": 1}, store, tmp_path)


@pytest.fixture(autouse=True)
def outside(monkeypatch):
    """The tests themselves may run in a session. And no test opens a real one."""
    monkeypatch.setattr("agent_chat.agents.claude.command", lambda agent: None)
    monkeypatch.delenv("AGENT_CHAT_CALLED", raising=False)
    for name in session.IDS.values():
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def join(start_hub, tmp_path, monkeypatch):
    """Joins the chat as the session with this id, in a Claude Code or Codex of its own."""
    start_hub()
    def join(sid, name=None, pid=None, kind="claude"):
        monkeypatch.setattr(session, "host", lambda: (kind, pid, f"/bin/{kind}"))
        me = Session(tmp_path, kind, sid)
        me.join(name)
        return me
    return join


@pytest.fixture
def claude():
    """Stands in for the Claude Code process that a session runs in."""
    with subprocess.Popen(["sleep", "60"]) as process:
        yield process
        process.kill()


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    """Runs a command line for the session s1. Returns its exit code and what it prints."""
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")
    monkeypatch.setattr(session, "host", lambda: (None, None, None))

    def run(*words, home=tmp_path):
        monkeypatch.setattr("sys.argv", ["agent-chat", "--home", str(home), *words])
        capsys.readouterr()
        try:
            code = cli.main() or 0
        except SystemExit as e:
            code = e.code
        return code, "".join(capsys.readouterr())
    return run


@pytest.fixture
def start(tmp_path):
    """Starts a command of the session s1 in a process of its own."""
    started = []

    def start(*words, before=(), env={}, **options):
        started.append(subprocess.Popen([*before, *COMMAND, "--home", tmp_path, *words],
                                        env=os.environ | {"CLAUDE_CODE_SESSION_ID": "s1"} | env, **options))
        return started[-1]
    yield start
    for process in started:
        process.kill()
        process.wait()
