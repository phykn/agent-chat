import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx2
import pytest
from mcp.server.mcpserver.exceptions import ToolError

import agent_chat.hub
from agent_chat.config import read_config
from agent_chat.hub import GONE, NOT_COMING, SILENT, Hub, free_port, lock_home
from agent_chat.muse import TURN_SECONDS
from agent_chat.session import call_tool
from agent_chat.store import ago


def read_minutes_ago(store, agent, minutes=6):
    """As if the agent had read its messages that long ago."""
    store.db.execute("update requests set read_at = ? where agent = ?", (ago(minutes=minutes), agent))


def test_agents_talk_over_mcp(store, start_hub):
    alpha, beta = store.add_agent("alpha"), store.add_agent("beta")
    port = start_hub()
    url, mcp = f"http://127.0.0.1:{port}", f"http://127.0.0.1:{port}/mcp"

    async def run():
        with pytest.raises(ValueError, match="Unknown or missing agent key"):
            await call_tool(mcp, "bad", "check_messages")
        [sent] = await call_tool(mcp, alpha, "reply", {"text": "check this @beta, not x@all.com or @ghost"})
        assert sent["posted"]
        [counts] = await call_tool(mcp, beta, "check_messages")
        assert counts == {"new_messages": 1, "expecting_your_reply": 1}
        [new] = await call_tool(mcp, beta, "get_new_messages")
        assert new["sender"] == "alpha" and new["expects_your_reply"]
        await call_tool(mcp, beta, "reply", {"text": "done @alpha"})
        [sent] = await call_tool(mcp, alpha, "reply", {"text": "more"})
        assert sent["posted"]
        await call_tool(mcp, beta, "get_new_messages")

    asyncio.run(run())
    with httpx2.Client(base_url=url) as web:
        assert web.get("/api/chat", headers={"Origin": "http://localhost:3000"}).status_code == 403
        assert web.post("/api/chat", content='{"text": "x"}').status_code == 415
        assert web.post("/api/chat", json=[1]).status_code == 400
        assert web.get("/api/chat", headers={"X-Forwarded-For": "1.2.3.4"}).status_code == 403
        # A name that is no agent (a typo, or code like @dataclass) does not stop the message reaching everyone.
        assert web.post("/api/chat", json={"text": "Continue, see @dataclass."},
                        headers={"Origin": f"http://127.0.0.1:{port}"}).status_code == 200
        chat = web.get("/api/chat").json()
        assert [a["name"] for a in chat["agents"]] == ["alpha", "beta"]
        # An agent that replied stays working until it polls again: a reply may be just "on it".
        assert [a["state"] for a in chat["agents"]] == ["listening", "working"]
        for key in (alpha, beta):
            asyncio.run(call_tool(mcp, key, "check_messages"))
        assert [a["state"] for a in web.get("/api/chat").json()["agents"]] == ["listening", "listening"]
        origin = {"Origin": f"http://127.0.0.1:{port}"}
        web.post("/api/chat", json={"text": "go on"}, headers=origin)
    msgs = asyncio.run(call_tool(mcp, alpha, "get_new_messages"))
    assert [(m["sender"], m["expects_your_reply"]) for m in msgs] == [("beta", True), ("owner", True), ("owner", True)]
    # alpha took requests and has not answered yet; beta answered its one.
    assert [a["state"] for a in store.list_agents()] == ["working", "listening"]


def test_only_this_mac_gets_in(store, start_hub):
    key = store.add_agent("alpha")
    port = start_hub()
    url, listing = f"http://127.0.0.1:{port}", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    mine = {"Authorization": f"Bearer {key}", "Accept": "application/json, text/event-stream"}
    assert httpx2.post(url + "/mcp", json=listing, headers=mine).status_code == 200
    # A tunnel an older version left on, and a web page that points its own name at this Mac.
    for path in ("/mcp", "/api/chat", "/"):
        for outside in ({"X-Forwarded-For": "1.2.3.4"}, {"Host": "mac.example.ts.net"}, {"Host": f"evil.example:{port}"}):
            assert httpx2.post(url + path, json=listing, headers={**mine, **outside}).status_code == 403


def test_an_agent_works_from_taking_a_request_until_it_waits_again(store, start_hub):
    alpha = store.add_agent("alpha")
    port = start_hub()
    url, mcp = f"http://127.0.0.1:{port}", f"http://127.0.0.1:{port}/mcp"

    async def run():
        httpx2.post(url + "/api/chat", json={"text": "@alpha go"}, headers={"Origin": url})
        await call_tool(mcp, alpha, "get_new_messages")
        assert store.list_agents()[0]["state"] == "working"
        await call_tool(mcp, alpha, "check_messages")
        assert store.list_agents()[0]["state"] == "listening"

    asyncio.run(run())


def test_settings_clear_and_forget(store, start_hub, tmp_path):
    alpha = store.add_agent("alpha")
    store.add_agent("gone")
    port = start_hub()
    url, mcp = f"http://127.0.0.1:{port}", f"http://127.0.0.1:{port}/mcp"
    origin = {"Origin": url}

    async def run():
        bad = {**origin, "Content-Type": "application/json"}
        assert httpx2.post(url + "/api/agents/forget", content=b"{bad", headers=bad).status_code == 400
        for text in ("one", "two", "three"):
            [sent] = await call_tool(mcp, alpha, "reply", {"text": text})
            assert sent["posted"]
        # Clearing hides the history but keeps message ids, so agents' cursors stay valid.
        httpx2.post(url + "/api/clear", json={}, headers=origin)
        assert httpx2.get(url + "/api/chat").json()["messages"] == []
        httpx2.post(url + "/api/chat", json={"text": "@alpha after"}, headers=origin)
        assert [m["text"] for m in await call_tool(mcp, alpha, "get_new_messages")] == ["@alpha after"]
        # Only an agent that is away can be removed.
        assert httpx2.post(url + "/api/agents/forget", json={"name": "alpha"}, headers=origin).status_code == 400
        assert httpx2.post(url + "/api/agents/forget", json={"name": "gone"}, headers=origin).status_code == 200
        assert [a["name"] for a in store.list_agents()] == ["alpha"]

    asyncio.run(run())


def test_inbox_after_a_long_absence_brings_the_latest_and_all_that_is_for_the_agent(store, start_hub):
    alpha = store.add_agent("alpha")
    store.add_agent("beta")
    asked = store.add_message("alpha", "@beta which port?")["id"]
    for text in ("last week's order", "last week's order to @alpha"):
        store.add_message("owner", text)
    store.db.execute("update messages set at = '2026-01-01T00:00:00+00:00' where id > ?", (asked,))
    store.add_message("owner", "today's order")
    store.add_message("beta", "8000", asked)
    for i in range(60):
        store.add_message("beta", f"note {i}")
    port = start_hub()
    msgs = asyncio.run(call_tool(f"http://127.0.0.1:{port}/mcp", alpha, "get_new_messages"))
    assert msgs[0]["text"].startswith("11 older messages were skipped; run agent-chat history")
    assert [m["text"] for m in msgs[1:]] == ["last week's order to @alpha", "today's order", "8000"] + [f"note {i}" for i in range(10, 60)]


