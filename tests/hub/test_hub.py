"""The hub: who gets in, and what the app and its page get."""
import asyncio
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx2
import pytest
from helpers import FakeLink, command, leave
from version1 import call_tool

import agent_chat.agents.guests.pickle
import agent_chat.chat.lines
import agent_chat.hub
import agent_chat.remote.cloudflare
import agent_chat.remote.phone
import agent_chat.remote.relay
import agent_chat.server.page
import agent_chat.server.run
from agent_chat.chat.clock import ago
from agent_chat.chat.lines import COME_BACK, GONE, SENT_OUT, SILENT
from agent_chat.hub import Hub
from agent_chat.server.config import read_config
from agent_chat.server.run import free_port, lock_home
from agent_chat.store import Store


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
    # beta gave alpha what it had asked for, though it did not say which message that answers.
    assert [(m["sender"], m["expects_your_reply"]) for m in msgs] == [("beta", False), ("owner", True), ("owner", True)]
    assert msgs[0]["answers_you"] and msgs[0]["reply_to"] == 1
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
    said = store.add_message("alpha", "The server runs.")["id"]
    asked = store.add_message("alpha", "@beta which port?")["id"]
    for text in ("last week's order", "last week's order to @alpha"):
        store.add_message("owner", text)
    store.db.execute("update messages set at = '2026-01-01T00:00:00+00:00' where id > ?", (asked,))
    store.add_message("owner", "today's order")
    store.add_message("beta", "8000", asked)
    for i in range(60):
        store.add_message("beta", f"note {i}", said)
    port = start_hub()
    msgs = asyncio.run(call_tool(f"http://127.0.0.1:{port}/mcp", alpha, "get_new_messages"))
    assert msgs[0]["text"].startswith("11 older messages are left out here; agent-chat history shows")
    assert [m["text"] for m in msgs[1:]] == ["last week's order to @alpha", "today's order", "8000"] + [f"note {i}" for i in range(10, 60)]


def test_names_muse_answers_to(store, start_hub, muse_hub):
    alpha = store.renew_key("alpha")
    store.set_aliases("muse", ["뮤즈", "뮤봉식"])
    mcp = f"http://127.0.0.1:{start_hub()}/mcp"
    # The owner may use a nickname, to open the message or with @; a word that only starts the same does not count.
    for text in ("뮤즈야 이거 봐", "@alpha 그건 뮤봉식한테 물어봐", "@뮤즈 확인", "> @alpha said so\n@muse check", "뮤지컬 보러 갈래 @alpha"):
        store.add_message("owner", text)
    # Agents write @name; a nickname in passing, or a name in code or a quote, wakes nobody.
    for text in ("뮤즈가 만든 그림 좋다", "see `@muse` in the log", "```\n@muse\n```", "> @muse said hi"):
        store.add_message("alpha", text)
    msgs = command(muse_hub, "chat.read")["messages"]
    assert [(m["text"][:3], m["expects_your_reply"]) for m in msgs] == [("뮤즈야", True), ("@뮤즈", True), ("> @", True)]
    # A typo reaches nobody, and the sender hears so at once.
    asyncio.run(call_tool(mcp, alpha, "get_new_messages"))
    [sent] = asyncio.run(call_tool(mcp, alpha, "reply", {"text": "@muze are you there?"}))
    assert "@muze" in sent["note"]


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
    # Until its turn is over it may still be at the first one, unless it says that this is done too.
    assert f"This counts as your answer to {fix} as well." in hub.answer("alpha", "The tests pass", test)["note"]
    assert owes() == [[fix], []] and fix not in [m["id"] for m in hub.open("alpha")]
    hub.answer("alpha", "The build works again", fix)
    assert owes() == [[], []]
    both = [store.add_message("owner", f"@alpha {what}")["id"] for what in ("fix the docs", "and the logo")]
    hub.take_new("alpha")
    hub.answer("alpha", "Both are done", both[1])
    hub.session_over("alpha")
    assert owes() == [[], []]


