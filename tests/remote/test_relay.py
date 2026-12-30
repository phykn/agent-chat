"""The relay in Cloudflare, over which Pickle and the owner's phone reach this Mac: how it is made, what it passes on, and the
Mac's side of the line."""
import asyncio
import hashlib
import json
import shutil
import subprocess
import time
from pathlib import Path

import httpx2
import pytest
import websockets
from starlette.testclient import TestClient

from agent_chat.agents.guests.pickle import NO_RELAY, PickleLink
from agent_chat.hub import Hub
from agent_chat.remote import relay as relay_module
from agent_chat.remote.cloudflare import BAD_TOKEN, LINES, NO_CLOUDFLARE, NO_EMAIL, NO_SUBDOMAIN, NOT_MADE, ONE_ACCOUNT, TAG, UPLOAD, WORKER, Taken, make_relay
from agent_chat.remote.relay import RELAY_GONE
from agent_chat.server.page import TAKEN
from agent_chat.server.run import HubServer

TOKEN = "t" * 40
NOT_THERE = 10090


class FakeCloudflare(httpx2.AsyncBaseTransport):
    """Answers as Cloudflare's API does, and keeps what it was asked. tag: that of the Worker "agent-chat" which is there
    already."""

    def __init__(self, accounts=1, subdomain="me", refuse=None, tag=None):
        self.accounts, self.subdomain, self.refuse, self.tag, self.asked = accounts, subdomain, refuse, tag, []

    async def handle_async_request(self, request):
        body = await request.aread()
        call = f"{request.method} {request.url.path.removeprefix('/client/v4')}"
        self.asked.append((call, body))
        assert request.headers["authorization"] == "Bearer " + TOKEN

        def fail(status, code, message=""):
            return httpx2.Response(status, json={"success": False, "errors": [{"code": code, "message": message}], "result": None})
        if self.refuse and self.refuse[0] in call:
            return fail(*self.refuse[1:])
        result = {}
        if call == "GET /accounts":
            result = [{"id": f"a{n}"} for n in range(self.accounts)]
        elif call.endswith("/workers/subdomain"):
            if request.method == "PUT":
                self.subdomain = json.loads(body)["subdomain"]
            if not self.subdomain:
                return fail(404, NO_SUBDOMAIN)
            result = {"subdomain": self.subdomain}
        elif "/services/" in call:
            if self.tag is None:
                return fail(404, NOT_THERE)
            # A Worker without a Durable Object has no such tag.
            result = {"default_environment": {"script": {"migration_tag": self.tag} if self.tag else {}}}
        return httpx2.Response(200, json={"success": True, "errors": [], "result": result})

    def uploads(self):
        """The Workers that were uploaded: the name, and what came with each."""
        found = []
        for call, body in self.asked:
            if call.startswith("PUT") and "/scripts/" in call:
                found.append((call.rpartition("/")[2], json.loads(body.partition(b"application/json\r\n\r\n")[2].partition(b"\r\n--")[0]), body))
        return found


@pytest.mark.parametrize("subdomain", ["me", None])
def test_the_app_makes_the_relay_with_one_token(subdomain):
    cloudflare = FakeCloudflare(subdomain=subdomain)
    relay = asyncio.run(make_relay(TOKEN, transport=cloudflare))
    assert relay["url"] == f"https://agent-chat.{cloudflare.subdomain}.workers.dev" and relay.keys() == {"url", "key"}
    [(name, metadata, body)] = cloudflare.uploads()
    assert name == "agent-chat" and WORKER.read_bytes() in body and metadata["migrations"]["new_tag"] == TAG
    assert {b["name"]: b.get("class_name") or b["text"] for b in metadata["bindings"]} == {"PICKLE": "Pickle", "PHONE": "Phone", "MAC_KEY": relay["key"]}
    assert json.loads(dict(cloudflare.asked)["POST /accounts/a0/workers/scripts/agent-chat/subdomain"])["enabled"]


def test_the_relay_of_another_mac_is_taken_over_only_on_request():
    cloudflare = FakeCloudflare(tag=TAG)
    with pytest.raises(Taken):
        asyncio.run(make_relay(TOKEN, transport=cloudflare))
    assert not cloudflare.uploads()
    relay = asyncio.run(make_relay(TOKEN, True, transport=cloudflare))
    [(name, metadata, _)] = cloudflare.uploads()
    # Cloudflare refuses a migration that has been done.
    assert name == "agent-chat" and "migrations" not in metadata and relay["key"] in str(metadata["bindings"])


