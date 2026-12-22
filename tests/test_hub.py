import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta

import httpx2
import pytest

from agent_chat.hub import Hub
from agent_chat.session import call_tool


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
        # Agents talk freely: nothing pauses the chat but the owner.
        [sent] = await call_tool(mcp, alpha, "reply", {"text": "more"})
        assert sent["posted"]
        await call_tool(mcp, beta, "get_new_messages")

    asyncio.run(run())
    with httpx2.Client(base_url=url) as web:
        assert not web.get("/api/chat").json()["paused"]
        assert web.get("/api/chat", headers={"Origin": "http://localhost:3000"}).status_code == 403
        assert web.post("/api/chat", content='{"text": "x"}').status_code == 415
        assert web.post("/api/chat", json=[1]).status_code == 400
        assert web.get("/api/chat", headers={"X-Forwarded-For": "1.2.3.4"}).status_code == 403
        # A name that is no agent (a typo, or code like @dataclass) does not stop the message reaching everyone.
        assert web.post("/api/chat", json={"text": "Continue, see @dataclass."},
                        headers={"Origin": f"http://127.0.0.1:{port}"}).status_code == 200
        chat = web.get("/api/chat").json()
        assert [a["name"] for a in chat["agents"]] == ["alpha", "beta"] and not chat["paused"]
        # An agent that replied stays working until it polls again: a reply may be just "on it".
        assert [a["state"] for a in chat["agents"]] == ["listening", "working"]
        for key in (alpha, beta):
            asyncio.run(call_tool(mcp, key, "check_messages"))
        assert [a["state"] for a in web.get("/api/chat").json()["agents"]] == ["listening", "listening"]
        origin = {"Origin": f"http://127.0.0.1:{port}"}
        assert web.post("/api/pause", json={}, headers=origin).status_code == 200
        assert web.get("/api/chat").json()["paused"]
        assert asyncio.run(call_tool(mcp, beta, "get_new_messages")) == []
        web.post("/api/chat", json={"text": "go on"}, headers=origin)
        assert not web.get("/api/chat").json()["paused"]
    msgs = asyncio.run(call_tool(mcp, alpha, "get_new_messages"))
    assert [(m["sender"], m["expects_your_reply"]) for m in msgs] == [("beta", True), ("owner", True), ("owner", True)]
    # alpha took requests and has not answered yet; beta answered its one.
    assert [a["state"] for a in store.list_agents()] == ["working", "listening"]


def test_muse_setup_starts_with_installing_tailscale(start_hub, monkeypatch):
    from agent_chat import hub

    monkeypatch.setattr(hub, "find_tailscale", lambda: None)
    port = start_hub()
    assert httpx2.get(f"http://127.0.0.1:{port}/api/muse").json() == {"step": "install", "install": None}


def test_public_path_needs_a_key(store, start_hub):
    key = store.add_agent("alpha")
    mcp = f"http://127.0.0.1:{start_hub()}/mcp"
    listing = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    assert httpx2.post(mcp, json=listing).status_code == 401
    assert httpx2.get(mcp).status_code == 401
    assert httpx2.get(mcp, headers={"Authorization": f"bearer {key}"}).status_code == 405


def test_continue_resumes_without_asking_anyone(store, start_hub):
    alpha = store.add_agent("alpha")
    port = start_hub()
    url, mcp = f"http://127.0.0.1:{port}", f"http://127.0.0.1:{port}/mcp"
    origin = {"Origin": url}

    async def run():
        httpx2.post(url + "/api/pause", json={}, headers=origin)
        [kept] = await call_tool(mcp, alpha, "reply", {"text": "first while paused"})
        assert kept["kept"] and not kept["posted"]
        await call_tool(mcp, alpha, "reply", {"text": "result made while paused"})
        httpx2.post(url + "/api/resume", json={}, headers=origin)
        # Kept messages are posted on Continue, each on its own, so the work is not lost.
        assert [m["text"] for m in store.read_messages(2)] == ["first while paused", "result made while paused"]
        [sent] = await call_tool(mcp, alpha, "reply", {"text": "three"})
        assert sent["posted"]
        # Continue posted nothing, so nobody is asked to reply and nobody shows as working.
        assert await call_tool(mcp, alpha, "get_new_messages") == []
        assert store.list_agents()[0]["state"] == "listening"
        httpx2.post(url + "/api/chat", json={"text": "@alpha go"}, headers=origin)
        await call_tool(mcp, alpha, "get_new_messages")
        assert store.list_agents()[0]["state"] == "working"
        # Going back to waiting means the work is done.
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


