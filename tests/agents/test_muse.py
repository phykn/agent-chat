import asyncio
import json
import stat
import sys
import threading
import time

import httpx2
import pytest
from musegadget import muse_turn
from musegadget.link_client import HttpStreamError, Outcome

from agent_chat.agents.guests import gadget, muse
from agent_chat.agents.guests.gadget import Commands
from agent_chat.agents.guests.muse import MuseLink
from agent_chat.agents.sessions.process import alive
from agent_chat.store import Refused

TOKEN = "mgst_" + "A" * 43
# Stands in for the Bluetooth helper and the Muse app behind it: it asks who this is, agrees on a key, hands over the
# owner's credentials, and writes down what it was told.
PHONE = """#!{python}
import base64, hashlib, json, os, sys
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from musegadget import pairing as p
from musegadget.ble_framing import ChunkAssembler, encode_chunks

def emit(**event): print(json.dumps(event), flush=True)
def say(record):
    for packet in encode_chunks(json.dumps(record).encode(), 163):
        emit(event="write", data=base64.b64encode(packet).decode())
answer = ChunkAssembler()
def hear():
    while line := sys.stdin.readline():
        record = json.loads(line)
        if record["command"] == "stop": break
        message = answer.feed(base64.b64decode(record["data"]))
        if message: return json.loads(message)
    sys.exit()
heard, setup = [], json.loads({setup!r})
def note(record):
    heard.append(record)
    with open({out!r} + ".tmp", "w") as f: json.dump(heard, f)
    os.replace({out!r} + ".tmp", {out!r})

emit(event="waiting")
emit(event="subscribed", mtu=163)
say({{"action": "get_device_info"}})
note(hear())
if not setup: sys.exit()
key, nonce = ec.generate_private_key(ec.SECP256R1()), os.urandom(16)
mine = dict(mobile_pub=p.b64url_encode(key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)),
            mobile_nonce=p.b64url_encode(nonce))
say({{"action": "pairing_client_hello", "version": 5, "pairing_auth": "none", "pairing_policy": "confirm_app", **mine}})
mac = hear()
names = ("device_id", "node_id", "mac", "firmware_version", "device_pub", "device_nonce")
digest = hashlib.sha256(p.build_transcript(community=True, auth_epoch=0, policy="confirm_app", **mine,
                                           **{{name: mac[name] for name in names}}).encode()).digest()
theirs = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), p.b64url_decode(mac["device_pub"]))
out_key, in_key, session = p.derive_session_keys(key.exchange(ec.ECDH(), theirs), nonce, p.b64url_decode(mac["device_nonce"]), digest)
session = p.b64url_encode(session)
for n, record in enumerate([{{"action": "pairing_client_finished"}}, {{"action": "provision_v2", **setup}}]):
    sealed = AESGCM(out_key).encrypt(p.record_nonce(0, n), json.dumps(record).encode(), p.record_aad(session, 0, n))
    say({{"action": "pairing_encrypted", "session_id": session, "counter": str(n),
          "ciphertext": p.b64url_encode(sealed[:-16]), "tag": p.b64url_encode(sealed[-16:])}})
while record := hear():
    n = int(record["counter"])
    sealed = p.b64url_decode(record["ciphertext"], 9999) + p.b64url_decode(record["tag"])
    note(json.loads(AESGCM(in_key).decrypt(p.record_nonce(1, n), sealed, p.record_aad(session, 1, n))))
"""


def phone(tmp_path, **setup):
    """A Mac and a phone beside it, which hands over these credentials, or only asks who the Mac is."""
    helper, out = tmp_path / "helper", tmp_path / "heard.json"
    helper.write_text(PHONE.format(python=sys.executable, out=str(out), setup=json.dumps(setup)))
    helper.chmod(0o755)
    link = MuseLink(tmp_path / "wake", str(helper), None)
    link.save_key(TOKEN)
    link.start_pairing()

    def heard():
        return json.loads(out.read_text()) if out.exists() else []
    return link, heard


def until(check):
    deadline = time.monotonic() + 10
    while not check():
        assert time.monotonic() < deadline
        time.sleep(0.02)


def test_a_phone_that_leaves_ends_the_pairing(tmp_path):
    with pytest.raises(ValueError, match="Save the Muse connection key"):
        MuseLink(tmp_path / "wake", "helper", None).start_pairing()
    link, heard = phone(tmp_path)
    until(lambda: link.step == "failed")
    assert link.state()["name"] == "MuseGadget" + heard()[0]["node_id"].removeprefix("gadget-").upper()
    link.stop_pairing()
    assert link.state()["step"] is None
    until(lambda: not [t for t in threading.enumerate() if t.name == "ble-setup"])