def test_the_app_knows_when_a_session_last_did_something(store, muse_hub, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "me"))
    store.set_session("alpha", "claude", "one")
    muse_hub.post("owner", "@alpha hi")
    muse_hub.take_new("alpha")

    def heard():
        muse_hub.signs = {}
        return next(a for a in muse_hub.agents() if a["name"] == "alpha").get("heard")
    assert heard() is None
    log = tmp_path / "me/.claude/projects/-code-web/one.jsonl"
    helper = log.with_suffix("") / "subagents/agent-1.jsonl"
    helper.parent.mkdir(parents=True)
    for file, minutes in ((log, 12), (helper, 7)):
        file.write_text("{}")
        os.utime(file, (time.time() - 60 * minutes,) * 2)
        assert heard() == ago(minutes=minutes)
    # The app hears of one that goes on doing something only once.
    muse_hub.queues.add(told := asyncio.Queue())
    for minutes in (3, 2, 1, 0):
        os.utime(log, (time.time() - 60 * minutes,) * 2)
        assert heard() == "now"
        muse_hub.tell_app()
    assert told.qsize() == 1
    muse_hub.store.set_working("alpha", False)
    assert heard() is None


def test_why_muse_cannot_be_reached(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    hub.link.connected = False
    hub.linked_at -= 61
    assert "Check the internet" in hub.answer("alpha", "@muse hello?", 0)["note"]
    hub.link.asleep = True
    assert "Open the Muse app once" in hub.answer("alpha", "@muse still there?", 0)["note"]
    # Someone else hears a message for everyone.
    store.add_agent("beta")
    store.mark_seen("beta")
    assert "not_listening" not in hub.answer("alpha", "@all hello?", 0)
    leave(store, "beta")
    assert hub.answer("alpha", "@all still there?", 0)["not_listening"] == ["muse", "beta"]


def test_the_page_sees_who_works_on_what_and_who_waits_for_whom(store, tmp_path):
    hub = Hub({"port": 1}, store, tmp_path)
    for name in ("web", "novel"):
        store.add_agent(name)

    def agent(name):
        return next(a for a in hub.agents() if a["name"] == name)
    assert agent("web")["task"] is None and agent("web")["waits_for"] == []
    asked = hub.post("owner", "@web build the page " + "x" * 400)
    hub.take_new("web")
    assert agent("web")["task"] == {"id": asked["id"], "sender": "owner", "text": asked["text"][:300]}
    title = hub.post("web", "@novel which title?")
    assert agent("web")["waits_for"] == []
    hub.take_new("novel")
    assert agent("novel")["task"]["id"] == title["id"] and agent("web")["waits_for"] == ["novel"] and agent("novel")["waits_for"] == []
    # What the owner asked comes before what another agent asked at the same time.
    hub.post("owner", "@novel how far are you?")
    subtitle = hub.post("web", "@novel and the subtitle?")
    hub.take_new("novel")
    assert agent("novel")["task"]["text"] == "@novel how far are you?"
    hub.answer("novel", "Snow Letters", title["id"])
    assert agent("web")["waits_for"] == ["novel"]
    hub.answer("novel", "There is none", subtitle["id"])
    assert agent("web")["waits_for"] == []
    hub.clear()
    assert agent("web")["task"] is None and agent("novel")["task"] is None


def test_the_page_gets_what_a_message_goes_back_to(store, tmp_path):
    hub = Hub({"port": 1}, store, tmp_path)
    for name in ("web", "novel"):
        store.add_agent(name)
    asked = hub.post("owner", "@web build the page")
    question = hub.post("web", "@novel which title?")
    title = hub.post("novel", "Snow Letters", question["id"])
    done = hub.post("web", "The page is there.", asked["id"])
    seen = {m["id"]: (m["about"], m["asks"]) for m in hub.for_app([asked, question, title, done])}
    assert seen == {asked["id"]: (None, True), question["id"]: (asked["id"], True), title["id"]: (question["id"], False), done["id"]: (asked["id"], False)}


def test_the_wall_says_what_each_picture_is(store, tmp_path):
    hub = Hub({"port": 1}, store, tmp_path)
    for name in ("web", "muse"):
        store.add_agent(name)
    asked = hub.post("owner", "@web show me the page")
    page = hub.post("web", "The page, with the new header: /tmp/page.png", asked["id"])
    wish = hub.post("web", "@muse a logo with a fox, please")
    fox = hub.post("muse", "/tmp/fox.png", wish["id"])
    cat = hub.post("muse", "/tmp/cat.png /tmp/cat2.png", hub.post("owner", "@muse a cat")["id"])
    # Muse writes little more than the path, so the wish says more; a session tells itself what it shows.
    says = {fox["id"]: wish["text"], cat["id"]: "@muse a cat", page["id"]: page["text"]}
    wall = hub.wall(99, None)
    assert [p["id"] for p in wall] == [cat["id"], cat["id"], fox["id"], page["id"]] and [p["n"] for p in wall] == [0, 1, 0, 0]
    assert all(p["asked"] == says[p["id"]] for p in wall)
    # A message keeps its pictures together, also where the wall is cut.
    assert [p["id"] for p in hub.wall(1, None)] == [cat["id"], cat["id"]]
    assert [p["id"] for p in hub.wall(99, cat["id"])] == [fox["id"], page["id"]]


def test_the_page_and_its_parts(store, start_hub):
    folder = agent_chat.server.page.PAGE
    files = [file for file in folder.rglob("*.*") if file.name not in ("index.html", ".DS_Store")]
    parts = {f"page/{file.relative_to(folder)}" for file in files}
    # The phone's app finds a file by its name alone.
    assert len({file.name for file in files}) == len(files)
    with httpx2.Client(base_url=f"http://127.0.0.1:{start_hub()}") as web:
        for path in ("", *parts):
            got = web.get(f"/{path}")
            assert got.status_code == 200 and "script-src 'self'" in got.headers["content-security-policy"], path
            kinds = {"js": "text/javascript", "css": "text/css", "webp": "image/webp"}
            assert got.headers["content-type"].split(";")[0] == kinds.get(path.rpartition(".")[2], "text/html")
        assert (folder.parent / "server/page.py").exists()
        for file in ("none.js", "..%2Fserver%2Fpage.py", "../server/page.py", "shared/..%2F..%2Fserver/page.py", "%2Fetc%2Fhosts", "shared", "base.js", ""):
            assert web.get(f"/page/{file}").status_code == 404, file
    # The policy allows nothing inline, and every part that is asked for is there.
    page = (folder / "index.html").read_text()
    assert not re.search(r"<style|\sstyle=|\son\w+=|<script(?![^>]*\ssrc=)", page)
    wanted = set(re.findall(r'(?:src|href)="(page/[^"]+)"', page))
    for file in folder.rglob("*.js"):
        wanted |= {f"page/{(file.parent / name).resolve().relative_to(folder.resolve())}" for name in re.findall(r'(?:from|import)\(? ?"(\.[^"]+)"', file.read_text())}
    wanted |= {f"page/{name}" for name in re.findall(r'url\(\.\./([\w/-]+\.\w+)', "".join(file.read_text() for file in folder.glob("styles/*.css")))}
    assert wanted == parts


def test_the_page_has_the_lines_of_the_hub_in_korean(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    hub.link.connected = False
    hub.linked_at -= 61
    lines = {hub.agents()[1]["note"]}
    hub.link.asleep = True
    lines.add(hub.agents()[1]["note"])
    hub.link.is_paired = lambda: False
    lines.add(hub.agents()[1]["note"])
    assert len(lines) == 3
    lines |= set(agent_chat.chat.lines.DOES_NOT_COME.values())
    # Every sentence that one of these modules has as a constant, except those for the AIs alone, who read English: "Not posted", and what
    # one hears that the owner has sent out.
    for module in (agent_chat.hub, agent_chat.chat.lines, agent_chat.server.page, agent_chat.agents.guests.pickle, agent_chat.remote.phone, agent_chat.remote.relay, agent_chat.remote.cloudflare):
        lines |= {text for name, text in vars(module).items()
                  if name.isupper() and isinstance(text, str) and re.fullmatch(r"(?!Not posted)(?:\{\}|[A-Z]\S*)(?: \S+){3,}", text)}
    lines -= {SENT_OUT, COME_BACK}
    assert {SILENT, GONE, agent_chat.remote.cloudflare.NOT_MADE, agent_chat.server.page.NO_DISK} <= lines
    page = (Path(__file__).parents[2] / "src/agent_chat/page/shared/base.js").read_text()
    korean = dict(re.findall(r'^  "([^"]+)": "([^"]+)",$', page, re.M))
    assert not lines - korean.keys()
    assert all(("{}" in line) == ("{}" in korean[line]) for line in lines)
    # What there is to do on the Mac says so on the phone (FROM_AFAR).
    afar = set(re.findall(r'^  "([^"]+)": t\(', page, re.M))
    assert afar <= korean.keys()
    assert {line for line in lines - afar if re.search("window|Settings|Open it", line)} == {agent_chat.chat.lines.NO_FOLDER}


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
    monkeypatch.setattr(agent_chat.server.run, "PATIENCE", 1)
    lock = lock_home(tmp_path)
    with pytest.raises(ValueError, match="Agent Chat is already running"):
        lock_home(tmp_path)
    lock.close()
    lock_home(tmp_path).close()


def test_a_hub_that_cannot_start_says_why_in_its_last_line(tmp_path):
    lock = lock_home(tmp_path)
    run = "import agent_chat.server.run; agent_chat.server.run.PATIENCE = 1; from agent_chat.cli import main; main()"
    with subprocess.Popen([sys.executable, "-c", run, "--home", tmp_path, "serve", "--stop-on-eof"],
                          stdin=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as hub:
        assert hub.stderr.read() == "error: Agent Chat is already running.\n" and hub.wait() == 1
    lock.close()


def test_the_chat_moves_when_another_program_keeps_its_port(monkeypatch, tmp_path):
    monkeypatch.setattr(agent_chat.server.run, "PATIENCE", 2)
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


def test_a_session_of_an_older_version_goes_on(store, tmp_path):
    key = store.add_agent("alpha")
    store.db.execute("update agents set kind = null, session = null")
    (tmp_path / "sessions").mkdir()
    (tmp_path / "sessions/s1").write_text(key)
    (tmp_path / "sessions/s1.pid").write_text("1")
    Hub({"port": 1}, Store(tmp_path / "chat.db"), tmp_path)
    assert (store.row("alpha")["kind"], store.row("alpha")["session"]) == ("claude", "s1")


def test_a_message_sent_again_is_posted_once(store, start_hub):
    store.add_agent("alpha")
    with httpx2.Client(base_url=f"http://127.0.0.1:{start_hub()}") as web:
        ids = [web.post("/api/chat", json={"text": "go on", "once": once}).json()["id"] for once in ("a", "a", "b", None, None)]
    assert ids[0] == ids[1] and len(set(ids)) == 4


def test_an_old_chat_gets_all_its_pictures_at_once(store, tmp_path, monkeypatch):
    monkeypatch.setattr("agent_chat.chat.pictures.place", lambda path: "")
    copied = []
    monkeypatch.setattr("agent_chat.chat.pictures.keep", lambda folder, path: copied.append(path))
    for n in range(3 * agent_chat.hub.messages.pictures.BATCH):
        store.add_message("owner", f"/Users/none/{n}.png")

    async def run():
        keeping = asyncio.create_task(Hub({"port": 1}, store, tmp_path).keep_pictures())
        await asyncio.sleep(1)
        keeping.cancel()
    asyncio.run(run())
    # The latest first, each once.
    assert copied == [f"/Users/none/{n}.png" for n in reversed(range(3 * agent_chat.hub.messages.pictures.BATCH))]