def test_inbox_after_a_long_absence_brings_the_latest(store, start_hub):
    alpha = store.add_agent("alpha")
    for i in range(60):
        store.add_message("owner", f"note {i}")
    port = start_hub()
    msgs = asyncio.run(call_tool(f"http://127.0.0.1:{port}/mcp", alpha, "get_new_messages"))
    assert msgs[0]["text"].startswith("10 older messages were skipped")
    assert [m["text"] for m in msgs[1:]] == [f"note {i}" for i in range(10, 60)]


def test_a_running_hub_keeps_muses_public_address(store, tmp_path, monkeypatch, start_hub):
    hub = Hub({"port": 18001}, store, tmp_path)
    calls = []
    monkeypatch.setattr(hub, "set_funnel", lambda on: calls.append(on))
    # Another running Agent Chat keeps the address.
    other = start_hub()
    monkeypatch.setattr(hub, "funnel_target", lambda: f"http://127.0.0.1:{other}/mcp")
    hub.claim_funnel()
    assert calls == [] and str(other) in hub.funnel_error
    hub.funnel_off_if_mine()
    assert calls == []
    # Any other program on a port does not: the address is taken back, so it is never published.
    with socket.socket() as stranger:
        stranger.bind(("127.0.0.1", 0))
        stranger.listen()
        monkeypatch.setattr(hub, "funnel_target", lambda: f"http://127.0.0.1:{stranger.getsockname()[1]}/mcp")
        hub.claim_funnel()
    assert calls == [True] and hub.funnel_error == ""
    monkeypatch.setattr(hub, "funnel_target", lambda: "http://127.0.0.1:18001/mcp")
    hub.funnel_off_if_mine()
    assert calls == [True, False]


def test_waiting_answers_as_soon_as_a_message_is_for_you(store, start_hub):
    alpha, beta = store.add_agent("alpha"), store.add_agent("beta")
    mcp = f"http://127.0.0.1:{start_hub()}/mcp"

    async def run():
        # With nothing for it, the wait ends at the timeout.
        started = time.monotonic()
        assert await call_tool(mcp, beta, "wait_for_messages", {"timeout": 1}) == [{"new_messages": 0, "expecting_your_reply": 0}]
        assert time.monotonic() - started >= 1
        # A message that does not mention beta keeps it waiting; one that does ends the wait at once.
        waiting = asyncio.create_task(call_tool(mcp, beta, "wait_for_messages", {"timeout": 4}))
        await asyncio.sleep(0.5)
        await call_tool(mcp, alpha, "reply", {"text": "a note for nobody"})
        await asyncio.sleep(0.8)
        assert not waiting.done()
        started = time.monotonic()
        await call_tool(mcp, alpha, "reply", {"text": "@beta your turn"})
        assert await waiting == [{"new_messages": 2, "expecting_your_reply": 1}]
        assert time.monotonic() - started < 1.5

    asyncio.run(run())


def test_a_mention_left_unanswered_comes_once_more(store, start_hub):
    alpha, muse = store.add_agent("alpha"), store.add_agent("muse")
    store.set_aliases("muse", ["뮤즈", "뮤봉식"])
    mcp = f"http://127.0.0.1:{start_hub()}/mcp"

    def two_minutes_ago():
        # Muse read its inbox six minutes ago.
        at = (datetime.now(UTC) - timedelta(minutes=6)).isoformat(timespec="seconds")
        store.db.execute("update meta set value = ? where key = 'read_at:muse'", (at,))

    async def run():
        await call_tool(mcp, alpha, "reply", {"text": "@muse hello"})
        [msg] = await call_tool(mcp, muse, "get_new_messages")
        # Muse's run stopped before replying; a minute later its next run is told again, once.
        two_minutes_ago()
        assert await call_tool(mcp, muse, "check_messages") == [{"new_messages": 1, "expecting_your_reply": 1}]
        [again] = await call_tool(mcp, muse, "get_new_messages")
        assert again["id"] == msg["id"] and again["again"]
        assert await call_tool(mcp, muse, "check_messages") == [{"new_messages": 0, "expecting_your_reply": 0}]
        # A message that did not name muse is not sent again.
        await call_tool(mcp, alpha, "reply", {"text": "a note"})
        await call_tool(mcp, muse, "get_new_messages")
        two_minutes_ago()
        assert (await call_tool(mcp, muse, "check_messages"))[0]["expecting_your_reply"] == 0

    asyncio.run(run())