@pytest.mark.parametrize("tag", ["", "v3"])
def test_another_project_of_that_name_stays_as_it_is(tag):
    cloudflare = FakeCloudflare(tag=tag)
    relay = asyncio.run(make_relay(TOKEN, True, transport=cloudflare))
    [(name, metadata, _)] = cloudflare.uploads()
    assert name.startswith("agent-chat-") and relay["url"] == f"https://{name}.me.workers.dev" and "migrations" in metadata


@pytest.mark.parametrize("cloudflare, error", [
    (FakeCloudflare(refuse=("GET /accounts", 403, 9109)), BAD_TOKEN), (FakeCloudflare(refuse=("GET /accounts", 400, 6003)), BAD_TOKEN),
    (FakeCloudflare(accounts=0), BAD_TOKEN), (FakeCloudflare(accounts=2), ONE_ACCOUNT), (FakeCloudflare(refuse=("PUT", 500, 1)), NOT_MADE),
    (FakeCloudflare(refuse=("services", 403, 10000)), BAD_TOKEN),
    (FakeCloudflare(refuse=("PUT", 403, 1, "workers.api.error.email_verification_required")), NO_EMAIL)])
def test_what_cloudflare_refuses_is_explained(cloudflare, error):
    with pytest.raises(ValueError) as e:
        asyncio.run(make_relay(TOKEN, transport=cloudflare))
    assert str(e.value) == error


@pytest.mark.parametrize("tag", [None, TAG])
def test_a_relay_without_an_address_is_removed_again(tag):
    cloudflare = FakeCloudflare(refuse=("POST", 500, 1), tag=tag)
    with pytest.raises(ValueError):
        asyncio.run(make_relay(TOKEN, True, transport=cloudflare))
    # But not one that was there before.
    assert ("DELETE /accounts/a0/workers/scripts/agent-chat" in dict(cloudflare.asked)) == (tag is None)


def test_the_relay_is_uploaded_as_wrangler_does():
    wrangler = json.loads("\n".join(line for line in (Path(__file__).parents[2] / "tests/support/wrangler.jsonc").read_text().splitlines()
                                    if not line.strip().startswith("//")))
    [migration] = wrangler["migrations"]
    assert UPLOAD["compatibility_date"] == wrangler["compatibility_date"]
    assert UPLOAD["migrations"] == {"new_tag": migration["tag"], "new_sqlite_classes": migration["new_sqlite_classes"]}
    assert [(b["name"], b["class_name"]) for b in LINES] == [(b["name"], b["class_name"]) for b in wrangler["durable_objects"]["bindings"]]


@pytest.fixture
def cloudflare(monkeypatch):
    """Stands in for Cloudflare and for the relay there; its answers can be changed."""
    class There:
        made, knows, has_one, removed = 0, True, False, ""
    there = There()

    async def make(token, replace=False, old=""):
        if there.has_one and not replace:
            raise Taken
        there.made += 1
        there.removed = old
        return {"url": f"http://127.0.0.1:1/{there.made}", "key": f"m{there.made}"}

    async def is_known(link):
        return there.knows
    monkeypatch.setattr(relay_module, "make_relay", make)
    monkeypatch.setattr(PickleLink.__mro__[1], "is_known", is_known)
    return there


def test_one_token_connects_pickle_and_the_phone(store, tmp_path, cloudflare):
    hub = Hub({"port": 1}, store, tmp_path)
    assert not hub.phone.state()["ready"] and not hub.pickle_state()["ready"]
    asyncio.run(hub.phone.set_up(TOKEN))
    assert hub.pickle_state()["ready"] and not hub.pickle_state()["set_up"]
    asyncio.run(hub.connect_pickle())
    assert cloudflare.made == 1
    phone, pickle = hub.phone.relay(), hub.pickle.relay()
    assert (phone["url"], pickle["url"]) == ("http://127.0.0.1:1/1/phone", "http://127.0.0.1:1/1/pickle") and phone["key"] == pickle["key"] == "m1"
    # Each has a key of its own, and only the owner can read them.
    assert len({phone["phone_key"], phone["secret"], pickle["pickle_key"], "m1"}) == 4
    for name in ("relay.json", "phone.json", "pickle.json"):
        assert (tmp_path / name).stat().st_mode & 0o777 == 0o600 and TOKEN not in (tmp_path / name).read_text()
    # The relay stays when both have gone, so that they come back without a token.
    asyncio.run(hub.phone.forget())
    asyncio.run(hub.disconnect_pickle())
    assert hub.pickle_state()["ready"] and not store.has_agent("pickle")
    asyncio.run(hub.connect_pickle())
    assert store.has_agent("pickle") and hub.pickle.relay()["pickle_key"] != pickle["pickle_key"] and cloudflare.made == 1


