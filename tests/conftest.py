import socket
import threading
import time

import pytest
import uvicorn

from agent_chat.hub import Hub
from agent_chat.store import Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "chat.db")


@pytest.fixture
def start_hub(store, tmp_path):
    servers = []

    def start(max_agent_turns=10):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        cfg = {"port": port, "max_agent_turns": max_agent_turns}
        server = uvicorn.Server(uvicorn.Config(Hub(cfg, store, tmp_path).build_app(), port=port, log_level="warning"))
        threading.Thread(target=server.run, daemon=True).start()
        servers.append(server)
        while not server.started:
            time.sleep(0.01)
        return port

    yield start
    for server in servers:
        server.should_exit = True
