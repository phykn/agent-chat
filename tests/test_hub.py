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


def test_muses_hook_learns_only_whether_to_wake_muse(store, start_hub):
    alpha, muse = store.add_agent("alpha"), store.add_agent("muse")
    port = start_hub()
    mcp = f"http://127.0.0.1:{port}/mcp"
    address = f"{mcp}/check/{store.check_token('muse')}"

    def check():
        res = httpx2.get(address, headers={"X-Forwarded-For": "1.2.3.4"})
        assert res.status_code == 200
        return res.text

    def state():
        return {a["name"]: a["state"] for a in httpx2.get(f"http://127.0.0.1:{port}/api/agents").json()}["muse"]

    assert httpx2.get(f"{mcp}/check/wrong").status_code == httpx2.get(f"{mcp}/check/").status_code == 404
    assert httpx2.get(f"{mcp}/check/%C3%A9").status_code == httpx2.post(address).status_code == 404
    assert state() == "away"
    # Asking is no reading, but it shows that Muse can be reached.
    assert check() == "0" and state() == "listening"

    asyncio.run(call_tool(mcp, alpha, "reply", {"text": "a note for nobody"}))
    assert check() == "0"
    [sent] = asyncio.run(call_tool(mcp, alpha, "reply", {"text": "@muse draw a cat"}))
    assert "not_listening" not in sent
    first = check()
    assert first.startswith(f"{sent['message']['id']}.") and check() == first
    # Still unread ten minutes later, it wakes Muse once more.
    store.db.execute("update messages set at = ?", ((datetime.now(UTC) - timedelta(minutes=11)).isoformat(),))
    store.db.execute("update agents set cursor = 1 where name = 'muse'")
    assert check() == f"{sent['message']['id']}.1"

    store.hold(True)
    assert check() == "0"
    store.hold(False)
    asyncio.run(call_tool(mcp, muse, "get_new_messages"))
    asyncio.run(call_tool(mcp, muse, "reply", {"text": "done @alpha"}))
    assert check() == "0"

    # A new key closes the old address.
    store.renew_key("muse")
    assert httpx2.get(address).status_code == 404
