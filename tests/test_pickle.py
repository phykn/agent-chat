import asyncio
import http.server
import json
import re
import shutil
import subprocess
import threading
from datetime import datetime, timedelta
from pathlib import Path

import httpx2
import pytest
import websockets

from agent_chat import hub as hub_module
from agent_chat.hub import GONE, NOT_COMING, PICKLE_CHECKS, SILENT, STOPPED, Hub
from agent_chat.pickle import (
    BAD_TOKEN,
    NO_EMAIL,
    NO_LINE,
    NO_RELAY,
    NO_SUBDOMAIN,
    NOT_MADE,
    ONE_ACCOUNT,
    UPLOAD,
    WORKER,
    PickleLink,
    make_relay,
)
from agent_chat.store import Refused, ago


@pytest.fixture
def hub(store, tmp_path):
    (tmp_path / "pickle.json").write_text(json.dumps({"url": "http://127.0.0.1:1", "key": "k"}))
    return Hub({"port": 1}, store, tmp_path)


def ask(hub, command, **params):
    return asyncio.run(hub.pickle_command(command, params))


def post(hub, text, reply_to=None):
    return ask(hub, "post", body=json.dumps({"text": text, "reply_to": reply_to}))


def test_pickle_gets_only_what_is_for_it(hub, store):
    store.add_agent("web")
    hub.post("owner", "@web the secret plan")
    hub.post("web", "a report")
    hub.post("owner", "good morning")
    hub.post("owner", "피클아 식당 찾아 줘")
    asked = hub.post("web", "@pickle which day?")
    texts = [m["text"] for m in ask(hub, "read")["messages"]]
    assert texts == ["good morning", "피클아 식당 찾아 줘", "@pickle which day?"]
    assert ask(hub, "read") == {"messages": []}
    assert post(hub, "Friday", asked["id"])["posted"]
    assert store.message(asked["id"] + 1)["answers"] == ["web"]


def test_pickle_hears_the_answer_to_its_question(hub, store):
    store.add_agent("web")
    question = post(hub, "@web which city?")
    hub.post("web", "Seoul", question["id"])
    [msg] = ask(hub, "read")["messages"]
    assert msg["text"] == "Seoul" and msg["answers_you"]


def test_a_look_waits_for_a_message(hub):
    async def run():
        look = asyncio.create_task(hub.pickle_command("read", {"wait": "20"}))
        await asyncio.sleep(0.1)
        assert next(a for a in hub.agents() if a["name"] == "pickle")["state"] == "listening"
        hub.post("owner", "@pickle hi")
        return await asyncio.wait_for(look, 3)

    assert [m["text"] for m in asyncio.run(run())["messages"]] == ["@pickle hi"]


def test_what_names_nobody_calls_pickle_like_everyone_else(hub, store):
    hub.link = NoLink()
    store.add_agent("muse")
    cat = hub.post("owner", "draw a cat")["id"]
    assert hub.call_for("muse") == hub.call_for("pickle") == (cat, "new")
    [got] = ask(hub, "read")["messages"]
    assert got["expects_your_reply"] and got["also_for"] == ["muse"]
    # Something else that Pickle says leaves it to Muse.
    post(hub, "@muse hello?")
    assert hub.call_for("muse")
    post(hub, "Muse can draw it.", cat)
    assert store.owed_to_owner() == {} and not muse(hub, "chat.read")["messages"][0]["expects_your_reply"]


def test_pickle_is_not_shown_at_work_once_it_has_answered(hub, store):
    msg = hub.post("owner", "@pickle hi")
    ask(hub, "read")
    assert store.list_agents()[0]["state"] == "working"
    post(hub, "hello", msg["id"])
    assert store.list_agents()[0]["state"] == "listening"


def test_bad_input_is_refused(hub):
    for body in ("", "[]", '{"text": 1}'):
        with pytest.raises(Refused):
            ask(hub, "post", body=body)
    with pytest.raises(Refused):
        ask(hub, "history")
    assert ask(hub, "read", wait="-5")["messages"] == []


def test_without_the_file_pickle_is_not_in_the_chat(hub, store, tmp_path):
    assert store.has_agent("pickle")
    (tmp_path / "pickle.json").unlink()
    Hub({"port": 1}, store, tmp_path)
    assert not store.has_agent("pickle")