def test_a_relay_that_the_owner_has_deleted_is_made_anew(store, tmp_path, cloudflare):
    hub = Hub({"port": 1}, store, tmp_path)
    asyncio.run(hub.phone.set_up(TOKEN))
    # The phone's line finds that out by itself.
    hub.phone.refused, hub.phone.known, hub.phone.lost_at = 404, True, relay_module.time.monotonic() - 61
    assert not hub.pickle_state()["ready"]
    with pytest.raises(ValueError, match=RELAY_GONE):
        asyncio.run(hub.connect_pickle())
    asyncio.run(hub.connect_pickle(TOKEN))
    assert hub.phone.relay()["key"] == hub.pickle.relay()["key"] == "m2" and hub.phone.lost_at is None
    # With nobody on it, it is looked for before it is used again.
    asyncio.run(hub.phone.forget())
    asyncio.run(hub.disconnect_pickle())
    cloudflare.knows = False
    with pytest.raises(ValueError, match=RELAY_GONE):
        asyncio.run(hub.connect_pickle())
    assert not hub.pickle_state()["ready"] and not hub.pickle_state()["set_up"]


@pytest.mark.parametrize("token", [TOKEN, ""])
def test_a_pickle_of_version_02_moves_to_the_relay_of_both(store, tmp_path, cloudflare, token):
    """With a token its own relay goes at once. Without one, as the phone is connected already, the page says which one to delete."""
    (tmp_path / "pickle.json").write_text(json.dumps({"url": "https://agent-chat-1a2b3c4d.me.workers.dev", "key": "k", "pickle_key": "p"}))
    hub = Hub({"port": 1}, store, tmp_path)
    hub.keep_pickle_in_chat()
    store.mark_seen("pickle")
    hub.turns["pickle"].woken = {"call": (1, "new"), "at": time.monotonic(), "tries": 3}
    if not token:
        asyncio.run(hub.phone.set_up(TOKEN))
        # Until the owner wants it, the old one goes on.
        assert cloudflare.removed == "" and hub.pickle.relay()["key"] == "k"
    assert hub.pickle_state()["old"] == "agent-chat-1a2b3c4d" and hub.pickle_state()["came"]

    class Line:
        closed = 0

        async def close(self):
            self.closed += 1
    line = hub.pickle.line = Line()
    asyncio.run(hub.connect_pickle(token))
    assert line.closed and cloudflare.made == 1 and cloudflare.removed == ("agent-chat-1a2b3c4d" if token else "")
    assert hub.pickle.relay()["url"] == "http://127.0.0.1:1/1/pickle" and hub.pickle.kept().keys() == {"pickle_key"} | ({"left_behind"} if not token else set())
    # The owner sees its name until they have deleted it.
    assert hub.pickle_state()["left_behind"] == ("" if token else "agent-chat-1a2b3c4d")
    hub.pickle.clean()
    assert not hub.pickle_state()["left_behind"] and hub.pickle.kept().keys() == {"pickle_key"}
    # It comes with the new invitation only, and then it is called for all that waits.
    assert not hub.pickle_state()["old"] and not hub.pickle_state()["came"] and not hub.turns["pickle"].woken
    assert next(a for a in hub.agents() if a["name"] == "pickle")["note"]


def test_the_old_relay_goes_once_the_new_one_is_there():
    cloudflare = FakeCloudflare()
    asyncio.run(make_relay(TOKEN, old="agent-chat-1a2b3c4d", transport=cloudflare))
    assert cloudflare.asked[-1][0] == "DELETE /accounts/a0/workers/scripts/agent-chat-1a2b3c4d"
    # It may be in another account, or gone. If the new one fails, it stays.
    for refuse in (("DELETE", 404, NOT_THERE), ("PUT", 500, 1)):
        cloudflare = FakeCloudflare(refuse=refuse)
        if refuse[0] == "DELETE":
            assert asyncio.run(make_relay(TOKEN, old="agent-chat-1a2b3c4d", transport=cloudflare))["url"]
        else:
            with pytest.raises(ValueError):
                asyncio.run(make_relay(TOKEN, old="agent-chat-1a2b3c4d", transport=cloudflare))
            assert not any(call.startswith("DELETE") for call, _ in cloudflare.asked)


