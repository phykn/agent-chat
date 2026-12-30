"""The owner's phone: what it may ask of this Mac, and that nobody between the two can read or change it."""
import asyncio
import base64
import hashlib
import io
import json
import re
import zipfile
import zlib
from pathlib import Path

import pytest
import websockets
from cryptography.exceptions import InvalidTag

from agent_chat.hub import Hub
from agent_chat.remote import phone
from agent_chat.remote.phone import NOT_HERE, PhoneLink, squares
from agent_chat.remote.relay import save
from agent_chat.remote.sealed import DATA, HELLO, READY, Sealed
from agent_chat.server import page as api
from agent_chat.server.run import HubServer

SECRET = bytes(range(32))
TEXT = base64.urlsafe_b64encode(SECRET).decode().rstrip("=")
# The same are in SealedTest.kt of the app.
FROM_PHONE = "031a2a70df9175ff7219fd3281e0e2684b2b346c8340be0ca259a545025a468e"
FROM_MAC = "03885f8a053aa85fa4c3dcd590bbc1a7442ab11ab2fcc6c1f41823fed6c7514575"


def pair(secret=SECRET):
    salts = b"\1" * 16, b"\2" * 16
    return Sealed(secret, *salts, is_mac=False), Sealed(SECRET, *salts)


def test_both_sides_speak_the_same():
    phone_side, mac = pair()
    assert phone_side.seal({"id": 1}, b"hi").hex() == FROM_PHONE and mac.seal({"id": 1}, b"yes").hex() == FROM_MAC
    assert mac.open(bytes.fromhex(FROM_PHONE)) == ({"id": 1}, b"hi")


@pytest.mark.parametrize("how", ["twice", "left out", "changed", "sent back", "another secret"])
def test_nothing_on_the_way_can_be_touched(how):
    phone_side, mac = pair(b"x" * 32 if how == "another secret" else SECRET)
    first, second = phone_side.seal({"id": 1}), phone_side.seal({"id": 2})
    if how == "twice":
        mac.open(first)
        second = first
    elif how == "changed":
        mac.open(first)
        second = second[:-1] + bytes([second[-1] ^ 1])
    elif how == "sent back":
        second = mac.seal({"id": 1})
    with pytest.raises(InvalidTag):
        mac.open(second)


class Phone:
    """What the app does, on a line that goes straight to the Mac."""

    def __init__(self, line, talk):
        self.line, self.talk, self.id = line, talk, 0

    @classmethod
    async def greet(cls, line, secret=SECRET):
        await line.send(bytes([HELLO]) + b"\7" * 16)
        ready = await asyncio.wait_for(line.recv(), 5)
        assert ready[0] == READY and ready[17:] == b"\7" * 16
        return cls(line, Sealed(secret, b"\7" * 16, ready[1:17], is_mac=False))

    async def send(self, body=b"", **head):
        self.id += 1
        await self.line.send(self.talk.seal({"id": self.id} | head, body))
        return self.id

    async def hear(self):
        message = await asyncio.wait_for(self.line.recv(), 5)
        assert message[0] == DATA
        head, body = self.talk.open(message)
        return head, zlib.decompress(body) if head.pop("packed", False) else body

    async def ask(self, method, path, body=None):
        id, status, said = await self.send(json.dumps(body).encode() if body is not None else b"", method=method, path=path), None, b""
        while True:
            head, piece = await self.hear()
            assert head["id"] == id
            status, said = head.get("status", status), said + piece
            if head.get("end"):
                return status, said