CREDENTIALS = {"ssid": "", "password": "", "access_token": "good", "refresh_token": "r", "token_type": "device",
               "api_url": "https://hatch-api.meta.ai", "api_url_v2": "https://api.muse.ai", "noise_host": "hatch.metaaivm.com"}


@pytest.fixture
def meta(monkeypatch):
    """Meta's servers know one token."""
    monkeypatch.setattr(gadget.pair.muse_api, "fetch_vms_with_status",
                        lambda token, *root: ([{}], 200) if token == "good" else ([], 401))
    monkeypatch.setattr(gadget.CurrentNetwork, "is_online", staticmethod(lambda: True))


def test_the_muse_app_pairs_this_mac(tmp_path, meta):
    link, heard = phone(tmp_path, **CREDENTIALS)
    until(lambda: len(heard()) == 5)
    assert [h.get("status") for h in heard()[1:]] == ["pairing_confirmed", "wifi_connecting", "wifi_connected", "auth_ok"]
    # Muse ties the pairing to the owner's key, which goes over sealed.
    assert heard()[1]["sdk_token"] == TOKEN
    until(lambda: link.step == "saved")
    link.stop_pairing()
    path = tmp_path / "wake" / "pairing.json"
    pairing = json.loads(path.read_text())
    assert link.is_paired() and pairing["node_id"] == heard()[0]["node_id"] and stat.S_IMODE(path.stat().st_mode) == 0o600
    # The SDK takes it as its own.
    assert muse.config.pairing_problem(pairing) is None
    with pytest.raises(ValueError, match="already paired"):
        link.start_pairing()


@pytest.mark.parametrize("wrong, told", [
    ({"access_token": "bad"}, "auth_failed"), ({"api_url_v2": "https://evil.example"}, "error_invalid_host"),
    ({"noise_host": "evil.example"}, "error_invalid_host"), ({"noise_host": "evil.example/x.metaaivm.com"}, "error_invalid_host")])
def test_only_metas_servers_and_a_good_token_are_kept(tmp_path, meta, wrong, told):
    link, heard = phone(tmp_path, **{**CREDENTIALS, **wrong})
    until(lambda: heard() and heard()[-1].get("status") == told)
    link.stop_pairing()
    assert not link.is_paired()


def test_a_pairing_from_an_older_version_goes_on(tmp_path):
    folder = tmp_path / "wake"
    MuseLink(folder, None, None).save_key(TOKEN)
    ident = muse.identity.load_or_create(folder)
    old = {"access_token": "a", "refresh_token": "r", "token_type": "device", "noise_host": ""}
    muse.config.save_json("pairing.json", old, folder)
    assert muse.config.pairing_problem(old)
    assert MuseLink(folder, None, None).is_paired()
    pairing = json.loads((folder / "pairing.json").read_text())
    assert pairing == {**old, "node_id": f"homelink-{ident.suffix}"} and muse.config.pairing_problem(pairing) is None


def test_pressing_start_twice_leaves_one_helper(tmp_path):
    helper = tmp_path / "helper"
    helper.write_text(f"#!/bin/sh\necho $$ >> {tmp_path}/pids\necho '{{\"event\":\"waiting\"}}'\nread stop\n")
    helper.chmod(0o755)
    link = MuseLink(tmp_path / "wake", str(helper), None)
    link.save_key(TOKEN)
    presses = [threading.Thread(target=link.start_pairing) for _ in range(3)]
    for press in presses:
        press.start()
    for press in presses:
        press.join()
    until(lambda: link.bluetooth.process.poll() is None and (tmp_path / "pids").exists())
    last = link.bluetooth.process
    link.stop_pairing()
    until(lambda: last.poll() is not None)
    for pid in (tmp_path / "pids").read_text().split():
        assert not alive(int(pid))