def test_names_an_agent_answers_to(store, start_hub):
    alpha, muse = store.add_agent("alpha"), store.add_agent("muse")
    store.set_aliases("muse", ["뮤즈", "뮤봉식"])
    mcp = f"http://127.0.0.1:{start_hub()}/mcp"

    async def run():
        # Agents cannot set nicknames: an ordinary word would take the owner's messages meant for everyone.
        with pytest.raises(Exception):
            await call_tool(mcp, muse, "set_my_names", {"names": ["해줘"]})
        # The owner may use a nickname, with a particle attached; a word that only starts the same does not count.
        for text in ("뮤즈야 이거 봐", "그건 뮤봉식한테 물어봐", "@뮤즈 확인", "> @alpha said so\n@muse check", "뮤지컬 보러 갈래 @alpha"):
            store.add_message("owner", text)
        # Agents write @name; a nickname in passing, or a name in code or a quote, wakes nobody.
        for text in ("뮤즈가 만든 그림 좋다", "see `@muse` in the log", "```\n@muse\n```", "> @muse said hi"):
            await call_tool(mcp, alpha, "reply", {"text": text})
        msgs = await call_tool(mcp, muse, "get_new_messages")
        assert [m["expects_your_reply"] for m in msgs] == [True, True, True, True, False, False, False, False, False]
        # A typo reaches nobody, and the sender hears so at once.
        [sent] = await call_tool(mcp, alpha, "reply", {"text": "@muze are you there?"})
        assert "@muze" in sent["note"]

    asyncio.run(run())


def test_sender_hears_at_once_that_nobody_listens_and_context_comes_on_request(store, start_hub):
    alpha, beta, muse = store.add_agent("alpha"), store.add_agent("beta"), store.add_agent("muse")
    mcp = f"http://127.0.0.1:{start_hub()}/mcp"

    async def run():
        await call_tool(mcp, beta, "check_messages")
        [sent] = await call_tool(mcp, alpha, "reply", {"text": "@beta and @muse, look"})
        # beta just called the hub; muse never did, so the sender knows not to wait for it.
        assert sent["posted"] and sent["not_listening"] == ["muse"]
        await call_tool(mcp, beta, "reply", {"text": "first"})
        await call_tool(mcp, muse, "get_new_messages")
        await call_tool(mcp, alpha, "reply", {"text": "@muse second"})
        # Muse keeps no memory between runs, so it asks for what came before along with the new message.
        msgs = await call_tool(mcp, muse, "get_new_messages", {"context": 2})
        assert [(m["text"], bool(m.get("earlier")), m["expects_your_reply"]) for m in msgs] == [
            ("@beta and @muse, look", True, False), ("first", True, False), ("@muse second", False, True)]

    asyncio.run(run())


def test_a_paused_answer_still_goes_to_the_one_that_asked(store, start_hub):
    web, muse = store.add_agent("web"), store.add_agent("muse")
    store.add_agent("api")
    port = start_hub()
    url, mcp = f"http://127.0.0.1:{port}", f"http://127.0.0.1:{port}/mcp"

    async def run():
        [sent] = await call_tool(mcp, web, "reply", {"text": "@muse draw a logo"})
        store.add_message("api", "@muse draw a banner")
        store.hold(True)
        await call_tool(mcp, muse, "reply", {"text": "Logo", "reply_to": sent["message"]["id"]})
        httpx2.post(url + "/api/resume", json={}, headers={"Origin": url})
        logo = store.read_messages(1)[0]
        assert store.answers("web", logo) and not store.answers("api", logo)
        # An id that is not in the chat counts as none.
        [sent] = await call_tool(mcp, muse, "reply", {"text": "Banner", "reply_to": 999})
        assert sent["message"]["reply_to"] is None

    asyncio.run(run())