def with_phone(store, tmp_path, act, hub=None):
    """Runs act(line, hub) while the hub is connected to a relay, whose side of the line act has."""
    async def go():
        lines = asyncio.Queue()

        async def relay(line):
            # First the Mac says which key lets the phone in.
            line.key = json.loads(await line.recv())["key"]
            lines.put_nowait(line)
            await line.wait_closed()
        async with websockets.serve(relay, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            (tmp_path / "relay.json").write_text(json.dumps({"url": f"http://127.0.0.1:{port}", "key": "k"}))
            (tmp_path / "phone.json").write_text(json.dumps({"phone_key": "p" * 43, "secret": TEXT}))
            hub = Hub({"port": 1}, store, tmp_path)
            HubServer(hub)
            hub.phone.pause = 0.05
            task = asyncio.create_task(hub.phone.keep_connected())
            try:
                await act(await asyncio.wait_for(lines.get(), 5), hub, lines)
            finally:
                hub.stop_waiting()
                task.cancel()
    asyncio.run(go())


def test_the_phone_gets_the_page_and_writes(store, tmp_path):
    async def act(line, hub, _):
        me = await Phone.greet(line)
        assert not hub.phone.state()["came"]
        status, page = await me.ask("GET", "/page.zip")
        files = zipfile.ZipFile(io.BytesIO(page))
        assert status == 200 and files.comment.decode() == api.POLICY
        assert {name: files.read(name) for name in files.namelist()} == {file.name: file.read_bytes() for file in api.PAGE.rglob("*.*") if file.name != ".DS_Store"}
        # What the phone has already does not come again.
        assert await me.ask("GET", f"/page.zip?have={hashlib.sha256(page).hexdigest()}") == (304, b"")
        assert (await me.ask("GET", "/page.zip?have=x"))[1] == page
        status, said = await me.ask("POST", "/api/chat", {"text": "안녕"})
        assert status == 200 and json.loads(said)["sender"] == "owner" and store.read_messages(1)[0]["text"] == "안녕"
        assert hub.phone.state() == {"ready": True, "set_up": True, "connected": True, "here": True, "reads": False, "owed": False, "came": True, "left": False, "problem": None}
        await line.send("gone")
        await asyncio.sleep(0.05)
        assert not hub.phone.state()["here"] and hub.phone.state()["came"]
    with_phone(store, tmp_path, act)


def test_the_phone_sends_an_agent_out_and_brings_it_back(store, tmp_path):
    store.add_agent("web")

    async def act(line, hub, _):
        me = await Phone.greet(line)
        for what, out in (("out", True), ("back", False)):
            assert (await me.ask("POST", f"/api/agents/{what}", {"name": "web"}))[0] == 200
            [web] = json.loads((await me.ask("GET", "/api/agents"))[1])
            assert ("out" in web) == out
    with_phone(store, tmp_path, act)


@pytest.mark.parametrize(("method", "path"), [
    ("GET", "/api/phone"), ("POST", "/api/phone"), ("POST", "/api/pickle"), ("GET", "/api/pickle"), ("POST", "/api/muse"), ("POST", "/api/clear"),
    ("GET", "/api/settings"), ("POST", "/api/agents/forget"), ("GET", "/api/../api/phone"), ("GET", "//api/phone"), ("GET", "/mcp"),
    ("POST", "/mcp"), ("DELETE", "/api/chat"), ("POST", "/api/picture"), ("POST", "/api/settings"), ("GET", "/page/../api.py"), ("GET", "/api/chat\n")])
def test_what_the_phone_may_not(store, tmp_path, method, path):
    async def act(line, hub, _):
        body = {"/api/picture": {"id": 1, "n": 0, "do": "open"}, "/api/settings": {"notify": False}}.get(path, {})
        assert await (await Phone.greet(line)).ask(method, path, body) == (403, json.dumps({"error": NOT_HERE}).encode())
    with_phone(store, tmp_path, act)


def test_both_count_versions_in_the_same_way(store, tmp_path, monkeypatch):
    (tmp_path / "phone.apk").touch()
    monkeypatch.setattr(phone, "APK", tmp_path / "phone.apk")
    monkeypatch.setattr(phone, "version", lambda name: "1.20.3")
    assert "version.fold(0) { all, part -> all * 100 + part.toInt() }" in (Path(__file__).parents[2] / "android/app/build.gradle.kts").read_text()
    assert PhoneLink(tmp_path / "phone.json").brings == {"app": (1 * 100 + 20) * 100 + 3}


def test_the_phone_hears_what_happens(store, tmp_path):
    async def act(line, hub, _):
        me = await Phone.greet(line)
        events = await me.send(method="GET", path="/api/events")
        assert (await me.hear())[0]["status"] == 200
        await asyncio.sleep(0.05)
        # Only an open window follows all that happens, and there the owner reads.
        assert hub.phone.state()["reads"] is True
        hub.post("owner", "hello")
        head, said = await me.hear()
        said = json.loads(said.removeprefix(b"data: "))
        assert head["id"] == events and said["message"]["text"] == "hello" and "agents" in said
        # Of the rest only what is new.
        hub.post("owner", "again")
        assert json.loads((await me.hear())[1].removeprefix(b"data: ")).keys() == {"message"}
        assert len(hub.queues) == 1
        # The phone went, and nothing goes on for it.
        await line.send("gone")
        await asyncio.sleep(0.05)
        assert not hub.queues and hub.phone.state()["reads"] is False
    with_phone(store, tmp_path, act)


def test_long_text_comes_packed_and_in_pieces(store, tmp_path, monkeypatch):
    async def act(line, hub, _):
        me, heard = await Phone.greet(line), []
        monkeypatch.setattr(phone, "PIECE", 1000)
        hear = line.recv
        async def recv():
            heard.append(await hear())
            return heard[-1]
        line.recv = recv
        hub.post("owner", "가나다라마바사 " * 500)
        [msg] = json.loads((await me.ask("GET", "/api/chat"))[1])["messages"]
        assert msg["text"] == "가나다라마바사 " * 500
        assert len(heard) > 10 and sum(map(len, heard)) < 4000 < len(msg["text"].encode()) / 2
    with_phone(store, tmp_path, act)


def test_a_closed_app_hears_only_what_its_owner_is_told_of(store, tmp_path, monkeypatch):
    monkeypatch.setattr(api, "GLANCE", 0.1)
    store.add_agent("web", "claude")
    store.add_agent("lab", "codex")

    async def act(line, hub, _):
        me = await Phone.greet(line)
        async def hear():
            while not (said := (await me.hear())[1]):
                pass
            return json.loads(said.removeprefix(b"data: "))
        async def silence():
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(line.recv(), 0.4)
        old = hub.post("web", "It is done.")["id"]
        # The first look: all that is there is old.
        await me.send(method="GET", path="/api/news")
        assert await hear() == {"last": old, "news": []}
        # Neither what they are at, nor what they say to each other, nor what the owner writes.
        store.set_working("web", True)
        hub.tell_app()
        hub.post("web", "@lab please test it?")
        hub.post("owner", "go on")
        await silence()
        asked = hub.post("lab", "Shall I use port 80" + "!" * 2000 + "?")["id"]
        assert await hear() == {"last": asked, "news": [{"id": asked, "sender": "lab", "kind": "codex", "text": "Shall I use port 80" + "!" * 981, "asks": True, "small": None}]}
        # Muse is Muse, also without a session. What it has drawn comes with it.
        store.add_agent("muse", "muse")
        monkeypatch.setattr(store, "pictures", lambda first, last: {last: [{"small": "a.webp"}]})
        drawn = hub.post("muse", "Here it is.")["id"]
        assert await hear() == {"last": drawn, "news": [{"id": drawn, "sender": "muse", "kind": "muse", "text": "Here it is.", "asks": False, "small": "a.webp"}]}
        monkeypatch.undo()
        monkeypatch.setattr(api, "GLANCE", 0.1)
        asked = drawn
        # Read on the Mac, its notification goes, once.
        for _ in range(2):
            store.set_meta("owner_seen", str(asked))
            hub.broadcast({"seen": asked})
        assert await hear() == {"seen": asked}
        await silence()
        # What the owner sees on the Mac at once does not reach the phone.
        seen = hub.post("web", "One more thing is done.")["id"]
        store.set_meta("owner_seen", str(seen))
        hub.broadcast({"seen": seen})
        await silence()
        # What came while the phone was away comes with the next line.
        last = [hub.post("web", f"Part {i} is done.")["id"] for i in range(3)][-1]
        me = await Phone.greet(line)
        await me.send(method="GET", path=f"/api/news?after={seen}")
        said = await hear()
        assert said["last"] == last and [m["text"] for m in said["news"]] == ["Part 0 is done.", "Part 1 is done.", "Part 2 is done."]
        hub.clear()
        assert await hear() == {"cleared": True}
        # A phone that knows of more than there is comes from another chat.
        me = await Phone.greet(line)
        await me.send(method="GET", path="/api/news?after=999")
        assert await hear() == {"last": store.newest(), "news": [], "read": 999}
        # What was read on the Mac while the phone had no line, and what is read there after it has come.
        first, second = (hub.post("web", f"Step {i} is done.")["id"] for i in range(2))
        store.set_meta("owner_seen", str(first))
        me = await Phone.greet(line)
        await me.send(method="GET", path=f"/api/news?after={second}")
        assert await hear() == {"last": second, "news": [], "read": first}
        store.set_meta("owner_seen", str(second))
        hub.broadcast({"seen": second})
        assert await hear() == {"seen": second}
    with_phone(store, tmp_path, act)


def test_another_secret_gets_no_answer(store, tmp_path):
    async def act(line, hub, _):
        stranger = await Phone.greet(line, b"x" * 32)
        await stranger.send(method="GET", path="/api/chat")
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(line.recv(), 0.3)
        assert not hub.phone.state()["here"] and not hub.phone.came()
        # The owner's phone still gets in on the same line.
        assert (await (await Phone.greet(line)).ask("GET", "/api/chat"))[0] == 200
    with_phone(store, tmp_path, act)


def test_a_phone_that_its_owner_disconnects_says_so(store, tmp_path):
    async def act(line, hub, _):
        me, code = await Phone.greet(line), hub.phone.code()
        await me.ask("GET", "/api/chat")
        await me.send(bye=True)
        await asyncio.sleep(0.05)
        # The Mac waits for it again, and what the phone needs is the code.
        state = hub.phone.state()
        assert not state["here"] and not state["came"] and state["left"] and hub.phone.code() == code
        await line.send("gone")
        me = await Phone.greet(line)
        assert (await me.ask("GET", "/api/chat"))[0] == 200
        assert hub.phone.state()["here"] and hub.phone.state()["came"]
        # Another code is for another phone, which has to get the app first.
        hub.phone.pause = 60
        await hub.phone.renew()
        assert not hub.phone.state()["left"]
    with_phone(store, tmp_path, act)


def test_a_new_code_cuts_the_old_phone_off(store, tmp_path):
    async def act(line, hub, lines):
        me, before = await Phone.greet(line), hub.phone.code()
        await me.ask("GET", "/api/chat")
        hub.phone.pause = 60
        await hub.phone.renew()
        assert not hub.phone.state()["here"] and not hub.phone.came() and hub.phone.code() != before
        # The relay hears of it at once: it lets nobody in with the old one.
        assert json.loads(await asyncio.wait_for(line.recv(), 5))["key"] != line.key
        again = await asyncio.wait_for(lines.get(), 5)
        assert again.key != line.key
        old = await Phone.greet(again)
        await old.send(method="GET", path="/api/chat")
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(again.recv(), 0.3)
    with_phone(store, tmp_path, act)


def test_a_sign_of_life(store, tmp_path):
    async def act(line, hub, _):
        me = await Phone.greet(line)
        await me.send(ping=True)
        assert await me.hear() == ({"id": 1, "end": True}, b"")
    with_phone(store, tmp_path, act)


def test_the_phone_gets_new_versions_of_its_app_from_the_mac(store, tmp_path, monkeypatch):
    async def act(line, hub, _):
        me = await Phone.greet(line)
        # On every new line the phone hears which one is here.
        await me.send(ping=True)
        assert await me.hear() == ({"id": 1, "app": 1203, "end": True}, b"")
        assert await me.ask("GET", "/app.apk") == (200, APK)
    APK = bytes(range(256)) * 1000
    (tmp_path / "phone.apk").write_bytes(APK)
    monkeypatch.setattr("agent_chat.remote.phone.APK", tmp_path / "phone.apk")
    monkeypatch.setattr("agent_chat.remote.phone.version", lambda name: "0.12.3")
    with_phone(store, tmp_path, act)
    # As Android counts it: the app's own number comes from the same version.
    assert "all * 100 + part.toInt()" in (Path(__file__).parents[2] / "android/app/build.gradle.kts").read_text()


def test_the_code_holds_all_that_the_phone_needs(tmp_path):
    link = PhoneLink(tmp_path / "phone.json")
    save(link.relay_path, {"url": "https://agent-chat.me.workers.dev", "key": "m"})
    save(link.path, {"phone_key": "p" * 43, "secret": TEXT})
    assert link.code() == f"agentchat:1:agent-chat.me.workers.dev:{'p' * 43}:{TEXT}"
    assert (tmp_path / "phone.json").stat().st_mode & 0o777 == 0o600
    # The form that the app takes.
    [form] = re.findall(r'Regex\("""(.+?)"""\)', (Path(__file__).parents[2] / "android/app/src/main/kotlin/kept/Kept.kt").read_text())
    assert re.fullmatch(form, link.code())
    rows = squares(link.code())
    assert len(rows) == len(rows[0]) and set("".join(rows)) == {"0", "1"}