def test_the_key_stays_private(tmp_path, start_hub, store):
    port = start_hub()
    with httpx2.Client(base_url=f"http://127.0.0.1:{port}") as web:
        assert web.post("/api/muse", json={"key": "ac_wrong"}).status_code == 400
        res = web.post("/api/muse", json={"key": f" {TOKEN}\n"})
        assert res.json()["key"] is True and TOKEN not in res.text
        path = tmp_path / "muse-wake" / "sdk_token"
        assert path.read_text() == TOKEN and stat.S_IMODE(path.stat().st_mode) == 0o600
        assert web.post("/api/muse", json={"pair": True}).status_code == 400  # only the app has the helper
        assert web.get("/api/muse", headers={"X-Forwarded-For": "1.2.3.4"}).status_code == 403
        assert web.post("/api/muse", json={"disconnect": True}).json()["key"] is False and not path.exists()


class FakeMuse:
    """A connection to Muse, with its side chats: each is a stream of events."""
    registered_at = 1.0

    def __init__(self):
        self.sent, self.chats, self.stream = [], set(), None

    async def subscribe_chat(self, chat, opened=None):
        if chat not in self.chats:
            raise HttpStreamError(404, "/chat/subscribe")
        self.stream = asyncio.Queue()
        opened.set()
        while event := await self.stream.get():
            yield {"type": "event", "event": event[0], "payload": {"session_id": chat, **event[1]}}

    async def send_chat(self, text, chat):
        self.sent.append((text, chat))
        self.chats.add(chat)
        return {"ok": True, "status": 200, "response": {"session_id": chat, "message_id": f"u{len(self.sent)}", "is_thread": True}}

    async def take_turn(self, said=None):
        """What Muse's stream shows of the turn for the last message."""
        while not self.stream:
            await asyncio.sleep(0)
        n = len(self.sent)
        for event in [("task.status", {"task_id": "t", "status": "running"}), ("message.user", {"message_id": f"u{n}"}),
                      ("agent.status", {"activity_code": "working"}),
                      *([("delta.message_done", {"message_id": f"a{n}", "display_text": said})] if said else []),
                      ("agent.status", {"activity_code": "online"}), ("task.status", {"task_id": "t", "status": "completed"})]:
            self.stream.put_nowait(event)


@pytest.fixture
def link(tmp_path, monkeypatch):
    # A turn without words is over after three seconds of quiet.
    monkeypatch.setattr(muse_turn, "REPLY_QUIET_S", 0.05)
    link = MuseLink(tmp_path, None, None)
    link.service = type("Service", (), {"session": FakeMuse(), "stop": lambda self: None})()
    link.muse = link.service.session
    return link


async def turn_end(link):
    while link.at_work():
        await asyncio.sleep(0.01)
    await asyncio.sleep(0)


def test_muse_is_called_in_a_side_chat_and_followed_until_it_is_done(link):
    ends = []

    async def run():
        assert await link.wake(ends.append) and link.at_work()
        await link.muse.take_turn("Which number?")
        await turn_end(link)
        assert await link.wake(ends.append)
        await link.muse.take_turn()
        await turn_end(link)
        # The connection breaks: how the turn ended is not known.
        assert await link.wake(ends.append)
        link.muse.stream.put_nowait(None)
        await turn_end(link)
    asyncio.run(run())
    [(sentence, chat)] = set(link.muse.sent)
    assert sentence == muse.SENTENCE and len(chat) == 36 and len(link.muse.sent) == 3
    assert ends == ["Which number?", ""]


def test_a_call_that_does_not_get_through(link):
    async def refuse(text, chat):
        link.muse.sent.append((text, chat))
        return {"ok": False, "status": statuses.pop(0)}

    async def lost(text, chat):
        raise ConnectionError("session ended")

    async def run():
        send, link.muse.send_chat = link.muse.send_chat, refuse
        assert not await link.wake(ends.append) and not await link.wake(ends.append)
        link.muse.send_chat = send
        assert await link.wake(ends.append)
        # Its answer got lost, so it may have arrived: one more would cost a turn.
        link.muse.send_chat = lost
        assert await link.wake(ends.append)
        await turn_end(link)
        link.service.session = None
        assert not await link.wake(ends.append)

    statuses, ends = [503, 404], []
    asyncio.run(run())
    # Only a side chat that Muse does not take any more is left for a new one.
    chats = [chat for _, chat in link.muse.sent]
    assert chats[0] == chats[1] != chats[2] and ends == []