def serve(home, port, tmp_path):
    """The real command, with a fake tailscale that logs its calls and says the address points to this port."""
    fake = tmp_path / "bin" / "tailscale"
    fake.parent.mkdir(exist_ok=True)
    status = json.dumps({"Web": {"x:443": {"Handlers": {"/mcp": {"Proxy": f"http://127.0.0.1:{port}/mcp"}}}}})
    fake.write_text(f"#!/bin/sh\necho \"$@\" >> '{tmp_path}/calls'\n[ \"$2\" = status ] && echo '{status}'\nexit 0\n")
    fake.chmod(0o755)
    (home / "config.toml").write_text(f"port = {port}\n")
    return subprocess.Popen([sys.executable, "-c", "from agent_chat.cli import main; main()", "--home", str(home), "serve"],
                            env={**os.environ, "PATH": f"{fake.parent}:{os.environ['PATH']}"},
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def test_a_second_hub_leaves_muses_address_of_the_first_alone(store, start_hub, tmp_path):
    store.add_agent("muse")
    second = serve(tmp_path, start_hub(), tmp_path)
    assert "address already in use" in second.communicate(timeout=30)[0]
    assert not (tmp_path / "calls").exists()


def test_the_hub_stops_cleanly_while_agents_wait_and_the_app_listens(store, tmp_path):
    muse = store.add_agent("muse")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    hub = serve(tmp_path, port, tmp_path)
    url = f"http://127.0.0.1:{port}"

    async def run():
        async with httpx2.AsyncClient() as http:
            for _ in range(100):
                try:
                    await http.get(url + "/api/agents")
                    break
                except httpx2.TransportError:
                    await asyncio.sleep(0.1)
            # A plain request: the MCP client would call the stopped hub once more after its answer.
            waiting = asyncio.create_task(http.post(url + "/mcp", timeout=20, headers={
                "Authorization": f"Bearer {muse}", "Accept": "application/json, text/event-stream"}, json={
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "wait_for_messages", "arguments": {"timeout": 50}}}))
            async with http.stream("GET", url + "/api/events", timeout=20) as events:
                await asyncio.sleep(1)
                hub.terminate()
                async for _ in events.aiter_bytes():
                    pass
            [content] = (await waiting).json()["result"]["content"]
            assert json.loads(content["text"]) == {"new_messages": 0, "expecting_your_reply": 0}

    try:
        asyncio.run(run())
        out = hub.communicate(timeout=20)[0]
    finally:
        hub.kill()
    assert "Traceback" not in out and "CancelledError" not in out
    # Its own public address goes off with it.
    assert "funnel --set-path /mcp off" in (tmp_path / "calls").read_text()


@pytest.fixture
def muse_hub(store, tmp_path):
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


def test_a_pause_does_not_swallow_a_call(store, muse_hub):
    hub = muse_hub
    store.add_message("alpha", "@muse draw a cat")
    hub.woken = hub.wake_due()
    store.hold(True)
    # Muse comes, gets nothing and leaves.
    hub.muse_at = hub.woken["at"] + 0.001
    hub.end_pause()
    hub.muse_at -= 60
    assert hub.wake_due()


def test_muse_is_not_woken_while_it_is_there(store, muse_hub):
    hub = muse_hub
    store.add_message("alpha", "@muse draw a cat")
    hub.muse_waits = 1
    assert hub.wake_due() is None
    hub.muse_waits = 0
    # Between two calls of one turn.
    hub.muse_at = time.monotonic() - 5
    assert hub.wake_due() is None
    # It took a request and is drawing.
    hub.muse_at = time.monotonic() - 60
    store.set_working("muse", True)
    assert hub.wake_due() is None
    # Once it has answered, the next message wakes it at once.
    store.add_message("muse", "here is the cat")
    assert hub.wake_due()
    store.hold(True)
    assert hub.wake_due() is None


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
    store.mark_read("muse")
    assert hub.wake_due() is None
    store.db.execute("update meta set value = ? where key = 'read_at:muse'",
                     ((datetime.now(UTC) - timedelta(minutes=6)).isoformat(timespec="seconds"),))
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