def test_the_page_asks_before_another_mac_loses_its_relay(store, tmp_path, cloudflare):
    hub = Hub({"port": 1}, store, tmp_path)
    page, cloudflare.has_one = TestClient(HubServer(hub).config.app, base_url="http://127.0.0.1:1"), True
    for path in ("/api/pickle", "/api/phone"):
        assert not page.get(path).json()["ready"]
        refused = page.post(path, json={"connect": True, "token": TOKEN})
        assert (refused.status_code, refused.json()) == (409, {"error": TAKEN})
    assert page.post("/api/phone", json={"connect": True, "token": TOKEN, "replace": True}).status_code == 200
    # The second needs neither.
    assert page.post("/api/pickle", json={"connect": True}).status_code == 200 and hub.pickle.is_set_up() and cloudflare.made == 1


def test_the_relay_is_asked_whether_it_knows_this_mac(tmp_path):
    async def run(status, port=None):
        async with websockets.serve(lambda line: None, "127.0.0.1", 0, process_request=lambda line, request: line.respond(status, "")) as server:
            port = port or server.sockets[0].getsockname()[1]
            (tmp_path / "relay.json").write_text(json.dumps({"url": f"http://127.0.0.1:{port}", "key": "m"}))
            return await PickleLink(tmp_path / "pickle.json", None).is_known()
    assert asyncio.run(run(426)) and not asyncio.run(run(401)) and not asyncio.run(run(404))
    with pytest.raises(ValueError, match=NO_CLOUDFLARE):
        asyncio.run(run(426, port=1))
    # With trouble there, nobody knows; it does not mean that the relay is gone.
    for status in (429, 500, 530):
        with pytest.raises(ValueError, match=NOT_MADE):
            asyncio.run(run(status))


class Relay:
    """Stands in for the relay on its line to the Mac."""

    def __init__(self, port, path):
        self.path, self.port, self.came = path, port, asyncio.Queue()

    async def take(self, line):
        line.heard = asyncio.Queue()
        self.came.put_nowait(line)
        async for said in line:
            line.heard.put_nowait(said)

    async def next(self):
        return await asyncio.wait_for(self.came.get(), 6)


async def hear(line):
    while True:
        said = await asyncio.wait_for(line.heard.get(), 5)
        if said != "ping":
            return json.loads(said)


def with_relay(tmp_path, act, command=None, lost=None, own=None):
    """Runs act(relay, link) while Pickle's link is connected. own: the relay that Pickle had for itself up to version 0.2."""
    async def go():
        relay = Relay(None, None)
        async with websockets.serve(relay.take, "127.0.0.1", 0) as server:
            url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            (tmp_path / "relay.json").write_text(json.dumps({"url": url, "key": "m"}))
            (tmp_path / "pickle.json").write_text(json.dumps({"url": url, "key": "k", **own} if own is not None else {"pickle_key": "p"}))
            link = PickleLink(tmp_path / "pickle.json", command, lost or (lambda body: None))
            link.pause = 0.05
            task = asyncio.create_task(link.keep_connected())
            try:
                await act(relay, link)
                assert not task.done()
            finally:
                task.cancel()
    asyncio.run(go())


KEY = {"key": hashlib.sha256(b"p").hexdigest()}


@pytest.mark.parametrize("end", ["closed", "replaced", "broken", "nonsense"])
def test_the_connection_comes_back_after_every_break(tmp_path, end):
    async def command(name, asked):
        return {"messages": []}

    async def act(relay, link):
        line = await relay.next()
        assert line.request.path == "/pickle/mac" and line.request.headers["authorization"] == "Bearer m" and await hear(line) == KEY
        if end == "closed":
            await line.close()
        elif end == "replaced":
            await line.close(4000, "Another one is here.")
        elif end == "broken":
            line.transport.abort()
        else:
            await line.send("not JSON")
        line = await relay.next()
        assert await hear(line) == KEY
        await line.send("pong")
        await line.send(json.dumps({"id": "1", "command": "read"}))
        assert await hear(line) == {"id": "1", "status": 200, "body": {"messages": []}}
        # Taken away and given again while the app runs. The key is worth nothing from that moment on.
        kept = link.path.read_text()
        await asyncio.wait_for(link.forget(), 4)
        assert await hear(line) == {"key": ""}
        link.path.write_text(kept)
        await relay.next()
    with_relay(tmp_path, act, command)