@pytest.mark.parametrize("trouble", ["refused", "hangs"])
def test_a_turn_that_cannot_be_followed_is_still_called_once(link, monkeypatch, trouble):
    monkeypatch.setattr(muse, "OPENING_SECONDS", 0.05)

    async def subscribe_chat(chat, opened=None):
        if trouble == "refused":
            raise HttpStreamError(503, "/chat/subscribe")
        await asyncio.sleep(60)
        yield

    async def run():
        link.muse.subscribe_chat = subscribe_chat
        assert await link.wake(None)
        await turn_end(link)
    asyncio.run(run())
    assert len(link.muse.sent) == 1


def test_closing_the_app_ends_the_turn_and_calls_nobody(link):
    ends = []

    async def hang(chat, opened=None):
        await asyncio.sleep(60)
        yield

    async def run():
        assert await link.wake(ends.append)
        await link.stop()
        await turn_end(link)
        assert not link.at_work() and len(link.muse.sent) == 1
        # Also while it still waits for the side chat to open.
        link.muse.subscribe_chat = hang
        waking = asyncio.create_task(link.wake(ends.append))
        await asyncio.sleep(0.05)
        await link.stop()
        assert await waking is False
    asyncio.run(run())
    assert ends == [] and len(link.muse.sent) == 1


def test_a_command_runs_in_the_hubs_loop_and_an_error_tells_nothing_of_the_mac():
    async def answer(command, params):
        if command == "bad":
            raise Refused("text is missing.")
        if command == "broken":
            raise OSError("/Users/someone/secret")
        return {"thread": threading.current_thread() is threading.main_thread(), **params}

    async def run():
        commands = Commands(answer, asyncio.get_running_loop())
        return [await asyncio.to_thread(commands.run, name, {"a": 1}) for name in ("chat.read", "bad", "broken")]

    good, bad, broken = asyncio.run(run())
    assert good == {"ok": True, "payload": {"thread": True, "a": 1}}
    assert bad == {"ok": False, "error": "text is missing."}
    assert not broken["ok"] and "secret" not in broken["error"]


def test_a_muse_that_sleeps_is_told_from_a_lost_connection(tmp_path, monkeypatch):
    link = MuseLink(tmp_path, None, None)
    link.service = gadget.Connection(muse.identity.load_or_create(tmp_path), None)
    outcomes, seen = [Outcome.CLOSED, Outcome.UNREACHABLE], []

    class Session:
        registered_at = None

        async def run(self, stop):
            seen.append((link.is_connected(), link.is_asleep()))
            self.registered_at = 7.0
            seen.append((link.is_connected(), link.connected_since()))
            return outcomes.pop(0)

    async def connect():
        return await link.service.serve(Session(), {}, None)
    assert asyncio.run(connect()) is Outcome.CLOSED
    assert not link.is_connected() and not link.is_asleep()
    # Muse's servers say that its computer does not answer.
    assert asyncio.run(connect()) is Outcome.UNREACHABLE
    assert seen == [(False, False), (True, 7.0)] * 2 and not link.is_connected() and link.is_asleep()
    # The SDK looks again within a minute, so later than that it is something else.
    monkeypatch.setattr(muse.time, "monotonic", lambda now=time.monotonic(): now + 200)
    assert not link.is_asleep()


def test_stopping_and_forgetting_wait_for_what_is_being_saved(tmp_path, monkeypatch):
    class FakeService:
        def __init__(self, *args, **kwargs):
            self.stopped, self.session = asyncio.Event(), None

        def stop(self):
            self.stopped.set()

        async def run(self):
            await self.stopped.wait()
            await asyncio.sleep(0.1)
            muse.config.save_json("pairing.json", {"access_token": "renewed"}, tmp_path)

    monkeypatch.setattr(gadget, "Connection", FakeService)
    link = MuseLink(tmp_path, None, None)
    link.save_key(TOKEN)

    async def run():
        muse.config.save_json("pairing.json", {"access_token": "old"}, tmp_path)
        link.keep_connected()
        await asyncio.sleep(0)
        await link.stop()
        assert "renewed" in (tmp_path / "pairing.json").read_text()
        link.started_at = float("-inf")
        link.keep_connected()
        await asyncio.sleep(0)
        await link.forget()
        assert not link.is_paired() and not link.key()
    asyncio.run(run())


def test_the_owner_can_start_over(tmp_path):
    link = MuseLink(tmp_path / "wake", str(tmp_path / "missing"), None)
    link.save_key(TOKEN)
    link.start_pairing()
    assert link.state()["step"] == "failed"
    # Paired once, then removed in the Muse app.
    link.step = "saved"
    assert link.state()["step"] is None