def test_a_reply_tells_what_came_meanwhile(store, start_hub):
    alpha, muse = store.add_agent("alpha"), store.add_agent("muse")
    mcp = f"http://127.0.0.1:{start_hub()}/mcp"

    async def run():
        [sent] = await call_tool(mcp, alpha, "reply", {"text": "@muse draw a cat"})
        assert sent["not_listening"] == ["muse"] and sent["waiting_for_you"] == 0
        await call_tool(mcp, muse, "get_new_messages")
        await call_tool(mcp, alpha, "reply", {"text": "@muse and a dog"})
        [sent] = await call_tool(mcp, muse, "reply", {"text": "done", "reply_to": 1})
        assert sent["waiting_for_you"] == 1
    asyncio.run(run())


def test_a_wake_that_fails_is_tried_again_and_none_goes_out_without_an_address(store, muse_hub, monkeypatch):
    hub, results, tried = muse_hub, [False, True], []

    class FakeWaker:
        keep_connected = staticmethod(lambda wanted: None)
        is_connected = staticmethod(lambda: True)

        async def wake(self):
            tried.append(hub.funnel_error)
            return results.pop(0)

    clock, passes = [1000.0], []
    monkeypatch.setattr("agent_chat.hub.time", type("Clock", (), {"monotonic": staticmethod(lambda: clock[0])}))

    async def nap(seconds):
        # Each pass of the loop is 20 seconds here; the address comes up after two.
        clock[0] += 20
        passes.append(len(tried))
        hub.funnel_error = "" if len(passes) >= 2 else "Tailscale: down"
        hub.stopping = len(passes) == 8

    hub.waker = FakeWaker()
    hub.funnel_error = "Tailscale: down"
    monkeypatch.setattr("agent_chat.hub.asyncio.sleep", nap)
    call = store.add_message("alpha", "@muse draw a cat")["id"]
    asyncio.run(hub.keep_waking())
    assert tried == ["", ""] and passes == [0, 0, 1, 1, 2, 2, 2, 2]
    assert hub.woken["call"] == (call, "new")

    # Refused again and again, everyone is told that Muse does not come.
    hub.woken, hub.stopping = None, False
    results.extend([False] * 9)
    passes.clear()
    asyncio.run(hub.keep_waking())
    assert hub.refused >= 3 and hub.muse_stays_away()
    muse = hub.agents()[1]
    assert muse["state"] == "away" and not muse["wakes"]


def test_muse_is_not_shown_working_once_it_has_answered(store, muse_hub):
    hub = muse_hub

    def state():
        return hub.agents()[1]["state"]

    store.add_message("alpha", "@muse draw a cat")
    store.mark_read("muse")
    store.set_working("muse", True)
    hub.muse_at = time.monotonic() - 100
    assert state() == "working"
    store.add_message("muse", "here is the cat")
    assert state() == "away"
    # Between "on it" and its next step it still counts as working.
    hub.muse_at = time.monotonic() - 5
    assert state() == "working"
    # Woken twice for the next message, it did not come.
    hub.muse_at = time.monotonic() - 1000
    hub.woken = {"call": (9, "new"), "at": time.monotonic() - 200, "tries": 2}
    store.set_working("muse", False)
    store.set_working("muse", True)
    assert state() == "away"


def test_a_pause_that_ends_during_a_wake_lets_the_call_go_out_again(store, muse_hub, monkeypatch):
    hub, tried = muse_hub, []

    class FakeWaker:
        keep_connected = staticmethod(lambda wanted: None)
        is_connected = staticmethod(lambda: True)

        async def wake(self):
            tried.append(1)
            if len(tried) == 1:
                store.hold(True)
                hub.end_pause()
            return True

    async def nap(seconds):
        hub.stopping = len(tried) >= 2

    hub.waker, hub.funnel_error = FakeWaker(), ""
    monkeypatch.setattr("agent_chat.hub.asyncio.sleep", nap)
    store.add_message("alpha", "@muse draw a cat")
    asyncio.run(hub.keep_waking())
    assert len(tried) == 2 and hub.woken["tries"] == 1