def test_a_relay_of_version_02_works_as_before(tmp_path, monkeypatch):
    monkeypatch.setattr(relay_module, "BEAT", 0.01)

    async def command(name, asked):
        return {"waiting": 0}

    async def act(relay, link):
        line = await relay.next()
        assert line.request.path == "/mac" and line.request.headers["authorization"] == "Bearer k"
        await asyncio.sleep(0.05)
        await line.send(json.dumps({"id": "1", "command": "waiting"}))
        # It knows neither keys nor a sign of life.
        assert json.loads(await asyncio.wait_for(line.heard.get(), 5))["id"] == "1"
        assert "/pickle" not in link.invitation() and "p-key" in link.invitation()
    with_relay(tmp_path, act, command, own={"pickle_key": "p-key"})


def test_the_relay_hears_that_the_mac_is_awake(tmp_path, monkeypatch):
    monkeypatch.setattr(relay_module, "BEAT", 0.02)

    async def act(relay, link):
        line = await relay.next()
        await hear(line)
        assert [await asyncio.wait_for(line.heard.get(), 5) for _ in range(3)] == ["ping"] * 3
        # After a sleep of the Mac it comes anew at once, without the usual pause.
        link.pause = 60
        await link.connect_anew()
        line = await relay.next()
        # When it only stood still, it finds out by itself. A line that stood for a while is made anew at once as well.
        monkeypatch.setattr(relay_module, "STOOD", 0)
        await hear(line)
        now = time.time
        monkeypatch.setattr(relay_module.time, "time", lambda: now() + 1000 * time.monotonic())
        await relay.next()
    with_relay(tmp_path, act)


@pytest.mark.parametrize("status, pauses", [(None, [1, 2, 4, 8, 10, 10, 10, 10]), (500, [1, 2, 4, 8, 16, 32, 60, 60])])
def test_it_tries_again_soon_and_for_ever(tmp_path, monkeypatch, caplog, status, pauses):
    waited, link = [], PickleLink(tmp_path / "pickle.json", None)
    link.relay_path.write_text(json.dumps({"url": "http://127.0.0.1:1", "key": "m"}))
    link.path.write_text(json.dumps({"pickle_key": "p"}))

    class NoRelay:
        async def __aenter__(self):
            raise websockets.InvalidStatus(websockets.Response(status, "", websockets.Headers())) if status else OSError("no internet")

        async def __aexit__(self, *args):
            pass

    async def wait_for(change, seconds):
        change.close()
        waited.append(seconds)
        if len(waited) == len(pauses):
            raise asyncio.CancelledError
        raise TimeoutError
    monkeypatch.setattr(websockets, "connect", lambda *args, **how: NoRelay())
    monkeypatch.setattr(relay_module.asyncio, "wait_for", wait_for)
    with caplog.at_level("INFO"), pytest.raises(asyncio.CancelledError):
        asyncio.run(link.keep_connected())
    # The log says once what is wrong, not at each try.
    assert waited == pauses and len(caplog.records) == 1


def test_who_has_hung_up_gets_nothing_any_more(tmp_path):
    handed_out, may = [], asyncio.Event()

    async def command(name, asked):
        await may.wait()
        handed_out.append(asked["id"])
        return {"waiting": 1}

    async def act(relay, link):
        line = await relay.next()
        await hear(line)
        for id in ("gone", "there"):
            await line.send(json.dumps({"id": id, "command": "waiting"}))
        # It leaves while it waits, and another one after its answer.
        await line.send(json.dumps({"id": "gone", "gone": True}))
        await line.send(json.dumps({"id": "unknown", "gone": True}))
        await asyncio.sleep(0.05)
        may.set()
        assert (await hear(line))["id"] == "there" and handed_out == ["there"]
    with_relay(tmp_path, act, command)