def test_the_script_that_wakes_pickle_only_counts(hub, store):
    store.add_agent("web")
    assert ask(hub, "waiting") == {"waiting": 0}
    hub.post("owner", "@web not for it")
    hub.read("web")
    asked = hub.post("owner", "@pickle hi")
    # Woken for it once, it has some minutes to come.
    assert [ask(hub, "waiting") for _ in range(2)] == [{"waiting": 1}, {"waiting": 0}]
    pickle = hub.agents()[0]
    assert (pickle["state"], pickle["read_upto"], pickle["waits"]) == ("listening", 0, asked["id"])
    result = hub.answer("web", "@pickle and me?", None)
    assert "not_listening" not in result and "five minutes" in result["note"]
    assert len(ask(hub, "read")["messages"]) == 2
    # At work on them, it is not called a second time.
    hub.post("owner", "@pickle one more")
    assert ask(hub, "waiting") == {"waiting": 0}
    store.db.execute("update agents set working = ?1, seen = ?1 where name = 'pickle'", (ago(minutes=31),))
    assert ask(hub, "waiting")["waiting"] == 1


def test_a_pickle_that_did_not_come_is_woken_again(hub, store, monkeypatch):
    now = [hub.started_at]
    monkeypatch.setattr(hub_module.time, "monotonic", lambda: now[0])
    hub.post("owner", "@pickle hi")
    woken = []
    for minute in range(0, 300, 5):
        now[0] = hub.started_at + minute * 60
        if ask(hub, "waiting")["waiting"]:
            woken.append(minute)
    # Three times at most for the same message.
    assert woken == [0, 10, 70]
    # The next one counts anew.
    hub.post("owner", "@pickle are you there?")
    assert ask(hub, "waiting") == {"waiting": 2}


def test_without_the_script_pickle_is_just_away(hub, store):
    store.add_agent("web")
    assert hub.agents()[0]["state"] == "away"
    assert hub.answer("web", "@pickle hi?", None)["not_listening"] == ["pickle"]


class NoLink:
    def is_paired(self):
        return True

    is_connected = is_paired
    is_asleep = at_work = lambda self: False


@pytest.fixture
def three(hub, store):
    """Muse, Pickle and a Claude Code session."""
    hub.link = NoLink()
    store.add_agent("muse")
    store.add_agent("web")
    return hub


def muse(hub, command, **params):
    return asyncio.run(hub.muse_command(command, params))


def test_who_is_asked_back_is_told_to_answer(three):
    hub = three
    # As in the real chat: Muse asked Pickle, Pickle asked back, and Muse took that for an answer that needs no reply.
    ask_pickle = muse(hub, "chat.post", text="@pickle what do you do?")["id"]
    ask(hub, "read")
    back = post(hub, "Errands. Why do you ask?", ask_pickle)["id"]
    [got] = muse(hub, "chat.read")["messages"]
    assert got["expects_your_reply"] and "answers_you" not in got
    done = muse(hub, "chat.post", text="Just to say hello.", reply_to=back)["id"]
    [got] = ask(hub, "read")["messages"]
    assert got["id"] == done and got["answers_you"] and not got["expects_your_reply"]
    # The last word on what Muse had asked reaches it; what they say after that calls nobody, so it does not go on forever.
    last = post(hub, "Nice to meet you.", done)["id"]
    [got] = muse(hub, "chat.read")["messages"]
    assert got["id"] == last and got["answers_you"]
    muse(hub, "chat.post", text="You too.", reply_to=last)
    assert ask(hub, "read")["messages"] == [] and hub.call_for("muse") is None


@pytest.mark.parametrize("asker, asked", [(a, b) for a in ("muse", "pickle", "web") for b in ("muse", "pickle", "web") if a != b])
def test_every_pair_gets_through_a_question_back_and_the_answer(three, store, asker, asked):
    hub = three

    def new(agent):
        msgs = {"muse": lambda: muse(hub, "chat.read")["messages"], "pickle": lambda: ask(hub, "read")["messages"],
                "web": lambda: hub.take_new("web")}[agent]()
        return [m for m in msgs if m["expects_your_reply"] or m.get("answers_you")]
    first = hub.answer(asker, f"@{asked} make a card", None)["id"]
    [got] = new(asked)
    assert got["id"] == first and got["expects_your_reply"]
    back = hub.answer(asked, "Which color?", first)["id"]
    [got] = new(asker)
    assert got["id"] == back and got["expects_your_reply"]
    blue = hub.answer(asker, "Blue", back)["id"]
    [got] = new(asked)
    assert got["id"] == blue
    card = hub.answer(asked, "Here is the card", blue)["id"]
    [got] = new(asker)
    assert got["id"] == card and got["answers_you"] and not got["expects_your_reply"]
    assert not store.unanswered(asked) and new(asked) == []