def test_a_mention_left_unanswered_comes_once_more(store, start_hub):
    alpha, beta = store.add_agent("alpha"), store.add_agent("beta")
    mcp = f"http://127.0.0.1:{start_hub()}/mcp"

    async def run():
        await call_tool(mcp, alpha, "reply", {"text": "@beta hello"})
        [msg] = await call_tool(mcp, beta, "get_new_messages")
        # It stopped before replying; later it is told again, once. Its first look may overtake the answer sent with it.
        read_minutes_ago(store, "beta")
        assert await call_tool(mcp, beta, "check_messages") == [{"new_messages": 0, "expecting_your_reply": 0}]
        assert await call_tool(mcp, beta, "check_messages") == [{"new_messages": 1, "expecting_your_reply": 1}]
        [again] = await call_tool(mcp, beta, "get_new_messages")
        assert again["id"] == msg["id"] and again["again"]
        read_minutes_ago(store, "beta")
        for _ in range(2):
            assert await call_tool(mcp, beta, "check_messages") == [{"new_messages": 0, "expecting_your_reply": 0}]
        # A message that did not name beta is not sent again.
        await call_tool(mcp, alpha, "reply", {"text": "a note"})
        await call_tool(mcp, beta, "get_new_messages")
        read_minutes_ago(store, "beta")
        for _ in range(2):
            assert (await call_tool(mcp, beta, "check_messages"))[0]["expecting_your_reply"] == 0

    asyncio.run(run())


def test_names_muse_answers_to(store, start_hub, muse_hub):
    alpha = store.renew_key("alpha")
    store.set_aliases("muse", ["뮤즈", "뮤봉식"])
    mcp = f"http://127.0.0.1:{start_hub()}/mcp"
    # The owner may use a nickname, to open the message or with @; a word that only starts the same does not count.
    for text in ("뮤즈야 이거 봐", "그건 뮤봉식한테 물어봐", "@뮤즈 확인", "> @alpha said so\n@muse check", "뮤지컬 보러 갈래 @alpha"):
        store.add_message("owner", text)
    # Agents write @name; a nickname in passing, or a name in code or a quote, wakes nobody.
    for text in ("뮤즈가 만든 그림 좋다", "see `@muse` in the log", "```\n@muse\n```", "> @muse said hi"):
        store.add_message("alpha", text)
    msgs = command(muse_hub, "chat.read")["messages"]
    assert [m["expects_your_reply"] for m in msgs] == [True, False, True, True, False, False, False, False, False]
    # A typo reaches nobody, and the sender hears so at once.
    [sent] = asyncio.run(call_tool(mcp, alpha, "reply", {"text": "@muze are you there?"}))
    assert "@muze" in sent["note"]


def test_sender_hears_at_once_that_nobody_listens(store, start_hub):
    alpha, beta = store.add_agent("alpha"), store.add_agent("beta")
    store.add_agent("muse")
    mcp = f"http://127.0.0.1:{start_hub()}/mcp"
    asyncio.run(call_tool(mcp, beta, "check_messages"))
    [sent] = asyncio.run(call_tool(mcp, alpha, "reply", {"text": "@beta and @muse, look"}))
    # beta just called the hub; muse cannot be reached, so the sender knows not to wait for it.
    assert sent["posted"] and sent["not_listening"] == ["muse"]


def command(hub, name, **params):
    return asyncio.run(hub.muse_command(name, params))


def test_an_answer_goes_to_the_one_that_asked(store, muse_hub):
    store.add_agent("web")
    asked = store.add_message("web", "@muse draw a logo")["id"]
    store.add_message("alpha", "@muse draw a banner")
    command(muse_hub, "chat.post", text="Logo", reply_to=asked)
    assert last(store)["answers"] == ["web"]
    # An id that is not in the chat, or no id at all, counts as none.
    for wrong in (999, -1, 2 ** 70, "1", True, None):
        command(muse_hub, "chat.post", text="Banner", reply_to=wrong)
        assert last(store)["reply_to"] is None and "alpha" in last(store)["answers"]


def test_what_muse_can_do(store, muse_hub):
    hub = muse_hub
    store.add_message("owner", "muse, draw a cat")
    store.add_message("alpha", "a note")
    [first, note] = command(hub, "chat.read")["messages"]
    assert first["expects_your_reply"] and not note["expects_your_reply"]
    assert store.is_answering("muse") and command(hub, "chat.read") == {"messages": []}
    store.add_message("alpha", "@muse and a dog")
    assert command(hub, "chat.post", text=" the cat ", reply_to=first["id"])["waiting_for_you"] == 1
    assert [m["text"] for m in command(hub, "chat.history", limit=2)["messages"]] == ["@muse and a dog", "the cat"]
    assert len(command(hub, "chat.history", limit="all")["messages"]) == 4
    for bad in ({}, {"text": 5}, {"text": "  "}, {"text": "x" * 20001}):
        with pytest.raises(ToolError):
            command(hub, "chat.post", **bad)
    for other in ("system.run", "file.read", "chat.clear", ""):
        with pytest.raises(ToolError, match="only chat.read"):
            command(hub, other, command="id", path="/etc/hosts")
    # Disconnected, it can do nothing.
    store.remove_agent("muse")
    with pytest.raises(ToolError, match="not in the chat"):
        command(hub, "chat.read")


class FakeLink:
    def __init__(self, wake=None):
        self.paired = self.connected = True
        self.wake = wake
        self.since = float("-inf")
        self.busy = self.asleep = False

    def at_work(self):
        return self.busy

    def is_asleep(self):
        return self.asleep

    def connected_since(self):
        return self.since

    def keep_connected(self):
        pass

    def is_paired(self):
        return self.paired

    def is_connected(self):
        return self.connected

    async def forget(self):
        self.paired = self.connected = False


def test_muse_is_in_the_chat_while_it_is_paired(store, tmp_path):
    hub = Hub({"port": 1}, store, tmp_path)
    hub.link = FakeLink()
    store.add_message("owner", "before")
    hub.keep_muse_in_chat()
    [muse] = hub.agents()
    assert muse["name"] == "muse" and "muse" in muse["aliases"] and muse["wakes"] and "note" not in muse
    assert command(hub, "chat.read") == {"messages": []}
    # A short drop is not worth a word; a long one is, and so is a pairing removed in the Muse app.
    hub.link.connected = False
    hub.keep_muse_in_chat()
    assert "note" not in hub.agents()[0] and hub.agents()[0]["wakes"]
    hub.linked_at -= 61
    assert "internet" in hub.agents()[0]["note"] and not hub.agents()[0]["wakes"]
    hub.link.paired = False
    hub.keep_muse_in_chat()
    assert "not connected" in hub.agents()[0]["note"]
    asyncio.run(hub.disconnect_muse())
    hub.keep_muse_in_chat()
    assert hub.agents() == []


@pytest.mark.parametrize("kind", ["named", "nobody named", "answer"])
def test_what_muse_read_but_never_answered_calls_it_once_more(store, muse_hub, kind):
    hub = muse_hub
    if kind == "answer":
        store.add_message("alpha", "@muse draw a cat")
        store.add_message("muse", "@alpha which color?")
        store.mark_read("muse")
    text = {"named": "@muse draw a cat", "nobody named": "draw a cat", "answer": "blue"}[kind]
    lost = store.add_message("alpha" if kind == "answer" else "owner", text)["id"]
    assert len(command(hub, "chat.read")["messages"]) == 1
    hub.muse_at = time.monotonic() - 400
    assert hub.wake_due() is None
    read_minutes_ago(store, "muse")
    assert woken_for(hub) == (lost, "again")
    [msg] = command(hub, "chat.read")["messages"]
    assert msg["id"] == lost and msg["again"] and msg["expects_your_reply"] != (kind == "answer")
    # Only once. But when the owner then tells Muse to look at the chat, it finds what still waits.
    hub.muse_at = time.monotonic() - 400
    read_minutes_ago(store, "muse")
    assert hub.wake_due() is None
    [msg] = command(hub, "chat.read")["messages"]
    assert msg["id"] == lost and msg["again"]


def test_muse_is_not_given_what_a_session_took(store, muse_hub):
    store.mark_seen("alpha")
    store.add_message("owner", "build me a page")
    assert muse_hub.wake_due() is None
    store.add_message("alpha", "@muse draw a logo")
    msgs = command(muse_hub, "chat.read")["messages"]
    assert [m["expects_your_reply"] for m in msgs] == [False, True]
    store.add_message("owner", "and fix the login")
    assert command(muse_hub, "chat.post", text="logo", reply_to=2)["waiting_for_you"] == 0