def test_what_a_dead_line_was_to_bring_is_given_back(tmp_path):
    lost = []

    async def command(name, params):
        return {"read": {"messages": [{"id": 1}]}, "post": params.get("said")}.get(name) or {"waiting": params["called"]}

    class Dead:
        async def send(self, text):
            pass

        async def ping(self):
            async def pong():
                raise websockets.ConnectionClosedError(None, None)
            return pong()
    link = PickleLink(tmp_path / "pickle.json", command, lost.append)
    asyncio.run(link.answer(Dead(), {"id": "a", "command": "waiting", "called": 0}))
    assert not lost
    asyncio.run(link.answer(Dead(), {"id": "b", "command": "read"}))
    asyncio.run(link.answer(Dead(), {"id": "c", "command": "waiting", "called": 1}))
    assert lost == [{"messages": [{"id": 1}]}, {"waiting": 1}]
    # What was posted is there; why something was not, Pickle has to hear.
    held = {"posted": False, "messages": [], "note": "web is at this already"}
    for said in ({"posted": True, "id": 3}, held):
        asyncio.run(link.answer(Dead(), {"id": "d", "command": "post", "said": said}))
    assert lost[2:] == [held]


def test_whoever_is_disconnected_without_the_internet_is_cut_off_later(tmp_path):
    async def act(relay, link):
        line = await relay.next()
        assert await hear(line) == KEY
        await line.close()
        link.line = None
        await link.forget()
        assert not link.is_set_up() and link.is_owed()
        line = await relay.next()
        assert await hear(line) == {"key": ""}
        for _ in range(100):
            await asyncio.sleep(0.01)
            if not link.is_owed():
                break
        assert not link.is_owed()
        # Then it is over: the Mac does not come again.
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(relay.next(), 1.5)
    with_relay(tmp_path, act, None)


def test_a_new_relay_does_not_inherit_the_trouble_of_the_old_one(tmp_path):
    link = PickleLink(tmp_path / "pickle.json", None)
    link.lost_at, link.known, link.refused = relay_module.time.monotonic() - 999, True, 404
    assert link.problem() == NO_RELAY
    asyncio.run(link.forget())
    assert link.problem() is None and link.changed.is_set()


