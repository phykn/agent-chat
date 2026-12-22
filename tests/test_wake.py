import asyncio
import json
import stat
import sys
import threading
import time
from types import SimpleNamespace

import httpx2
import pytest
from musegadget.ble_setup import ProvisionFailed

from agent_chat import wake
from agent_chat.store import alive
from agent_chat.wake import NoCommands, Waker, verify_and_save

TOKEN = "mgst_" + "A" * 43
# Stands in for the Bluetooth helper: a phone connects, asks who this is, and leaves with the answer.
PHONE = """#!{python}
import base64, json, sys
from musegadget.ble_framing import ChunkAssembler, encode_chunks
def emit(**event): print(json.dumps(event), flush=True)
emit(event="waiting")
emit(event="subscribed", mtu=163)
for packet in encode_chunks(b'{{"action":"get_device_info"}}', 163):
    emit(event="write", data=base64.b64encode(packet).decode())
answer = ChunkAssembler()
for line in sys.stdin:
    record = json.loads(line)
    if record["command"] == "stop": break
    message = answer.feed(base64.b64decode(record["data"]))
    if message:
        open({out!r}, "wb").write(message)
        break
"""


def until(check):
    deadline = time.monotonic() + 10
    while not check():
        assert time.monotonic() < deadline
        time.sleep(0.02)


def test_pairing_talks_to_the_phone_and_says_how_it_ended(tmp_path):
    helper = tmp_path / "helper"
    helper.write_text(PHONE.format(python=sys.executable, out=str(tmp_path / "answer")))
    helper.chmod(0o755)
    waker = Waker(tmp_path / "wake", str(helper))
    with pytest.raises(ValueError, match="Save the wake key"):
        waker.start_pairing()
    waker.save_key(TOKEN)
    waker.start_pairing()
    until(lambda: waker.step == "failed")
    info = json.loads((tmp_path / "answer").read_bytes())
    assert waker.state()["name"] == "MuseGadget" + info["node_id"].removeprefix("homelink-").upper()
    waker.stop_pairing()
    assert waker.state()["step"] is None
    until(lambda: not [t for t in threading.enumerate() if t.name == "ble-setup"])


def test_pressing_start_twice_leaves_one_helper(tmp_path):
    helper = tmp_path / "helper"
    helper.write_text(f"#!/bin/sh\necho $$ >> {tmp_path}/pids\necho '{{\"event\":\"waiting\"}}'\nread stop\n")
    helper.chmod(0o755)
    waker = Waker(tmp_path / "wake", str(helper))
    waker.save_key(TOKEN)
    presses = [threading.Thread(target=waker.start_pairing) for _ in range(3)]
    for press in presses:
        press.start()
    for press in presses:
        press.join()
    until(lambda: waker.bluetooth.process.poll() is None and (tmp_path / "pids").exists())
    last = waker.bluetooth.process
    waker.stop_pairing()
    until(lambda: last.poll() is not None)
    for pid in (tmp_path / "pids").read_text().split():
        assert not alive(int(pid))


def test_the_key_stays_private(tmp_path, start_hub, store):
    port = start_hub()
    with httpx2.Client(base_url=f"http://127.0.0.1:{port}") as web:
        assert web.post("/api/wake", json={"key": "ac_wrong"}).status_code == 400
        res = web.post("/api/wake", json={"key": f" {TOKEN}\n"})
        assert res.json()["key"] is True and TOKEN not in res.text
        path = tmp_path / "muse-wake" / "sdk_token"
        assert path.read_text() == TOKEN and stat.S_IMODE(path.stat().st_mode) == 0o600
        assert web.post("/api/wake", json={"pair": True}).status_code == 400  # only the app has the helper
        assert web.get("/api/wake", headers={"X-Forwarded-For": "1.2.3.4"}).status_code == 403
        assert web.post("/api/wake", json={"forget": True}).json()["key"] is False and not path.exists()


def test_only_metas_servers_are_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(wake.muse_api, "fetch_vms_with_status", lambda token: ([{}] if token == "good" else [], 200))

    def pair(token="good", api="", host=""):
        verify_and_save(SimpleNamespace(access_token=token, refresh_token="r", api_url_v2=api, noise_host=host),
                        lambda save: save(), tmp_path)

    for bad in ({"token": "bad"}, {"api": "https://evil.example"}, {"host": "evil.example"},
                {"host": "evil.example/x.metaaivm.com"}):
        with pytest.raises(ProvisionFailed):
            pair(**bad)
    assert not Waker(tmp_path, None).is_paired()
    pair(host="a.metaaivm.com")
    assert Waker(tmp_path, None).is_paired()


def test_waking_sends_one_fixed_sentence_and_muse_can_run_nothing(tmp_path):
    waker, sent = Waker(tmp_path, None), []

    async def send_chat(text):
        sent.append(text)
        return {"ok": True}

    assert not asyncio.run(waker.wake())
    waker.service = SimpleNamespace(_current=SimpleNamespace(registered_at=1.0, send_chat=send_chat))
    assert asyncio.run(waker.wake()) and sent == [wake.SENTENCE]

    async def lost(text):
        raise ConnectionError("session ended")
    waker.service._current.send_chat = lost
    assert asyncio.run(waker.wake())
    assert NoCommands().run("agent_chat.status", {}) == {"ok": False, "error": "This device runs no commands."}


def test_stopping_and_forgetting_wait_for_what_is_being_saved(tmp_path, monkeypatch):
    class FakeService:
        def __init__(self, *args, **kwargs):
            self.stopped, self._current = asyncio.Event(), None

        def stop(self):
            self.stopped.set()

        async def run(self):
            await self.stopped.wait()
            await asyncio.sleep(0.1)
            wake.config.save_json("pairing.json", {"access_token": "renewed"}, tmp_path)

    monkeypatch.setattr(wake.service, "Service", FakeService)
    waker = Waker(tmp_path, None)
    waker.save_key(TOKEN)

    async def run():
        wake.config.save_json("pairing.json", {"access_token": "old"}, tmp_path)
        waker.keep_connected(True)
        await asyncio.sleep(0)
        await waker.stop()
        assert "renewed" in (tmp_path / "pairing.json").read_text()
        waker.started_at = float("-inf")
        waker.keep_connected(True)
        await asyncio.sleep(0)
        await waker.forget()
        assert not waker.is_paired() and not waker.key()
    asyncio.run(run())


def test_the_owner_can_start_over(tmp_path):
    waker = Waker(tmp_path / "wake", str(tmp_path / "missing"))
    waker.save_key(TOKEN)
    waker.start_pairing()
    assert waker.state()["step"] == "failed"
    # Paired once, then removed in the Muse app.
    waker.step = "saved"
    assert waker.state()["step"] is None