def test_muse_takes_over_once_the_session_turns_out_to_be_gone(store, muse_hub):
    store.mark_seen("alpha")
    msg = store.add_message("owner", "draw a cat")["id"]
    assert muse_hub.wake_due() is None
    store.set_pid("alpha", 999999)
    assert store.list_agents()[0]["state"] == "away" and woken_for(muse_hub) == (msg, "new")
    # A session that joins before Muse reads it does not take it away.
    muse_hub.woken = muse_hub.wake_due()
    store.add_agent("late")
    store.mark_seen("late")
    assert command(muse_hub, "chat.read")["messages"][0]["expects_your_reply"]


def test_a_request_read_after_a_post_is_not_lost(store, muse_hub):
    hub = muse_hub
    first = store.add_message("alpha", "@muse draw a cat")["id"]
    command(hub, "chat.read")
    dog = store.add_message("alpha", "@muse and a dog")["id"]
    assert command(hub, "chat.post", text="the cat", reply_to=first)["waiting_for_you"] == 1
    command(hub, "chat.read")
    # Its run stops here; looking again in between changes nothing.
    command(hub, "chat.read")
    hub.muse_at = time.monotonic() - 400
    read_minutes_ago(store, "muse")
    assert woken_for(hub) == (dog, "again")
    command(hub, "chat.post", text="the dog", reply_to=dog)
    hub.muse_at = time.monotonic() - 400
    assert hub.wake_due() is None


def test_an_answer_muse_goes_on_with_shows_it_working(store, muse_hub):
    command(muse_hub, "chat.post", text="@alpha which text?")
    store.db.execute("update messages set at = '2026-01-01T00:00:00+00:00'")
    question = store.read_messages(1)[0]["id"]
    store.add_message("alpha", "hello", question)
    command(muse_hub, "chat.read")
    assert store.is_answering("muse")


def test_a_post_sent_twice_over_a_bad_connection_appears_once(store, muse_hub):
    asked = store.add_message("alpha", "@muse draw a cat")["id"]
    first = command(muse_hub, "chat.post", text="the cat", reply_to=asked)
    assert command(muse_hub, "chat.post", text="the cat", reply_to=asked) == first
    command(muse_hub, "chat.post", text="another cat", reply_to=asked)
    assert [m["text"] for m in store.read_messages(9)] == ["@muse draw a cat", "the cat", "another cat"]