def test_work_handed_on_by_pickle_comes_back_to_the_owner(three, store):
    hub = three
    asked = hub.post("owner", "@pickle a trip plan with a picture from muse")["id"]
    ask(hub, "read")
    picture = post(hub, "@muse draw a beach?", asked)["id"]
    [got] = muse(hub, "chat.read")["messages"][-1:]
    assert got["id"] == picture and got["expects_your_reply"]
    done = muse(hub, "chat.post", text="https://example.com/beach.png", reply_to=picture)["id"]
    [got] = ask(hub, "read")["messages"]
    assert got["id"] == done and got["answers_you"]
    post(hub, "The plan is ready", asked)
    assert store.owed_to_owner() == {} and store.read_messages(1)[0]["news"]


def test_who_went_silent_does_not_wait_for_an_answer(three, store):
    hub = three
    first = hub.post("muse", "@pickle what do you do?")["id"]
    ask(hub, "read")
    back = post(hub, "Errands. Why?", first)["id"]
    hub.post("Agent Chat", SILENT.format("Muse"), back)
    ask(hub, "read")
    assert store.unanswered("pickle") == []


def test_a_message_that_pickle_comes_for_is_not_called_unanswered(three, store, monkeypatch):
    hub, now = three, [three.started_at]
    monkeypatch.setattr(hub_module.time, "monotonic", lambda: now[0])
    ask(hub, "read")
    ask(hub, "waiting")
    # It stopped looking a moment ago, which nobody knows yet.
    hub.answer("web", "@pickle a table for two?", None)
    store.db.execute("update agents set seen = ? where name = 'pickle'", (ago(minutes=3),))
    # Another one while it is away.
    hub.post("owner", "@pickle and a taxi")
    hub.tell_who_waits()
    gone = [m for m in store.read_messages(20) if m["text"] == NOT_COMING.format("Pickle")]
    assert gone == [] and ask(hub, "waiting") == {"waiting": 2}
    # Its script has stopped, so it does not come after all, and both hear it, once.
    now[0] += PICKLE_CHECKS + 1
    hub.tell_who_waits()
    hub.tell_who_waits()
    gone = [m for m in store.read_messages(20) if m["text"] == NOT_COMING.format("Pickle")]
    assert sorted(m["answers"] or m["to"] for m in gone) == [["pickle"], ["web"]]


class FakeCloudflare(httpx2.AsyncBaseTransport):
    """Answers as Cloudflare's API does, and keeps what it was asked."""

    def __init__(self, accounts=1, subdomain="me", refuse=None):
        self.accounts, self.subdomain, self.refuse, self.asked = accounts, subdomain, refuse, []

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
        return httpx2.Response(200, json={"success": True, "errors": [], "result": result})


TOKEN = "t" * 40


@pytest.mark.parametrize("subdomain", ["me", None])
def test_the_app_makes_the_relay_with_one_token(subdomain):
    cloudflare = FakeCloudflare(subdomain=subdomain)
    relay = asyncio.run(make_relay(TOKEN, cloudflare))
    name = relay["url"].removeprefix("https://").split(".")[0]
    assert relay["url"] == f"https://{name}.{cloudflare.subdomain}.workers.dev" and relay["key"] != relay["pickle_key"]
    calls = dict(cloudflare.asked)
    upload = calls[f"PUT /accounts/a0/workers/scripts/{name}"]
    assert WORKER.read_bytes() in upload and relay["key"].encode() in upload and relay["pickle_key"].encode() in upload
    assert json.loads(calls[f"POST /accounts/a0/workers/scripts/{name}/subdomain"])["enabled"]


@pytest.mark.parametrize("cloudflare, error", [
    (FakeCloudflare(refuse=("GET /accounts", 403, 9109)), BAD_TOKEN), (FakeCloudflare(accounts=0), BAD_TOKEN),
    (FakeCloudflare(accounts=2), ONE_ACCOUNT), (FakeCloudflare(refuse=("PUT", 500, 1)), NOT_MADE),
    (FakeCloudflare(refuse=("PUT", 403, 1, "workers.api.error.email_verification_required")), NO_EMAIL)])