# As much of Cloudflare as the relay needs. Its objects sleep in between, so what they hear comes as calls of their methods.
RUNTIME = """
globalThis.DurableObject = class { constructor(ctx, env) { Object.assign(this, { ctx, env }); } };
globalThis.WebSocketRequestResponsePair = class { constructor(request, response) { Object.assign(this, { request, response }); } };
let clock = 0;
Date.now = () => clock;
// The pauses of the relay pass at once.
const later = setTimeout;
globalThis.setTimeout = (done, ms, ...what) => (ms === 2_000 ? later(() => ((clock += ms), done()), 5) : later(done, ms, ...what));
class Socket extends EventTarget {
  static OPEN = 1;
  readyState = 1; got = [];
  accept() {}
  send(said) {
    if (this.readyState !== 1) throw new Error("This one is closed.");
    queueMicrotask(() => this.other.hears(said));
  }
  hears(said) {
    if (this.readyState !== 1) return;
    this.got.push(typeof said === "string" ? said : `${said.byteLength} bytes`);
    if (!this.object) return this.dispatchEvent(Object.assign(new Event("message"), { data: said }));
    if (said === "ping") return this.beats = new Date(clock), this.send("pong");
    this.object.webSocketMessage(this, said);
  }
  close(code = 1005) {
    if (this.readyState === 3) return;
    this.readyState = 3;
    queueMicrotask(() => this.other.ends(code));
  }
  ends(code) {
    if (this.readyState === 3) return;
    this.readyState = 3;
    this.got.push(code);
    if (this.object) this.object.webSocketClose(this, code);
    else this.dispatchEvent(new Event("close"));
  }
  serializeAttachment(what) { this.attachment = what; }
  deserializeAttachment() { return this.attachment; }
}
globalThis.WebSocket = Socket;
globalThis.WebSocketPair = class {
  constructor() {
    [this[0], this[1]] = [new Socket(), new Socket()];
    [this[0].other, this[1].other] = [this[1], this[0]];
  }
};
const Plain = Response;
globalThis.Response = class { constructor(body, { status, webSocket }) { Object.assign(this, { status, webSocket }); } static json(body, how) { return Plain.json(body, how); } };
function only(kind) {
  const sockets = [], kept = new Map();
  const object = new kind({
    storage: { get: async (key) => kept.get(key), put: async (key, value) => void kept.set(key, value) },
    setWebSocketAutoResponse() {},
    getWebSocketAutoResponseTimestamp: (ws) => ws.beats ?? null,
    acceptWebSocket: (ws, tags) => sockets.push(Object.assign(ws, { tags, object })),
    getWebSockets: (tag) => sockets.filter((ws) => ws.readyState !== 3 && ws.tags.includes(tag)),
    getTags: (ws) => ws.tags,
  });
  return { getByName: () => ({ fetch: (where, how) => object.fetch(new Request(where, how)) }) };
}
"""
RUN = """
const env = { MAC_KEY: "m", PICKLE: only(Pickle), PHONE: only(Phone) }, hangs = new AbortController();
// Until all that was said has arrived. A hash is made beside the rest, and on a busy Mac that takes its time.
const digest = crypto.subtle.digest.bind(crypto.subtle);
let hashes = 0;
crypto.subtle.digest = (...what) => (hashes += 1, digest(...what).finally(() => (hashes -= 1)));
const turn = async () => {
  for (let calm = 0; calm < 2; calm = hashes ? 0 : calm + 1) await new Promise((done) => setTimeout(done, 5));
};
const sha = async (text) => Buffer.from(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text))).toString("hex");
const ask = (path, key, how = {}) => relay.fetch(new Request("https://relay" + path, { ...how, headers: { authorization: `Bearer ${key}`, ...how.headers } }), env);
const said = async (answer) => [(await answer).status, await (await answer).json()];
const come = async (path, key) => (await ask(path, key, { headers: { upgrade: "websocket" } })).webSocket;
// The Mac comes and says which key lets the other one in.
const macComes = async (who) => {
  const mac = await come(`/${who}/mac`, "m");
  mac.send(JSON.stringify({ key: await sha("p") }));
  await turn();
  return mac;
};
const until = async (is) => {
  while (!is()) await turn();
};
const asked = (mac) => mac.got.filter((one) => one !== "pong").map((one) => (typeof one === "string" && one[0] === "{" ? JSON.parse(one) : one));
const out = {};
"""
PICKLE_RUN = """
out.closed = [await said(ask("/pickle/waiting", "p")), await said(ask("/pickle/mac", "x")), await said(ask("/pickle/mac", "m"))];
out.nothing = [];
for (const [path, how] of [["/"], ["/pickle"], ["/pickle/history"], ["/pickle/post"], ["/pickle/read", { method: "POST" }], ["/phone/read"], ["/other/mac"], ["/phone/x"]])
  out.nothing.push((await ask(path, "p", how)).status);
let mac = await macComes("pickle");
out.wrong = [await said(ask("/pickle/waiting", "m")), await said(ask("/pickle/waiting", ""))];
// Several listen at once, and each gets its own answer.
const one = ask("/pickle/waiting?wait=50", "p");
await turn();
const two = ask("/pickle/post", "p", { method: "POST", body: '{"text": "hi"}' });
await turn();
out.asked = asked(mac).map(({ id, ...rest }) => rest);
for (const [n, { id }] of asked(mac).entries()) mac.send(JSON.stringify({ id, status: 200 + n, body: { n } }));
out.answers = [await said(one), await said(two)];
// One hangs up.
const hung = ask("/pickle/read?wait=50", "p", { signal: hangs.signal });
await turn();
hangs.abort();
out.hung = [(await hung).status];
await turn();
const { id } = asked(mac).findLast((one) => one.command);
out.hung.push(asked(mac).some((one) => one.id === id && one.gone));
// The Mac slept: its line is dead, though nothing says so, and it connects anew. Then it gets the question once more.
const cut = ask("/pickle/read?wait=50", "p");
await turn();
const last = mac;
mac = await macComes("pickle");
await until(() => asked(mac).at(-1).command);
mac.send(JSON.stringify({ id: asked(mac).at(-1).id, status: 200, body: { wait: asked(mac).at(-1).wait } }));
out.cut = [await said(cut), last.got.at(-1)];
// Its line breaks, and Pickle writes before it is back.
mac.close();
await turn();
const early = ask("/pickle/post", "p", { method: "POST", body: "{}" });
await turn();
mac = await macComes("pickle");
await until(() => asked(mac).at(-1).command);
mac.send(JSON.stringify({ id: asked(mac).at(-1).id, status: 200, body: { posted: true } }));
out.early = await said(early);
// Who hangs up while it waits for that gets nothing.
mac.close();
await turn();
const leaves = new AbortController(), left = ask("/pickle/waiting", "p", { signal: leaves.signal });
await turn();
leaves.abort();
mac = await macComes("pickle");
out.left = [(await left).status, asked(mac).some((one) => one.command)];
// It takes the key back.
const late = ask("/pickle/waiting?wait=50", "p");
await turn();
mac.send(JSON.stringify({ key: "" }));
out.taken = [(await late).status, (await ask("/pickle/waiting", "p")).status];
mac.send(JSON.stringify({ key: await sha("p") }));
await turn();
// It sleeps, and nothing hangs until then.
clock += 49_000;
mac.send("ping");
await turn();
clock += 49_000;
const awake = ask("/pickle/waiting", "p");
await turn();
mac.send(JSON.stringify({ id: asked(mac).at(-1).id, status: 200, body: {} }));
out.awake = (await awake).status;
clock += 2_000;
const before = clock;
out.asleep = [...(await said(ask("/pickle/waiting", "p"))), clock - before];
out.long = (await ask("/pickle/post", "p", { method: "POST", body: "x".repeat(250_001) })).status;
"""
PHONE_RUN = """
const bytes = new ArrayBuffer(5), phoneComes = () => come("/phone", "p");
out.early = await said(ask("/phone", "p", { headers: { upgrade: "websocket" } }));
const mac = await macComes("phone");
out.plain = (await ask("/phone", "x")).status;
const phone = await phoneComes();
phone.send(bytes);
phone.send("mac");
await turn();
mac.send(bytes);
await turn();
// The Mac slept and connects anew; the last line of it ends without a word to the phone.
const mac2 = await macComes("phone");
await turn();
phone.send(bytes);
await turn();
const phone2 = await phoneComes();
await turn();
phone2.close();
await turn();
const phone3 = await phoneComes();
clock = 51_000;
phone3.send(bytes);
await turn();
mac2.close();
await turn();
const mac3 = await macComes("phone");
mac3.send(JSON.stringify({ key: await sha("new") }));
await turn();
out.old = (await ask("/phone", "p", { headers: { upgrade: "websocket" } })).status;
Object.assign(out, { phone: phone.got, phone2: phone2.got, phone3: phone3.got, mac: mac.got, mac2: mac2.got, mac3: mac3.got });
"""