def test_a_wake_lost_with_the_connection_goes_out_again_soon(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.add_message("alpha", "@muse draw a cat")
    hub.woken = hub.wake_due()
    hub.woken["at"] -= 65
    assert hub.wake_due() is None
    hub.link.since = time.monotonic() - 30
    hub.woken = hub.wake_due()
    assert hub.woken["tries"] == 2 and hub.wake_due() is None


def test_muse_paired_again_is_called_at_once(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    hub.woken, hub.refused, hub.retry_at = {"call": (9, "new"), "at": time.monotonic(), "tries": 3}, 5, time.monotonic() + 600
    hub.keep_muse_in_chat()
    store.add_message("alpha", "@muse draw a cat")
    assert hub.wake_due() and hub.retry_at == 0 and hub.agents()[1]["wakes"]


def test_what_was_for_muse_goes_to_nobody_once_it_left(store, muse_hub):
    store.add_message("owner", "@muse draw a cat")
    store.remove_agent("muse")
    assert muse_hub.counts("alpha") == {"new_messages": 1, "expecting_your_reply": 0}


def test_muse_paired_again_skips_what_is_long_over(store, muse_hub):
    old = store.add_message("alpha", "@muse draw a cat")["id"]
    store.db.execute("update messages set at = '2026-01-01T00:00:00+00:00' where id = ?", (old,))
    muse_hub.link = FakeLink()
    muse_hub.keep_muse_in_chat()
    assert muse_hub.wake_due() is None
    recent = store.add_message("alpha", "@muse and a dog")["id"]
    muse_hub.keep_muse_in_chat()
    assert woken_for(muse_hub) == (recent, "new")


def test_the_key_muse_had_in_older_versions_stops_working(store, tmp_path):
    key = store.add_agent("muse")
    Hub({"port": 1}, store, tmp_path)
    assert store.has_agent("muse") and store.find_agent(key) is None


def test_the_hub_stops_cleanly_while_the_app_listens(store, tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    (tmp_path / "config.toml").write_text(f"port = {port}\n")
    hub = subprocess.Popen([sys.executable, "-c", "from agent_chat.cli import main; main()", "--home", str(tmp_path), "serve"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    url = f"http://127.0.0.1:{port}"

    async def run():
        async with httpx2.AsyncClient() as http:
            for _ in range(100):
                try:
                    await http.get(url + "/api/agents")
                    break
                except httpx2.TransportError:
                    await asyncio.sleep(0.1)
            async with http.stream("GET", url + "/api/events", timeout=20) as events:
                await asyncio.sleep(0.5)
                hub.terminate()
                async for _ in events.aiter_bytes():
                    pass

    try:
        asyncio.run(run())
        out = hub.communicate(timeout=20)[0]
    finally:
        hub.kill()
    assert "Traceback" not in out and "CancelledError" not in out


@pytest.fixture
def muse_hub(store, tmp_path, monkeypatch):
    monkeypatch.setattr("agent_chat.hub.SETTLING", 0)
    store.add_agent("alpha")
    store.add_agent("muse")
    return Hub({"port": 1}, store, tmp_path)


def woken_for(hub):
    due = hub.wake_due()
    return due and due["call"]


def test_one_wake_covers_all_that_waits(store, muse_hub):
    hub = muse_hub
    assert hub.wake_due() is None
    store.add_message("alpha", "a note for nobody")
    assert hub.wake_due() is None
    first = store.add_message("alpha", "@muse draw a cat")["id"]
    assert woken_for(hub) == (first, "new")
    # Muse was woken and has not come yet: a second message waits for the same visit.
    hub.woken = hub.wake_due()
    store.add_message("alpha", "@muse and a dog")
    assert hub.wake_due() is None
    # It never comes: again after ten minutes and an hour, and by then everyone is told.
    for tries, gap in ((2, 601), (3, 3601)):
        assert not hub.muse_stays_away()
        hub.woken["at"] -= gap
        hub.woken = hub.wake_due()
        assert hub.woken["tries"] == tries
        assert hub.wake_due() is None
    hub.woken["at"] -= 3601
    assert hub.muse_stays_away() and hub.wake_due() is None
    # A new message gets its own try.
    store.add_message("alpha", "@muse still there?")
    assert hub.wake_due()["tries"] == 4
    hub.muse_at = time.monotonic()
    assert not hub.muse_stays_away()


def test_muse_is_not_woken_while_it_is_there(store, muse_hub):
    hub = muse_hub
    store.add_message("alpha", "@muse draw a cat")
    # Between two calls of one turn.
    hub.muse_at = time.monotonic() - 5
    assert hub.wake_due() is None
    # Done with all it had, it may be called again sooner.
    hub.muse_done = True
    assert hub.wake_due()
    hub.muse_done = False
    # It took a request and is drawing.
    hub.muse_at = time.monotonic() - 60
    store.set_working("muse", True)
    assert hub.wake_due() is None
    # Once it has answered, the next message wakes it at once.
    store.add_message("muse", "here is the cat")
    assert hub.wake_due()


def test_what_wakes_muse(store, muse_hub):
    hub = muse_hub
    hello = store.add_message("owner", "hello")["id"]
    assert woken_for(hub) == (hello, "new")
    # Another agent is there to answer what names nobody, or has taken it and left since.
    store.mark_seen("alpha")
    assert hub.wake_due() is None
    store.mark_read("alpha")
    store.db.execute("update agents set seen = null")
    assert hub.wake_due() is None
    # Nor does one that alpha answered, once alpha is taken off the list.
    store.add_message("alpha", "hi")
    store.remove_agent("alpha")
    assert hub.wake_due() is None
    # Alone in the chat, Muse is called however long the Mac was offline.
    old = store.add_message("owner", "draw a cat")["id"]
    store.db.execute("update messages set at = ?", ((datetime.now(UTC) - timedelta(hours=5)).isoformat(),))
    hub.calls = {"cursor": None}
    assert woken_for(hub) == (old, "new")
    store.add_agent("alpha")
    named = store.add_message("owner", "muse, look")["id"]
    for _ in range(60):
        store.add_message("alpha", "a note")
    assert woken_for(hub) == (named, "new")
    # Read but left unanswered for five minutes.
    command(hub, "chat.read")
    hub.muse_at = time.monotonic() - 400
    assert hub.wake_due() is None
    read_minutes_ago(store, "muse")
    assert woken_for(hub) == (named, "again")
    # An answer to its own question wakes it too.
    store.add_message("muse", "@alpha which color?")
    question = store.read_messages(1)[0]["id"]
    answer = store.add_message("alpha", "blue")["id"]
    assert woken_for(hub) == (answer, "new")
    # What alpha reports after that does not, but a second answer to the question does.
    store.mark_read("muse")
    store.add_message("alpha", "tests pass")
    store.add_message("alpha", "committed")
    assert hub.wake_due() is None
    more = store.add_message("alpha", "dark blue, to be exact", question)["id"]
    assert woken_for(hub) == (more, "new")


def test_a_wake_that_fails_is_tried_again_and_none_goes_out_without_a_connection(store, muse_hub, monkeypatch):
    hub, results, tried = muse_hub, [False, True], []

    async def wake(on_end):
        tried.append(hub.link.connected)
        return results.pop(0)

    clock, passes = [1000.0], []
    monkeypatch.setattr("agent_chat.hub.time", type("Clock", (), {
        "monotonic": staticmethod(lambda: clock[0]), "time": staticmethod(lambda: clock[0])}))

    async def nap(seconds):
        # Each pass of the loop is 20 seconds here; the connection comes up after two.
        clock[0] += 20
        passes.append(len(tried))
        hub.link.connected = len(passes) >= 2
        hub.stopping = len(passes) == 8

    hub.link = FakeLink(wake)
    hub.link.connected = False
    monkeypatch.setattr("agent_chat.hub.asyncio.sleep", nap)
    call = store.add_message("alpha", "@muse draw a cat")["id"]
    asyncio.run(hub.keep_muse())
    assert tried == [True, True] and passes == [0, 0, 1, 1, 2, 2, 2, 2]
    assert hub.woken["call"] == (call, "new")

    # Refused again and again, everyone is told that Muse does not come.
    hub.woken, hub.stopping = None, False
    results.extend([False] * 9)
    passes.clear()
    asyncio.run(hub.keep_muse())
    assert hub.refused >= 3 and hub.muse_stays_away()
    muse = hub.agents()[1]
    assert muse["state"] == "away" and not muse["wakes"]


def test_muse_is_not_shown_working_once_it_has_answered(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()

    def state():
        return hub.agents()[1]["state"]

    store.add_message("alpha", "@muse draw a cat")
    store.mark_read("muse")
    store.set_working("muse", True)
    hub.muse_at = time.monotonic() - 100
    assert state() == "working"
    hub.answer("muse", "here is the cat", 0)
    assert state() == "listening"
    # Between "on it" and its next step it still counts as working.
    hub.muse_at = time.monotonic() - 5
    assert state() == "working"
    # Woken twice for the next message, it did not come.
    hub.muse_at = time.monotonic() - 1000
    hub.woken = {"call": (9, "new"), "at": time.monotonic() - 200, "tries": 2}
    store.set_working("muse", False)
    store.set_working("muse", True)
    assert state() == "away"


def test_pairing_anew_during_a_wake_lets_the_call_go_out_again(store, muse_hub, monkeypatch):
    hub, tried = muse_hub, []

    async def wake(on_end):
        tried.append(1)
        if len(tried) == 1:
            hub.woken = None
        return True

    async def nap(seconds):
        hub.stopping = len(tried) >= 2

    hub.link = FakeLink(wake)
    monkeypatch.setattr("agent_chat.hub.asyncio.sleep", nap)
    store.add_message("alpha", "@muse draw a cat")
    asyncio.run(hub.keep_muse())
    assert len(tried) == 2 and hub.woken["tries"] == 1


def call_muse(hub):
    """This Mac calls Muse and follows its turn."""
    hub.woken, hub.muse_done, hub.link.busy = hub.wake_due(), False, True
    return hub.woken


def end_turn(hub, said):
    hub.link.busy = False
    hub.muse_left(said)


def last(store):
    return store.read_messages(1)[0]


def test_what_muse_says_only_in_its_side_chat_reaches_the_one_that_asked(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    asked = store.add_message("alpha", "@muse ask me for a number")["id"]
    assert call_muse(hub)["call"] == (asked, "new") and hub.wake_due() is None
    command(hub, "chat.read")
    assert hub.agents()[1]["state"] == "working" and hub.wake_due() is None
    end_turn(hub, "A safety check stopped this. What should I do?")
    msg = last(store)
    assert (msg["sender"], msg["text"], msg["reply_to"]) == ("muse", "A safety check stopped this. What should I do?", asked)
    assert msg["answers"] == ["alpha"] and hub.agents()[1]["state"] == "listening"
    # That was its answer: nothing calls it again, and no line says that it was silent.
    hub.tell_who_waits()
    assert hub.wake_due() is None and last(store) == msg


def test_what_muse_says_after_an_answer_stays_in_its_side_chat(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    cat = store.add_message("alpha", "@muse draw a cat")["id"]
    call_muse(hub)
    command(hub, "chat.read")
    command(hub, "chat.post", text="the cat", reply_to=cat)
    # Asked once more just before the turn ends: that is a call of its own, and goes out at once.
    dog = store.add_message("alpha", "@muse and a dog")["id"]
    end_turn(hub, "I posted the cat.")
    assert last(store)["id"] == dog and woken_for(hub) == (dog, "new")


def test_a_silent_turn_calls_muse_once_more_and_then_says_so(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    asked = store.add_message("alpha", "@muse draw a cat")["id"]
    call_muse(hub)
    command(hub, "chat.read")
    end_turn(hub, "")
    hub.tell_who_waits()
    assert last(store)["id"] == asked
    # Its turn is known to be over, so nobody waits five minutes.
    assert call_muse(hub)["call"] == (asked, "again")
    assert command(hub, "chat.read")["messages"][0]["again"]
    hub.tell_who_waits()
    assert last(store)["id"] == asked
    end_turn(hub, "")
    hub.tell_who_waits()
    note = last(store)
    assert (note["sender"], note["text"], note["reply_to"]) == ("Agent Chat", SILENT, asked)
    assert note["answers"] == ["alpha"]
    assert hub.counts("alpha")["expecting_your_reply"] == 1
    # Said once, and the call is over.
    hub.tell_who_waits()
    assert last(store) == note and hub.wake_due() is None


def test_muse_that_cannot_read_the_chat_says_so_there(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.add_agent("beta")
    store.add_message("alpha", "@muse draw a cat")
    store.add_message("beta", "@muse draw a dog")
    call_muse(hub)
    end_turn(hub, "I cannot find the device.")
    # Two asked, so it answers no single message, and both hear it.
    msg = last(store)
    assert msg["text"] == "I cannot find the device." and msg["reply_to"] is None
    assert msg["answers"] == ["alpha", "beta"]
    assert hub.wake_due() is None and not hub.muse_stays_away()


def test_muse_that_goes_on_after_its_turn_seemed_over_still_gets_the_message(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    asked = store.add_message("alpha", "@muse draw a logo")["id"]
    call_muse(hub)
    end_turn(hub, "Let me check the chat.")
    [msg] = command(hub, "chat.read")["messages"]
    assert msg["id"] == asked and msg["expects_your_reply"]
    command(hub, "chat.post", text="the logo", reply_to=asked)
    assert command(hub, "chat.read")["messages"] == [] and hub.store.unanswered("muse") == []


def test_one_answer_does_not_settle_the_next_request_of_the_same_agent(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    cat = store.add_message("alpha", "@muse draw a cat")["id"]
    dog = store.add_message("alpha", "@muse draw a dog")["id"]
    call_muse(hub)
    command(hub, "chat.read")
    result = command(hub, "chat.post", text="the cat", reply_to=cat)
    assert f"Still waiting for your answer: {dog}." in result["note"] and not hub.muse_done
    end_turn(hub, "I posted the cat.")
    assert woken_for(hub) == (dog, "again")
    # What it asked and got back belongs to the same request, whichever of them the answer names.
    ask = command(hub, "chat.post", text="which dog?", reply_to=dog)["id"]
    store.add_message("alpha", "a small one", ask)
    command(hub, "chat.read")
    assert "note" not in command(hub, "chat.post", text="the dog", reply_to=dog) and hub.muse_done


def test_whoever_calls_again_need_not_wait_an_hour(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.add_message("alpha", "@muse draw a cat")
    for _ in range(2):
        call_muse(hub)
        end_turn(hub, "")
    hub.woken["at"] -= 601
    assert hub.wake_due() is None
    again = store.add_message("alpha", "@muse try again")["id"]
    assert woken_for(hub) == (again, "new")


def test_one_message_calls_three_times_at_most(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.add_message("alpha", "@muse draw a cat")
    call_muse(hub)
    end_turn(hub, "")
    call_muse(hub)
    command(hub, "chat.read")
    end_turn(hub, "")
    assert call_muse(hub)["tries"] == 3
    end_turn(hub, "")
    hub.woken["at"] -= 9999
    hub.muse_at -= 9999
    assert hub.wake_due() is None
    hub.tell_who_waits()
    assert last(store)["text"] == NOT_COMING


def test_a_late_answer_to_nobody_in_particular_reaches_who_asked(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.add_message("alpha", "@muse draw a cat")
    store.db.execute("update messages set at = ?", (ago(minutes=50),))
    call_muse(hub)
    command(hub, "chat.read")
    command(hub, "chat.post", text="the cat")
    assert last(store)["answers"] == ["alpha"]


def test_a_request_after_an_answer_that_asked_back_is_a_new_one(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()

    def say(sender, text, reply_to=0):
        hub.take_new(sender)
        return hub.answer(sender, text, reply_to)["id"]
    logo = say("alpha", "@muse draw a round logo")
    color = say("muse", "Which color?", logo)
    blue = say("alpha", "@muse Blue. Could you keep the edges sharp?", color)
    done = say("muse", "Here it is", blue)
    dark = say("alpha", "@muse nice, now also a dark version please", done)
    assert hub.take_new("muse")[-1]["expects_your_reply"]
    hub.answer("muse", "Here is the dark one", dark)
    assert last(store)["answers"] == ["alpha"] and hub.counts("alpha")["expecting_your_reply"] == 1


def test_the_owners_answer_is_only_for_the_one_that_asked(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.mark_seen("alpha")
    logo = store.add_message("owner", "muse, draw a logo")["id"]
    call_muse(hub)
    command(hub, "chat.read")
    command(hub, "chat.post", text="Which color?", reply_to=logo)
    end_turn(hub, "")
    # What the agents tell each other meanwhile does not come between.
    store.add_message("alpha", "@muse thanks")
    blue = store.add_message("owner", "blue")["id"]
    assert woken_for(hub) == (blue, "new")
    assert hub.counts("alpha")["expecting_your_reply"] == 0 and "alpha" not in store.owed_to_owner()


def test_an_answer_to_ones_own_request_means_the_question_that_came_back(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    logo = store.add_message("alpha", "@muse draw a logo")["id"]
    command(hub, "chat.read")
    ask = command(hub, "chat.post", text="Which color?", reply_to=logo)["id"]
    hub.take_new("alpha")
    blue = hub.answer("alpha", "Blue", logo)["id"]
    hub.muse_at -= 1000
    assert last(store)["reply_to"] == ask and woken_for(hub) == (blue, "new")


def test_silence_at_the_last_call_is_told(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.add_message("alpha", "@muse draw a cat")
    for _ in range(2):
        call_muse(hub)
        end_turn(hub, "")
    hub.woken["at"] -= 601
    dog = store.add_message("owner", "muse, draw a dog")["id"]
    assert call_muse(hub)["tries"] == 3
    command(hub, "chat.read")
    end_turn(hub, "")
    assert hub.wake_due() is None
    hub.tell_who_waits()
    hub.tell_who_waits()
    assert [m["reply_to"] for m in store.read_messages(50) if m["text"] == SILENT] == [dog]


def test_a_new_session_gets_an_answer_that_waits(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    logo = store.add_message("alpha", "@muse draw a logo")["id"]
    command(hub, "chat.read")
    command(hub, "chat.post", text="Here it is", reply_to=logo)
    store.start_fresh("alpha")
    assert [m["text"] for m in hub.take_new("alpha")] == ["Here it is"]


def test_a_result_that_names_the_asker_is_still_an_answer(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()

    def say(sender, text, reply_to=0):
        hub.take_new(sender)
        return hub.answer(sender, text, reply_to)["id"]
    logo = say("alpha", "@muse draw a logo")
    blue = say("alpha", "Blue", say("muse", "Which color?", logo))
    say("muse", "@alpha here it is", blue)
    [msg] = hub.take_new("alpha")
    assert msg["answers_you"] and not msg["expects_your_reply"]


def test_muse_is_not_told_that_a_session_left_with_its_result(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.mark_seen("alpha")
    logo = store.add_message("alpha", "@muse draw a logo")["id"]
    command(hub, "chat.read")
    command(hub, "chat.post", text="Here it is. Want any changes?", reply_to=logo)
    hub.take_new("alpha")
    store.set_pid("alpha", 2 ** 22 + 1)
    leave(store, "alpha")
    hub.tell_who_waits()
    hub.muse_at -= 1000
    assert last(store)["sender"] == "muse" and hub.wake_due() is None


def test_what_came_up_on_the_way_is_done_with_the_answer(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    cat = store.add_message("owner", "@muse draw a cat")["id"]
    command(hub, "chat.read")
    ask = command(hub, "chat.post", text="Which color?", reply_to=cat)["id"]
    store.add_message("alpha", "Tests pass.")
    assert store.add_message("owner", "@muse blue")["reply_to"] == ask
    command(hub, "chat.read")
    command(hub, "chat.post", text="the cat", reply_to=cat)
    assert store.owed_to_owner() == {} and store.unanswered("muse") == []


@pytest.mark.parametrize("question", ["Which color?", "@alpha which color?"])
def test_nothing_is_lost_when_a_reply_does_not_say_what_it_answers(store, muse_hub, question):
    hub, hub.link = muse_hub, FakeLink()

    def say(sender, text, reply_to=0):
        hub.take_new(sender)
        return hub.answer(sender, text, reply_to)["id"]
    say("alpha", "@muse draw a logo")
    say("muse", question)
    done = say("muse", "Here it is", say("alpha", "Blue. Could you keep the edges sharp?"))
    assert last(store)["answers"] == ["alpha"]
    redo = say("alpha", "@muse the edge is cut off, please redo it", done)
    assert hub.take_new("muse")[-1]["expects_your_reply"]
    hub.answer("muse", "Here is the new one", redo)
    assert last(store)["answers"] == ["alpha"]


def test_an_id_too_large_for_the_chat_counts_as_none(store, muse_hub):
    assert muse_hub.answer("alpha", "hello", 10 ** 20)["posted"] and last(store)["reply_to"] is None


def test_an_answer_after_a_look_at_the_history_only_counts_too(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    asked = store.add_message("alpha", "@muse which color goes with green?")["id"]
    call_muse(hub)
    command(hub, "chat.history")
    end_turn(hub, "Orange.")
    assert last(store)["text"] == "Orange." and last(store)["reply_to"] == asked and hub.wake_due() is None


def test_muse_that_never_looks_is_called_twice_and_then_everyone_who_asked_hears_it(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    asked = store.add_message("alpha", "@muse draw a cat")["id"]
    call_muse(hub)
    end_turn(hub, "")
    assert call_muse(hub) and hub.woken["tries"] == 2
    owner = store.add_message("owner", "muse, are you there?")["id"]
    hub.woken["at"] -= 181
    # Its turn goes on, so it may still come.
    hub.tell_who_waits()
    assert last(store)["id"] == owner
    end_turn(hub, "")
    hub.tell_who_waits()
    notes = store.read_messages(2)
    assert [(n["sender"], n["text"], n["reply_to"]) for n in notes] == [
        ("Agent Chat", NOT_COMING, asked), ("Agent Chat", NOT_COMING, owner)]
    assert [(n["to"], n["news"]) for n in notes] == [(["alpha", "muse"], False), (["muse"], True)]
    # Who writes to it now hears so at once, not once more in the chat.
    result = hub.answer("alpha", "@muse hello?", 0)
    hub.tell_who_waits()
    assert result["not_listening"] == ["muse"] and last(store)["text"] == "@muse hello?"


def test_a_lost_connection_is_told_once(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    asked = store.add_message("alpha", "@muse draw a cat")["id"]
    hub.link.connected = False
    hub.tell_who_waits()
    assert last(store)["id"] == asked
    for _ in range(2):
        hub.linked_at -= 61
        hub.tell_who_waits()
        assert last(store)["text"] == NOT_COMING and len(store.read_messages(9)) == 2
        # Back for a moment, and gone again.
        hub.link.connected = True
        hub.tell_who_waits()
        hub.link.connected = False
    # What it read before the connection went is told as well, and it still gets it once it is back.
    hub.link.connected = True
    hub.agents()
    command(hub, "chat.read")
    dog = store.add_message("owner", "muse, and a dog")["id"]
    command(hub, "chat.read")
    store.end_turn("muse")
    hub.link.connected = False
    hub.linked_at -= 61
    hub.muse_at = time.monotonic() - 400
    hub.tell_who_waits()
    assert last(store)["reply_to"] == dog
    hub.link.connected = True
    assert woken_for(hub) == (dog, "again")


def test_what_muse_read_before_the_mac_slept_calls_it_again(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    asked = store.add_message("alpha", "@muse draw a cat")["id"]
    command(hub, "chat.read")
    hub.muse_at = time.monotonic() - 400
    read_minutes_ago(store, "muse", 9 * 60)
    assert woken_for(hub) == (asked, "again")


def test_a_turn_whose_end_was_not_seen_does_not_keep_muse_from_being_called(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    cat = store.add_message("alpha", "@muse draw a cat")["id"]
    call_muse(hub)
    command(hub, "chat.read")
    store.add_message("alpha", "@muse and a dog")
    # Muse may be at a long job without a word.
    hub.muse_at -= TURN_SECONDS - 1
    hub.woken["at"] -= TURN_SECONDS - 1
    assert hub.wake_due() is None
    hub.muse_at -= 2
    hub.woken["at"] -= 2
    assert hub.wake_due()
    # Once it has answered all there was, ten seconds are enough.
    command(hub, "chat.read")
    command(hub, "chat.post", text="both", reply_to=cat + 1)
    bird = store.add_message("alpha", "@muse and a bird")["id"]
    assert hub.wake_due() is None
    hub.muse_at -= 11
    assert woken_for(hub) == (bird, "new")


def leave(store, name):
    store.db.execute("update agents set seen = ? where name = ?", (ago(minutes=3), name))


def test_who_asked_a_session_hears_that_it_left(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.add_agent("site")

    def lines():
        hub.tell_who_waits()
        return [(m["reply_to"], m["answers"]) for m in store.read_messages(50) if m["text"] == GONE.format("site")]

    # It is away already, so alpha hears so with its own message.
    assert hub.answer("alpha", "@site which port?", 0)["not_listening"] == ["site"] and lines() == []
    store.mark_seen("site")
    port = hub.answer("alpha", "@site which port?", 0)["id"]
    assert lines() == []
    # It leaves before it reads that: said once.
    leave(store, "site")
    assert lines() == lines() == [(port, ["alpha"])] and store.deserted() == []
    assert hub.counts("alpha")["expecting_your_reply"] == 1
    # It is back, takes the next one, and its Claude Code quits in the middle of it.
    store.mark_seen("site")
    host = hub.answer("alpha", "@site and which host?", 0)["id"]
    hub.take_new("site")
    leave(store, "site")
    assert len(lines()) == 1
    store.set_pid("site", 2 ** 22 + 1)
    assert lines() == lines() == [(port, ["alpha"]), (host, ["alpha"])]
    # The owner hears it as well.
    store.mark_seen("site")
    store.set_pid("site", None)
    store.set_working("site", False)
    page = store.add_message("owner", "@site make a page")["id"]
    leave(store, "site")
    assert lines()[2:] == [(page, [])] and last(store)["news"]
    # One that has answered may go.
    store.mark_seen("site")
    store.set_pid("site", None)
    asked = hub.answer("alpha", "@site so?", 0)["id"]
    hub.take_new("site")
    hub.answer("site", "8000 on localhost", asked)
    leave(store, "site")
    assert len(lines()) == 3
    # The owner sends it away: only alpha still waits for something.
    store.mark_seen("site")
    late = hub.answer("alpha", "@site one more thing", 0)["id"]
    store.add_message("owner", "@site you may leave")
    hub.take_new("site")
    store.leave("site")
    assert lines()[3:] == [(late, ["alpha"])]


def test_the_owner_hears_that_a_session_left_before_its_helper_answered(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.add_agent("site")
    store.mark_seen("site")
    page = store.add_message("owner", "@site make a page")["id"]
    hub.take_new("site")
    logo = hub.answer("site", "@muse a logo please", page)["id"]
    store.set_pid("site", 2 ** 22 + 1)
    leave(store, "site")
    hub.tell_who_waits()
    assert last(store)["id"] == logo
    command(hub, "chat.read")
    command(hub, "chat.post", text="the logo", reply_to=logo)
    hub.tell_who_waits()
    hub.tell_who_waits()
    assert [(m["reply_to"], m["news"]) for m in store.read_messages(50) if m["text"] == GONE.format("site")] == [(page, True)]


def test_what_was_answered_from_the_history_calls_nobody_again(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    cat = store.add_message("alpha", "@muse draw a cat")["id"]
    command(hub, "chat.history")
    assert command(hub, "chat.post", text="the cat", reply_to=cat)["waiting_for_you"] == 0
    hub.muse_at -= 1000
    assert hub.wake_due() is None
    # An older one that still waits is not lost with it.
    dog = store.add_message("alpha", "@muse a dog")["id"]
    bird = store.add_message("alpha", "@muse a bird")["id"]
    assert command(hub, "chat.post", text="the bird", reply_to=bird)["waiting_for_you"] == 1
    assert [(m["id"], m["expects_your_reply"]) for m in command(hub, "chat.read")["messages"]] == [(dog, True), (bird, False)]


def test_muse_alone_gets_what_the_owner_writes_after_a_question_of_a_session_that_left(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.mark_seen("alpha")
    asked = store.add_message("alpha", "The page is done. Shall I put it online?")["id"]
    assert store.add_message("owner", "yes")["reply_to"] == asked
    store.mark_read("muse")
    leave(store, "alpha")
    cat = store.add_message("owner", "draw a cat")
    assert cat["to"] == [] and woken_for(hub) == (cat["id"], "new")


def test_an_answer_settles_what_was_read_while_others_were_there(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.mark_seen("alpha")
    store.add_message("owner", "good morning, what is new?")
    store.add_agent("site")
    store.mark_seen("site")
    hub.take_new("alpha")
    hub.answer("alpha", "All is done.", 0)
    assert store.owed_to_owner() == {}


@pytest.mark.parametrize("by_app", [True, False])
def test_only_the_apps_hub_keeps_the_link_to_muse_and_ends_it_properly(tmp_path, by_app):
    run = '''
import agent_chat.hub
class Link(agent_chat.hub.MuseLink):
    def keep_connected(self): print("kept", flush=True)
    async def stop(self, longest=9): print("stopped", flush=True)
agent_chat.hub.MuseLink = Link
from agent_chat.cli import main; main()'''
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    (tmp_path / "config.toml").write_text(f"port = {port}\n")
    with subprocess.Popen([sys.executable, "-c", run, "--home", tmp_path, "serve", *["--stop-on-eof"] * by_app],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) as hub:
        for _ in range(100):
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.1)
        time.sleep(0.5)
        if by_app:
            hub.stdin.close()
        else:
            hub.terminate()
        assert set(hub.stdout.read().split()) == ({"kept", "stopped"} if by_app else {"stopped"})


def test_agents_that_wait_for_muse_hear_that_it_was_disconnected(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    read = store.add_message("alpha", "@muse draw a cat")["id"]
    command(hub, "chat.read")
    store.add_message("owner", "muse, and a dog")
    asyncio.run(hub.disconnect_muse())
    note = last(store)
    assert (note["text"], note["reply_to"], note["answers"]) == (GONE.format("muse"), read, ["alpha"])
    assert store.read_messages(2)[0]["sender"] == "owner"
    result = hub.answer("alpha", "@muse are you there?", 0)
    assert result["not_listening"] == ["muse"] and "How to Use" in result["note"]


def test_what_a_removed_session_had_read_does_not_call_muse(store, muse_hub):
    hub = muse_hub
    store.add_message("owner", "fix the build")
    store.mark_read("alpha")
    store.remove_agent("alpha")
    assert hub.wake_due() is None
    after = store.add_message("owner", "is anyone there?")["id"]
    assert woken_for(hub) == (after, "new")


def test_the_owners_answer_to_muse_calls_it_though_sessions_are_there(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.mark_seen("alpha")
    asked = store.add_message("owner", "muse, draw a logo")["id"]
    command(hub, "chat.read")
    command(hub, "chat.post", text="Which color?", reply_to=asked)
    hub.muse_at = time.monotonic() - 400
    blue = store.add_message("owner", "blue")["id"]
    store.mark_read("alpha")
    assert hub.agents()[1]["waits"] == blue and woken_for(hub) == (blue, "new")
    [msg] = command(hub, "chat.read")["messages"]
    assert msg["expects_your_reply"] and hub.agents()[1]["waits"] is None and hub.agents()[1]["owes"] == [blue]
    # What follows something that was no question is for the sessions again.
    command(hub, "chat.post", text="Here it is", reply_to=blue)
    hub.muse_at = time.monotonic() - 400
    store.add_message("owner", "put it on the page")
    assert hub.wake_due() is None


def test_the_app_sees_what_each_agent_still_has_to_answer_the_owner(store, muse_hub):
    hub = muse_hub
    owes = lambda: [a["owes"] for a in hub.agents()]
    fix = store.add_message("owner", "@alpha fix the build")["id"]
    assert owes() == [[], []]
    store.add_message("muse", "@alpha which color?")
    hub.take_new("alpha")
    # What another agent asked is not listed.
    assert owes() == [[fix], []]
    test = store.add_message("owner", "@alpha and run the tests")["id"]
    hub.take_new("alpha")
    assert owes() == [[fix, test], []]
    hub.answer("alpha", "Both are done", test)
    assert owes() == [[], []]


def test_a_session_that_is_alone_gets_what_was_for_everyone_once_more(store, muse_hub):
    hub = muse_hub
    store.add_message("owner", "fix the build")
    hub.take_new("alpha")
    read_minutes_ago(store, "alpha")
    [msg] = hub.take_new("alpha")
    assert msg["again"] and msg["text"] == "fix the build"
    # With another session there, that one may have it.
    store.add_agent("beta")
    store.mark_seen("beta")
    hub.answer("alpha", "Fixed", 0)
    store.add_message("owner", "and commit it")
    hub.take_new("alpha")
    read_minutes_ago(store, "alpha")
    assert hub.take_new("alpha") == []


def test_a_look_brings_what_fits_and_first_what_is_for_the_agent(store, muse_hub):
    hub = muse_hub
    asked = store.add_message("owner", "muse, draw a cat")["id"]
    for _ in range(30):
        store.add_message("alpha", "\uac00" * 3000)
    for msgs in (command(hub, "chat.read")["messages"], command(hub, "chat.history", limit=200)["messages"]):
        # Muse's side takes 256 KB.
        assert 230_000 < len(json.dumps(msgs)) < 250_000 and msgs[-1]["id"] == store.cursor("muse")
        ids = [m["id"] for m in msgs if m["id"] > asked]
        assert ids == list(range(ids[0], ids[-1] + 1))
        store.db.execute("delete from requests")
    store.db.execute("update agents set cursor = 0")
    first, second = command(hub, "chat.read")["messages"][:2]
    assert "call chat.history" in first["text"] and second["id"] == asked


def test_silence_matters_where_somebody_waits(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    question = store.add_message("muse", "@alpha which color do you like?")["id"]
    blue = store.add_message("alpha", "blue", question)
    # Nobody asked for anything, so Muse may leave it at that.
    assert call_muse(hub)
    command(hub, "chat.read")
    end_turn(hub, "")
    hub.tell_who_waits()
    assert last(store) == blue and hub.wake_due() is None
    # Behind this answer waits the logo.
    logo = store.add_message("alpha", "@muse draw a logo")["id"]
    call_muse(hub)
    command(hub, "chat.read")
    question = command(hub, "chat.post", text="@alpha which color?", reply_to=logo)["id"]
    end_turn(hub, "")
    red = store.add_message("alpha", "red", question)["id"]
    for kind in ("new", "again"):
        hub.tell_who_waits()
        assert last(store)["id"] == red and call_muse(hub)["call"] == (red, kind)
        command(hub, "chat.read")
        end_turn(hub, "")
    for _ in range(2):
        hub.tell_who_waits()
        assert (last(store)["text"], last(store)["reply_to"], last(store)["answers"]) == (SILENT, logo, ["alpha"])
    assert hub.wake_due() is None and len(store.read_messages(50)) == 6


def test_what_muse_learns_elsewhere_is_done_with_its_answer(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.add_agent("site")
    asked = store.add_message("alpha", "@muse draw the logo of site")["id"]
    call_muse(hub)
    command(hub, "chat.read")
    question = command(hub, "chat.post", text="@site which color is yours?", reply_to=asked)["id"]
    end_turn(hub, "")
    red = store.add_message("site", "red", question)["id"]
    assert call_muse(hub)["call"] == (red, "new")
    command(hub, "chat.read")
    command(hub, "chat.post", text="Here is the logo", reply_to=asked)
    end_turn(hub, "")
    assert last(store)["answers"] == ["alpha"] and hub.wake_due() is None


def test_muse_that_does_not_come_is_away_after_three_minutes(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    asked = store.add_message("alpha", "@muse draw a cat")["id"]
    # Its turn could not be followed.
    hub.woken = hub.wake_due()
    hub.woken["at"] -= 179
    hub.tell_who_waits()
    assert last(store)["id"] == asked
    hub.woken["at"] -= 2
    hub.tell_who_waits()
    assert (last(store)["text"], last(store)["reply_to"]) == (NOT_COMING, asked)
    # It reads the message after all, and leaves it at that: nothing is said twice about one message.
    command(hub, "chat.read")
    hub.woken["at"] = hub.muse_at = time.monotonic() - 1000
    hub.woken["at"] -= 1
    hub.tell_who_waits()
    assert last(store)["text"] == NOT_COMING and len(store.read_messages(9)) == 2


def test_a_remark_that_calls_nobody_is_pointed_out(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    logo = hub.answer("muse", "@alpha here is the logo", hub.answer("alpha", "@muse draw a logo", 0)["id"])["id"]
    assert "write @muse" in hub.answer("alpha", "good, but smaller", logo)["note"]
    for text in ("@owner the logo is there", "@muse smaller, please"):
        assert "note" not in hub.answer("alpha", text, logo)
    assert "note" not in hub.answer("alpha", "done", store.add_message("owner", "a logo, please")["id"])


def test_sessions_get_a_moment_to_call_again_before_they_count_as_gone(store, muse_hub, monkeypatch):
    hub, hub.link, clock = muse_hub, FakeLink(), [1000.0]
    monkeypatch.setattr("agent_chat.hub.SETTLING", 15)
    monkeypatch.setattr("agent_chat.hub.time", type("Clock", (), {
        "monotonic": staticmethod(time.monotonic), "time": staticmethod(lambda: clock[0])}))
    told = []
    monkeypatch.setattr(hub, "tell_who_waits", lambda: told.append(clock[0]))

    async def nap(seconds):
        # The Mac sleeps for an hour after 20 seconds.
        clock[0] += 3600 if clock[0] == 1020 else 5
        hub.stopping = clock[0] > 4640

    monkeypatch.setattr("agent_chat.hub.asyncio.sleep", nap)
    asyncio.run(hub.keep_muse())
    assert told == [1015, 1020, 4635, 4640]


def test_one_line_tells_all_that_an_agent_waits_for(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.add_message("alpha", "@muse draw a cat")
    dog = store.add_message("alpha", "@muse and a dog")["id"]
    for _ in range(2):
        call_muse(hub)
        command(hub, "chat.read")
        end_turn(hub, "")
    # Muse shows itself only when it is called, which says nothing about its leaving.
    leave(store, "muse")
    for _ in range(3):
        hub.tell_who_waits()
    [_, _, note] = store.read_messages(9)
    assert (note["text"], note["reply_to"]) == (SILENT, dog)
    # That is over: what Muse says next only in its side chat answers the next one that asked.
    asked = store.add_message("owner", "muse, are you there?")["id"]
    call_muse(hub)
    command(hub, "chat.read")
    end_turn(hub, "I am.")
    assert (last(store)["text"], last(store)["reply_to"]) == ("I am.", asked)


def test_muse_gets_fewer_messages_that_are_not_for_it(store, muse_hub):
    hub = muse_hub
    store.add_agent("beta")
    for i in range(30):
        store.add_message("alpha", f"note {i}")
    asked = store.add_message("alpha", "@muse and @beta, look")["id"]
    assert len(hub.take_new("beta")) == 31
    msgs = hub.take_new("muse")
    assert len(msgs) == 21 and msgs[0]["text"].startswith("11 older messages") and msgs[-1]["id"] == asked


def test_why_muse_cannot_be_reached(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    hub.link.connected = False
    hub.linked_at -= 61
    assert "Check the internet" in hub.answer("alpha", "@muse hello?", 0)["note"]
    hub.link.asleep = True
    assert "Open the Muse app once" in hub.answer("alpha", "@muse hello?", 0)["note"]
    # Someone else hears a message for everyone.
    store.add_agent("beta")
    store.mark_seen("beta")
    assert "not_listening" not in hub.answer("alpha", "@all hello?", 0)
    leave(store, "beta")
    assert hub.answer("alpha", "@all hello?", 0)["not_listening"] == ["muse", "beta"]


def test_the_page_has_the_lines_of_the_hub_in_korean(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    page = (Path(__file__).parents[1] / "src/agent_chat/static/index.html").read_text()
    hub.link.connected = False
    hub.linked_at -= 61
    lines = [SILENT, NOT_COMING, hub.agents()[1]["note"]]
    hub.link.asleep = True
    lines.append(hub.agents()[1]["note"])
    hub.link.is_paired = lambda: False
    lines.append(hub.agents()[1]["note"])
    assert len(set(lines)) == 5 and all(f'"{line}": "' in page for line in lines)
    assert GONE.format(r"(\S+)").replace(".", r"\.") in page


def test_only_the_apps_own_page_gets_in_when_the_app_gives_a_key(monkeypatch, store, start_hub):
    monkeypatch.setenv("AGENT_CHAT_KEY", "s3cret")
    port = start_hub()
    with httpx2.Client(base_url=f"http://127.0.0.1:{port}") as web:
        for cookies in ({}, {"agent-chat": "guess"}, {"agent-chat": "s3cret\u00e9"}):
            headers = {"Cookie": "; ".join(f"{k}={v}" for k, v in cookies.items()).encode("latin-1")} if cookies else {}
            for path in ("/", "/api/chat", "/api/agents", "/api/events", "/api/muse"):
                refused = web.get(path, headers=headers)
                assert refused.status_code == 403 and refused.headers["X-Agent-Chat"] == str(os.getpid()), path
            assert web.post("/api/chat", json={"text": "I am the owner"}, headers=headers).status_code == 403
        own = {"Cookie": "agent-chat=s3cret"}
        assert web.get("/", headers=own).status_code == 200
        assert web.get("/api/agents", headers=own).json() == []
        assert web.get("/api/agents", headers=own | {"Origin": "http://localhost:3000"}).status_code == 403
        assert web.post("/api/chat", json={"text": "hello"}, headers=own).status_code == 200
    # Agents come with their own key, not the app's; and what the hub starts does not get it.
    [counts] = asyncio.run(call_tool(f"http://127.0.0.1:{port}/mcp", store.add_agent("alpha"), "check_messages"))
    assert counts["new_messages"] == 0 and "AGENT_CHAT_KEY" not in os.environ


def test_one_hub_serves_a_home(monkeypatch, tmp_path):
    monkeypatch.setattr(agent_chat.hub, "PATIENCE", 1)
    lock = lock_home(tmp_path)
    with pytest.raises(ValueError, match="Agent Chat is already running"):
        lock_home(tmp_path)
    lock.close()
    lock_home(tmp_path).close()


def test_a_hub_that_cannot_start_says_why_in_its_last_line(tmp_path):
    lock = lock_home(tmp_path)
    run = "import agent_chat.hub; agent_chat.hub.PATIENCE = 1; from agent_chat.cli import main; main()"
    with subprocess.Popen([sys.executable, "-c", run, "--home", tmp_path, "serve", "--stop-on-eof"],
                          stdin=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as hub:
        assert hub.stderr.read() == "error: Agent Chat is already running.\n" and hub.wait() == 1
    lock.close()


def test_the_chat_moves_when_another_program_keeps_its_port(monkeypatch, tmp_path):
    monkeypatch.setattr(agent_chat.hub, "PATIENCE", 2)
    config = tmp_path / "config.toml"
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        taken = other.getsockname()[1]
        config.write_text(f"# mine\nport = {taken}  # the chat\nmax_agent_turns = 3")
        port = free_port(tmp_path, taken)
    saved = f"# mine\nmax_agent_turns = 3\nport = {port}\n"
    assert port != taken and read_config(tmp_path) == {"port": port} and config.read_text() == saved
    assert free_port(tmp_path, port) == port and config.read_text() == saved