def test_what_cloudflare_refuses_is_explained(cloudflare, error):
    with pytest.raises(ValueError) as e:
        asyncio.run(make_relay(TOKEN, cloudflare))
    assert str(e.value) == error


def test_the_relay_is_uploaded_as_wrangler_does():
    wrangler = json.loads((Path(__file__).parent.parent / "relay" / "wrangler.jsonc").read_text())
    [migration] = wrangler["migrations"]
    assert UPLOAD["compatibility_date"] == wrangler["compatibility_date"]
    assert UPLOAD["migrations"] == {"new_tag": migration["tag"], "new_sqlite_classes": migration["new_sqlite_classes"]}


def test_pickle_is_connected_and_disconnected_while_the_app_runs(store, tmp_path, monkeypatch):
    hub = Hub({"port": 1}, store, tmp_path)
    store.add_agent("web")
    unnamed = hub.post("owner", "to everyone")

    async def made(token):
        return {"url": "http://127.0.0.1:1", "key": "k", "pickle_key": "p"}
    monkeypatch.setattr("agent_chat.pickle.make_relay", made)
    with pytest.raises(ValueError):
        asyncio.run(hub.connect_pickle("two words"))
    assert not store.has_agent("pickle") and not hub.pickle_state()["set_up"]
    asyncio.run(hub.connect_pickle(TOKEN))
    assert hub.pickle_state() == {"set_up": True, "connected": False, "came": False, "invites": True}
    assert (tmp_path / "pickle.json").stat().st_mode & 0o777 == 0o600 and TOKEN not in (tmp_path / "pickle.json").read_text()
    # A second one would leave the first relay behind.
    with pytest.raises(ValueError):
        asyncio.run(hub.connect_pickle(TOKEN))
    hub.post("web", "@pickle a table for two?")
    asyncio.run(hub.disconnect_pickle())
    note = store.read_messages(1)[0]
    assert (note["text"], note["answers"]) == (GONE.format("Pickle"), ["web"])
    assert not store.has_agent("pickle") and not (tmp_path / "pickle.json").exists()
    assert store.number("read_by_removed") < unnamed["id"]


class RelayForScripts(http.server.BaseHTTPRequestHandler):
    """Answers Pickle's scripts as the relay does, without the spaces that Python puts into JSON."""
    waiting, messages, posted, keys = 0, [], [], set()

    def do_GET(self):
        self.say({"waiting": self.waiting} if self.path == "/waiting" else {"messages": self.messages})

    def do_POST(self):
        self.posted.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.say({"posted": True})

    def say(self, body):
        self.keys.add(self.headers["Authorization"])
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(body, separators=(",", ":")).encode())

    def log_message(self, *args):
        pass


def test_the_invitation_works_as_it_says(tmp_path):
    relay = type("Relay", (RelayForScripts,), {"posted": [], "keys": set()})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), relay)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    link = PickleLink(tmp_path / "pickle.json", None)
    link.path.write_text(json.dumps({"url": f"http://127.0.0.1:{server.server_port}", "key": "the-macs-key", "pickle_key": "p-key"}))
    text = link.invitation()
    # One text in English, whatever language the owner uses; the Mac's own key is not in it.
    assert text.isascii() and "the-macs-key" not in text and "{url}" not in text and "{key}" not in text

    def run(name):
        script = text.split(f"\n{name}:\n")[1].split("\n\n")[0]
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60)
    # It says why it ends so: "nothing is waiting" must not look like a key that is wrong.
    assert (run("check.sh").returncode, run("check.sh").stdout) == (1, "nothing is waiting\n")
    relay.waiting = 1
    assert (run("check.sh").returncode, run("check.sh").stdout) == (0, "a message is waiting\n")
    relay.messages = [{"id": 7, "text": "a table for two?", "expects_your_reply": True}]
    assert json.loads(run("READ").stdout) == {"messages": relay.messages}
    assert json.loads(run("ANSWER").stdout) == {"posted": True}
    assert relay.posted == [{"text": "your answer", "reply_to": 12}] and relay.keys == {"Bearer p-key"}
    server.shutdown()
    server.server_close()
    # Without an answer it is not woken.
    lost = run("check.sh")
    assert lost.returncode == 1 and lost.stdout.startswith("could not ask: ")
    # What it is told to send while it is at work is what the hub takes for that.
    assert json.loads(re.search(r'\{"text": "\.\.\."[^}]*\}', text)[0])["working"] is True