def run_relay(tmp_path, script):
    relay = WORKER.read_text().replace('import { DurableObject } from "cloudflare:workers";', "").replace("export default {", "const relay = {")
    (tmp_path / "relay.mjs").write_text(f"{RUNTIME}\n{relay}\n{RUN}\n{script}\nconsole.log(JSON.stringify(out));\nprocess.exit(0);\n")
    done = subprocess.run(["node", str(tmp_path / "relay.mjs")], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.mark.skipif(not shutil.which("node"), reason="node runs the relay here")
def test_the_relay_passes_on_what_pickle_asks(tmp_path):
    out = run_relay(tmp_path, PICKLE_RUN)
    assert [status for status, _ in out["closed"]] == [503, 401, 426] and out["nothing"] == [404] * 8
    assert [status for status, _ in out["wrong"]] == [401, 401]
    assert out["asked"] == [{"command": "waiting", "wait": "50", "body": ""}, {"command": "post", "wait": None, "body": '{"text": "hi"}'}]
    assert out["answers"] == [[200, {"n": 0}], [201, {"n": 1}]] and out["hung"] == [499, True]
    # It hears nothing of a line that broke, and waits no longer than it wanted.
    assert out["cut"] == [[200, {"wait": "48"}], 4000] and out["early"] == [200, {"posted": True}] and out["left"] == [499, False]
    assert out["taken"] == [401, 401] and out["awake"] == 200 and out["long"] == 413
    status, body, seconds = out["asleep"]
    assert status == 503 and "open Agent Chat" in body["error"] and seconds == 8000


@pytest.mark.skipif(not shutil.which("node"), reason="node runs the relay here")
def test_the_relay_passes_on_between_the_phone_and_the_mac(tmp_path):
    out = run_relay(tmp_path, PHONE_RUN)
    assert (out["early"][0], out["plain"]) == (503, 426)
    # It hears each time the Mac comes. Another phone ends this one.
    assert out["phone"] == ["5 bytes", "mac", 4000] and out["mac"] == ["5 bytes", 4000] and out["phone2"] == []
    # A Mac that has said nothing for a while sleeps. With another key the phone is out at once.
    assert out["phone3"] == ["no mac", "no mac", "mac", 4001] and out["old"] == 401
    assert out["mac2"] == ["5 bytes", "gone"] and out["mac3"] == []