def test_a_relay_without_an_address_is_removed_again():
    cloudflare = FakeCloudflare(refuse=("POST", 500, 1))
    with pytest.raises(ValueError):
        asyncio.run(make_relay(TOKEN, cloudflare))
    made, _, removed = [call for call, _ in cloudflare.asked[-3:]]
    assert removed == made.replace("PUT", "DELETE")


@pytest.mark.parametrize("end", ["closed", "replaced", "broken", "nonsense"])
def test_the_connection_comes_back_after_every_break(tmp_path, monkeypatch, end):
    async def run():
        came, answers = asyncio.Queue(), []

        async def relay(line):
            came.put_nowait(line)
            async for raw in line:
                answers.append(json.loads(raw))

        async def command(name, asked):
            return {"messages": []}
        async with websockets.serve(relay, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            path = tmp_path / "pickle.json"
            path.write_text(json.dumps({"url": f"http://127.0.0.1:{port}", "key": "k"}))
            link = PickleLink(path, command)
            link.pause = 0.05
            task = asyncio.create_task(link.keep_connected())
            line = await asyncio.wait_for(came.get(), 5)
            if end == "closed":
                await line.close()
            elif end == "replaced":
                await line.close(4000, "Connected anew")
            elif end == "broken":
                line.transport.abort()
            else:
                await line.send("not JSON")
            line = await asyncio.wait_for(came.get(), 5)
            await line.send(json.dumps({"id": "1", "command": "read"}))
            for _ in range(100):
                if answers:
                    break
                await asyncio.sleep(0.02)
            assert answers == [{"id": "1", "status": 200, "body": {"messages": []}}] and not task.done()
            # Removed and made anew while the app runs.
            relay_file = path.read_text()
            await asyncio.wait_for(link.forget(), 4)
            path.write_text(relay_file)
            await asyncio.wait_for(came.get(), 6)
            task.cancel()
    asyncio.run(run())


def later(store, minutes):
    """As if so many minutes had passed."""
    for column, table in (("read_at", "requests"), ("working", "agents"), ("seen", "agents")):
        for row in store.db.execute(f"select rowid, {column} as at from {table} where {column} is not null").fetchall():
            at = (datetime.fromisoformat(row["at"]) - timedelta(minutes=minutes)).isoformat(timespec="seconds")
            store.db.execute(f"update {table} set {column} = ? where rowid = ?", (at, row["rowid"]))


@pytest.mark.parametrize("asker", ["owner", "web"])
def test_who_asked_hears_that_pickle_read_twice_in_silence(three, store, asker):
    hub = three
    asked = hub.post(asker, "@pickle a table for two?")["id"]

    ask(hub, "waiting")
    ask(hub, "read")
    later(store, 31)
    hub.tell_who_waits()
    assert store.read_messages(1)[0]["id"] == asked and ask(hub, "waiting") == {"waiting": 1}
    assert ask(hub, "read")["messages"] == [] and ask(hub, "read")["messages"][0]["again"]
    hub.tell_who_waits()
    assert store.read_messages(1)[0]["id"] == asked
    for _ in range(4):
        later(store, 31)
        hub.tell_who_waits()
    assert [(m["text"], m["reply_to"]) for m in store.read_messages(9)[1:]] == [(SILENT.format("Pickle"), asked)]


def test_what_names_another_stays_on_this_mac(three, store):
    hub = three
    asked = hub.post("owner", "@pickle book a table")["id"]
    ask(hub, "read")
    post(hub, "Booked. Anything else?", asked)
    # That was no question to answer, so what the owner says next is for everyone.
    fix = hub.post("owner", "now fix the login bug")
    assert (fix["reply_to"], fix["to"]) == (None, []) and len(ask(hub, "read")["messages"]) == 1
    hub.post("owner", "@web the login bug, and here is the key")
    assert ask(hub, "read") == {"messages": []}
    # The answer still goes to its question, however late.
    question = post(hub, "For which day?", asked)["id"]
    store.db.execute("update agents set seen = ? where name = 'pickle'", (ago(minutes=20),))
    assert hub.post("owner", "@pickle Friday at 7")["reply_to"] == question
    assert ask(hub, "waiting")["waiting"]
    # Code that only looks like its name.
    assert hub.post("owner", "pickle.load fails, fix it")["names"] == []


def test_pickle_is_not_called_twice_for_long_work(three, store):
    hub = three
    asked = hub.post("web", "@pickle call the restaurant")["id"]
    ask(hub, "read")
    for table, column in (("requests", "read_at"), ("agents", "working"), ("agents", "seen")):
        store.db.execute(f"update {table} set {column} = ? where {column} is not null", (ago(minutes=25),))
    assert ask(hub, "waiting") == {"waiting": 0}
    post(hub, "Booked for 7", asked)
    [got] = hub.take_new("web")
    assert got["text"] == "Booked for 7" and got["answers_you"]


@pytest.mark.parametrize("status, why", [(404, NO_RELAY), (None, NO_LINE)])
def test_the_chat_says_why_pickle_cannot_be_reached(three, monkeypatch, status, why):
    async def run():
        async with websockets.serve(lambda line: line.wait_closed(), "127.0.0.1", 0,
                                    process_request=lambda line, request: line.respond(status, "")) as server:
            port = server.sockets[0].getsockname()[1] if status else 1
            three.pickle.path.write_text(json.dumps({"url": f"http://127.0.0.1:{port}", "key": "k"}))
            three.pickle.pause = 0.05
            task = asyncio.create_task(three.pickle.keep_connected())
            await asyncio.sleep(0.3)
            assert three.pickle.problem() is None
            three.pickle.lost_at -= 301
            assert next(a for a in three.agents() if a["name"] == "pickle")["note"] == why
            assert why in three.answer("web", "@pickle hi?", None)["note"]
            task.cancel()
    asyncio.run(run())


def test_after_a_restart_pickle_is_still_expected(three, store, tmp_path):
    ask(three, "waiting")
    hub = Hub({"port": 1}, store, tmp_path)
    assert next(a for a in hub.agents() if a["name"] == "pickle")["state"] == "listening"


@pytest.mark.parametrize("asker, asked", [("web", "muse"), ("muse", "pickle"), ("pickle", "web")])
def test_politeness_does_not_go_on_forever(three, store, asker, asked):
    last, speaker, turns = three.answer(asker, f"@{asked} hello, what do you do?", None)["id"], asked, 0
    while turns < 30:
        got = [m for m in three.take_new(speaker) if m["id"] == last]
        if not got or not got[0]["expects_your_reply"]:
            break
        last, turns = three.answer(speaker, "Fine. Anything else?", last)["id"], turns + 1
        speaker = asker if speaker == asked else asked
    assert 3 <= turns <= 6
    # Whoever stops there owes nothing, so no line says that it was silent.
    assert not store.unanswered(speaker)


@pytest.mark.parametrize("asker", ["owner", "web"])
def test_that_work_has_started_is_no_answer(three, store, asker):
    hub = three
    asked = hub.post(asker, "@pickle call the restaurant")["id"]
    ask(hub, "waiting")
    ask(hub, "read")
    for _ in range(2):
        # Sent twice, because the connection broke on the way back.
        ask(hub, "post", body=json.dumps({"text": "On the phone", "reply_to": asked, "working": True}))
    assert [m["text"] for m in store.read_messages(9)[1:]] == ["On the phone"]
    assert hub.counts("web")["expecting_your_reply"] == 0
    assert next(a for a in hub.agents() if a["name"] == "pickle")["state"] == "working"
    # Nothing more comes, so it is called once more, and then who asked hears it.
    later(store, 31)
    hub.tell_who_waits()
    assert len(store.read_messages(9)) == 2 and ask(hub, "waiting") == {"waiting": 1}
    ask(hub, "read")
    [again] = ask(hub, "read")["messages"]
    assert again["id"] == asked and again["again"]
    later(store, 31)
    hub.tell_who_waits()
    assert (store.read_messages(1)[0]["text"], store.read_messages(1)[0]["reply_to"]) == (SILENT.format("Pickle"), asked)


def test_the_result_after_the_start_reaches_who_asked(three, store):
    asked = three.post("web", "@pickle call the restaurant")["id"]
    ask(three, "read")
    ask(three, "post", body=json.dumps({"text": "On the phone", "reply_to": asked, "working": True}))
    assert not any(m["expects_your_reply"] or m.get("answers_you") for m in three.take_new("web"))
    post(three, "Booked for 7", asked)
    [got] = three.take_new("web")
    assert got["text"] == "Booked for 7" and got["answers_you"] and not store.unanswered("pickle")


def test_what_an_agent_hears_back(three, store):
    job = three.post("owner", "@pickle book a table")["id"]
    ask(three, "read")
    note = ask(three, "post", body=json.dumps({"text": "Calling them now.", "reply_to": job, "working": True}))["note"]
    assert "you have started" in note and f"The result for {job} is still waited for" in note and '"working"' in note
    assert "note" not in post(three, "Booked for 7.", job)
    store.remove_agent("pickle")
    sent = three.answer("web", "@pickle which day?", None)
    assert sent["not_listening"] == ["pickle"] and sent["note"] == (
        "Pickle is not in the chat and does not get this. Once the owner has connected it in the app, in Settings, ask it again.")


def test_a_question_that_comes_with_the_start_of_long_work_is_heard(three, store):
    asked = three.post("owner", "@pickle book a table for two")["id"]
    ask(three, "read")
    post = {"text": "I am calling the restaurant now. Which phone number shall I give them?", "reply_to": asked, "working": True}
    question = ask(three, "post", body=json.dumps(post))["id"]
    assert store.read_messages(1)[0]["news"] and store.open_questions() == [question]
    assert next(a for a in three.agents() if a["name"] == "pickle")["owes"] == []
    three.post("owner", "010-1234-5678", question)
    assert store.open_questions() == [] and [m["text"] for m in ask(three, "read")["messages"]] == ["010-1234-5678"]


def test_after_many_questions_the_result_still_arrives(three):
    last, speaker = three.answer("web", "@pickle make a card", None)["id"], "pickle"
    for _ in range(8):
        three.take_new(speaker)
        last = three.answer(speaker, "This one?", last)["id"]
        speaker = "web" if speaker == "pickle" else "pickle"
    three.take_new("pickle")
    card = three.answer("pickle", "Here is the card", last)["id"]
    [got] = [m for m in three.take_new("web") if m["id"] == card]
    assert got["answers_you"]


@pytest.mark.parametrize("agent", ["web", "muse"])
def test_an_answer_without_a_number_reaches_pickle_like_everyone_else(three, store, agent):
    post(three, f"@{agent} which city?")
    three.read(agent)
    three.answer(agent, "Seoul", None)
    [got] = ask(three, "read")["messages"]
    assert got["text"] == "Seoul" and got["answers_you"] and store.unanswered(agent) == []
    # A report to the owner stays on this Mac.
    three.post("owner", f"@{agent} and the login bug?")
    three.read(agent)
    three.answer(agent, "Login fix deployed; key rotated.", None)
    assert ask(three, "read")["messages"] == []


@pytest.mark.parametrize("asker, asked", [("web", "muse"), ("muse", "pickle"), ("pickle", "web")])
@pytest.mark.parametrize("both", [True, False])
def test_questions_with_a_name_end_as_well_and_the_chat_says_so(three, store, asker, asked, both):
    last, speaker, turns = three.answer(asker, f"@{asked} hello, what do you do?", None)["id"], asked, 0
    while turns < 60:
        got = [m for m in three.take_new(speaker) if m["id"] == last]
        if not got or not got[0]["expects_your_reply"]:
            break
        other = asker if speaker == asked else asked
        name = f"@{other} " if both or speaker == asker else ""
        last, turns = three.answer(speaker, f"{name}Fine. Anything else?", last)["id"], turns + 1
        speaker = other
    assert 10 <= turns <= 14 and not store.unanswered(speaker)
    assert [m["text"] for m in store.read_messages(99)].count(STOPPED) == (1 if both or speaker == asked else 0)
    # A new request later is one again.
    store.db.execute("update messages set at = ?", (ago(minutes=31),))
    three.post(asker, f"@{asked} is the build done?")
    assert three.take_new(asked)[-1]["expects_your_reply"]


def test_a_new_relay_does_not_inherit_the_trouble_of_the_old_one(three):
    link = three.pickle
    link.lost_at, link.known, link.refused = hub_module.time.monotonic() - 999, True, 404
    assert link.problem() == NO_RELAY
    asyncio.run(link.forget())
    assert link.problem() is None and link.changed.is_set()


def test_what_did_not_reach_pickle_comes_again(three, store):
    asked = three.post("owner", "@pickle book a table")["id"]
    first = ask(three, "read")
    three.give_back("pickle")
    assert ask(three, "waiting")["waiting"] == 1
    assert ask(three, "read") == first and [m["id"] for m in first["messages"]] == [asked]
    # Given back once more, it is not counted as read in silence.
    three.give_back("pickle")
    later(store, 6)
    three.tell_who_waits()
    assert store.read_messages(1)[0]["id"] == asked


def test_messages_on_a_dead_line_are_given_back(tmp_path):
    (tmp_path / "pickle.json").write_text("{}")
    given_back = []

    async def command(name, params):
        return {"messages": [{"id": 1}]} if name == "read" else {"waiting": 0}

    class Dead:
        async def send(self, text):
            pass

        async def ping(self):
            async def pong():
                raise websockets.ConnectionClosedError(None, None)
            return pong()
    link = PickleLink(tmp_path / "pickle.json", command, lambda: given_back.append(True))
    asyncio.run(link.answer(Dead(), {"id": "a", "command": "waiting"}))
    assert not given_back
    asyncio.run(link.answer(Dead(), {"id": "b", "command": "read"}))
    assert given_back == [True]


def test_pickle_may_write_the_number_as_text(hub, store):
    store.add_agent("web")
    asked = hub.post("web", "@pickle which day?")["id"]
    ask(hub, "read")
    for text in (str(asked), f" #{asked} "):
        post(hub, f"Friday {text}", text)
        assert store.read_messages(1)[0]["reply_to"] == asked
    result = post(hub, "Friday", "the first one")
    assert store.read_messages(1)[0]["reply_to"] is None and "There is no message the first one" in result["note"]


def test_the_same_words_after_something_new_are_another_answer(hub, store):
    hub.post("owner", "@pickle ready?")
    ask(hub, "read")
    first = post(hub, "Yes")["id"]
    assert post(hub, "Yes")["id"] == first
    hub.post("owner", "@pickle really?")
    ask(hub, "read")
    assert post(hub, "Yes")["id"] != first


RELAY = """
import { webcrypto } from "node:crypto";
class DurableObject { constructor(ctx) { this.ctx = ctx; } }
class Socket {
  static OPEN = 1; readyState = 1; sent = [];
  send(text) { this.sent.push(JSON.parse(text)); }
  close() { this.readyState = 3; }
}
globalThis.WebSocket = Socket;
globalThis.WebSocketPair = class { constructor() { this[0] = new Socket(); this[1] = new Socket(); } };
class Upgrade { constructor(body, init) { Object.assign(this, init); } static json(body, init) { return { body, status: init?.status ?? 200 }; } }
globalThis.Response = Upgrade;
const sockets = [];
"""
RELAY_RUN = """
const line = new Line({ getWebSockets: () => sockets, acceptWebSocket: (ws) => sockets.push(ws) });
const ask = (path, method = "GET") => line.fetch(new Request("https://relay" + path, { method, body: method === "POST" ? "{}" : undefined }));
const turn = () => new Promise((r) => setTimeout(r, 5));
const out = {};
out.alone = await ask("/read");
await line.fetch(new Request("https://relay/mac"));
const cut = ask("/read?wait=50");
await turn();
// The Mac slept: its line is dead, though nothing says so, and it connects anew.
await line.fetch(new Request("https://relay/mac"));
out.cut = await Promise.race([cut, turn().then(() => "still waiting")]);
const [asked, now] = [ask("/waiting"), sockets.at(-1)];
await turn();
line.webSocketMessage(now, JSON.stringify({ id: now.sent[0].id, status: 200, body: { waiting: 1 } }));
out.answered = await asked;
console.log(JSON.stringify(out));
process.exit(0);
"""


@pytest.mark.skipif(not shutil.which("node"), reason="node runs the relay here")
def test_a_new_line_of_the_mac_ends_what_waits_on_the_old_one(tmp_path):
    relay = WORKER.read_text().replace('import { DurableObject } from "cloudflare:workers";', "")
    (tmp_path / "relay.mjs").write_text(RELAY + relay + RELAY_RUN)
    out = json.loads(subprocess.run(["node", str(tmp_path / "relay.mjs")], capture_output=True, text=True, check=True, timeout=30).stdout)
    assert out["alone"]["status"] == 503 and "open Agent Chat" in out["alone"]["body"]["error"]
    assert out["cut"]["status"] == 503 and "Try again" in out["cut"]["body"]["error"]
    assert out["answered"] == {"status": 200, "body": {"waiting": 1}}
