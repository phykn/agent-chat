import asyncio
import http.server
import json
import re
import subprocess
import threading
import time
from datetime import datetime, timedelta

import pytest
import websockets
from helpers import new, said_minutes_ago

from agent_chat.agents.guests.pickle import GUIDE, NO_LINE, NO_RELAY, PickleLink
from agent_chat.agents.rules import MARKS, RULES
from agent_chat.chat.clock import ago
from agent_chat.chat.lines import GONE, NOT_COMING, SENT_OUT, SILENT, STOPPED
from agent_chat.hub import Hub
from agent_chat.hub.calling.guests import PICKLE_CHECKS, PICKLE_LISTENS
from agent_chat.store import Refused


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
    texts = [m["text"] for m in new(ask(hub, "read")["messages"])]
    assert texts == ["good morning", "피클아 식당 찾아 줘", "@pickle which day?"]
    assert ask(hub, "read")["messages"] == []
    assert post(hub, "Friday", asked["id"])["posted"]
    assert store.message(asked["id"] + 1)["answers"] == ["web"]


def test_pickle_hears_the_answer_to_its_question(hub, store):
    store.add_agent("web")
    question = post(hub, "@web which city?")
    hub.post("web", "Seoul", question["id"])
    [msg] = new(ask(hub, "read")["messages"])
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
    assert store.owed_to_owner() == {} and muse(hub, "chat.read")["messages"][0]["expects_your_reply"]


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
    assert ask(hub, "waiting")["waiting"] == 0
    hub.post("owner", "@web not for it")
    hub.read("web")
    asked = hub.post("owner", "@pickle hi")
    # Woken for it once, it has some minutes to come.
    assert [ask(hub, "waiting")["waiting"] for _ in range(2)] == [1, 0]
    pickle = hub.agents()[0]
    assert (pickle["state"], pickle["read_upto"], pickle["waits"]) == ("listening", 0, asked["id"])
    result = hub.answer("web", "@pickle and me?", None)
    assert "not_listening" not in result and "five minutes" in result["note"]
    assert len(ask(hub, "read")["messages"]) == 2
    # At work on them, it is not called a second time.
    hub.post("owner", "@pickle one more")
    assert ask(hub, "waiting")["waiting"] == 0
    store.db.execute("update agents set working = ?1, seen = ?1 where name = 'pickle'", (ago(minutes=31),))
    assert ask(hub, "waiting")["waiting"] == 1


# One whose scripts always listen has read half a minute after the call. If not, the call got lost, and that is made up for at once.
@pytest.mark.parametrize("quick, seconds", [(False, [0, 600, 4200]), (True, [0, 75, 150, 750, 4350])])
def test_a_pickle_that_did_not_come_is_woken_again(hub, store, monkeypatch, tmp_path, quick, seconds):
    # In whole seconds: some of the steps below fall exactly on the end of a pause.
    now = [float(round(hub.started_at))]
    begun = now[0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    monkeypatch.setattr(time, "time", lambda: 1e9 + now[0])
    hub.post("owner", "@pickle hi")
    woken = []
    for second in range(0, 18000, 15):
        now[0] = begun + second
        if second == 90:
            # A hub that starts anew meanwhile goes on with that.
            hub = Hub({"port": 1}, store, tmp_path)
        hub.is_pickle_quick, hub.pickle_asks = quick, lambda listens: None
        if ask(hub, "waiting")["waiting"]:
            woken.append(second)
    # Not for ever for the same message.
    assert woken == seconds
    # The next one counts anew.
    hub.post("owner", "@pickle are you there?")
    assert ask(hub, "waiting")["waiting"] == 2


@pytest.mark.parametrize("quick, again, seconds", [(True, 160, [0, 75, 150, 225, 300, 375]), (True, 300, [0, 75, 150, 300, 375, 450]),
                                                   (False, 30, [0, 75]), (False, 300, [0, 300])])
def test_who_writes_again_calls_a_pickle_that_did_not_come(hub, store, monkeypatch, quick, again, seconds):
    """Also if all calls for what was said before were lost."""
    now = [float(round(hub.started_at))]
    begun = now[0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    hub.is_pickle_quick, hub.pickle_asks = quick, lambda listens: None
    hub.post("owner", "@pickle hi")
    woken = []
    for second in range(0, 600, 5):
        now[0] = begun + second
        if second == again:
            hub.post("owner", "@pickle are you there?")
        if ask(hub, "waiting")["waiting"]:
            woken.append(second)
    assert woken == seconds


@pytest.mark.parametrize("quick, seconds", [(True, 75), (False, 600)])
def test_who_did_not_get_what_waits_for_it_is_called_again_as_one_that_did_not_come(hub, store, monkeypatch, quick, seconds):
    now = [float(round(hub.started_at))]
    begun = now[0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    hub.is_pickle_quick, hub.pickle_asks = quick, lambda listens: None
    hub.post("owner", "@pickle hi")
    assert ask(hub, "waiting")["waiting"] == 1
    now[0] = begun + 20
    hub.lost_by_pickle(ask(hub, "read"))
    # It has been here before, so the owner need not send it the invitation.
    assert store.row("pickle")["seen"]
    for second in range(20, 900, 5):
        now[0] = begun + second
        if ask(hub, "waiting")["waiting"]:
            break
    assert second == seconds
    # It gets the rules with that, since what it got before is lost.
    got = ask(hub, "read")
    assert [m["text"] for m in got["messages"]] == ["@pickle hi"] and "rules" in got


def test_who_listens_hears_the_call_at_once(hub, store):
    async def run():
        listening = [asyncio.create_task(hub.pickle_command("waiting", {"wait": "50"})) for _ in range(2)]
        await asyncio.sleep(0.05)
        hub.post("owner", "@pickle hi")
        await asyncio.wait(listening, timeout=0.5)
        # One is enough: each that ends with a call costs a turn.
        assert [task.result()["waiting"] for task in listening if task.done()] == [1]
        # It did not reach the relay, so the other one gets it.
        hub.lost_by_pickle({"waiting": 1})
        await asyncio.wait(listening, timeout=0.5)
        assert [task.result()["waiting"] for task in listening if task.done()] == [1, 1]
        # Nothing hangs when the hub ends.
        last = asyncio.create_task(hub.pickle_command("waiting", {"wait": "50"}))
        await asyncio.sleep(0.05)
        hub.stop_waiting()
        assert (await asyncio.wait_for(last, 0.5))["waiting"] == 0
    asyncio.run(run())


def test_with_scripts_that_listen_in_turn_pickle_comes_at_once(hub, store, monkeypatch, tmp_path):
    now = [hub.started_at]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    store.add_agent("web")

    def pickle():
        return next(a for a in hub.agents() if a["name"] == "pickle")

    def pass_by(seconds, *starts):
        """So much time passes, and a script listens at each of these seconds."""
        begin = now[0]
        for at in starts:
            now[0] = begin + at
            hub.pickle_asks(listens=True)
        now[0] = begin + seconds
    # Five of them, one minute apart. It takes one round until all have come.
    pass_by(300, 0, 60, 120, 180)
    assert not pickle()["quick"] and "five minutes" in hub.answer("web", "@pickle one?", None)["note"]
    pass_by(300, 0, 60, 120, 180, 240)
    assert pickle()["quick"] and "note" not in hub.answer("web", "@pickle two?", None)
    # One that is missing now and then changes nothing, also if they are spread as unevenly as Pickle may make them.
    pass_by(300, 38, 195, 253, 278)
    assert pickle()["quick"]
    # Two are left, and for minutes nobody listens.
    pass_by(600, 0, 100, 300, 400)
    assert not pickle()["quick"]
    pass_by(300, 0, 60, 120, 180, 240)
    assert pickle()["quick"]
    # The page says sooner that it does not come any more. The last one was here a minute ago.
    pass_by(PICKLE_LISTENS - 61)
    assert pickle()["state"] == "listening"
    pass_by(2)
    assert pickle()["state"] == "away" and PICKLE_LISTENS < PICKLE_CHECKS
    # A hub that starts anew knows it still.
    assert next(a for a in Hub({"port": 1}, store, tmp_path).agents() if a["name"] == "pickle")["quick"]
    store.comes = hub.comes
    # An invitation of version 0.2: its script only asks.
    ask(hub, "waiting")
    assert not pickle()["quick"] and pickle()["state"] == "listening"


def test_a_pickle_that_has_come_gets_the_rules_and_leaves_in_time(hub, store, monkeypatch):
    now = [hub.started_at]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])

    async def nothing(seconds):
        now[0] += seconds
    hub.anything = nothing
    # Nothing is new: it does not stay for a look without waiting, and says no rules.
    looked = ask(hub, "read")
    assert looked == {"messages": [], "stay": False, "agents": {}} and not hub.is_here("pickle")
    hub.post("owner", "@pickle a table for two?")
    got = ask(hub, "read", wait="45")
    assert got["rules"] == GUIDE and MARKS in GUIDE and RULES in GUIDE and hub.is_here("pickle")
    post(hub, "Done.", got["messages"][0]["id"])
    # It looks again for a while, and once more the rules would only cost it time.
    hub.post("owner", "@pickle and a taxi")
    again = ask(hub, "read", wait="45")
    assert "rules" not in again and len(again["messages"]) == 1
    post(hub, "Done.", again["messages"][0]["id"])
    for quick, looks in ((False, 6), (True, 4)):
        hub.is_pickle_quick, hub.turns["pickle"].at = quick, now[0]
        stays = []
        while not stays or stays[-1]:
            stays.append(ask(hub, "read", wait="45")["stay"])
        assert len(stays) == looks
    # It has left, so the next message calls it at once, and it gets the rules again.
    assert not hub.is_here("pickle")
    hub.post("owner", "@pickle one more")
    assert ask(hub, "waiting")["waiting"] == 1 and ask(hub, "read", wait="45")["rules"]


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


def test_a_pickle_that_comes_back_hears_what_it_was_at(three):
    hub = three
    # Each time a job wakes it, it begins anew and remembers nothing.
    table = hub.post("owner", "@pickle a table for two on Friday, near the station")["id"]
    ask(hub, "read")
    question = post(hub, "At what time?", table)["id"]
    hub.turns["pickle"].has_left = True
    hub.post("owner", "at seven", question)
    got = ask(hub, "read", wait="45")["messages"]
    assert [(m["sender"], m["text"], m.get("context", False)) for m in got] == [
        ("owner", "@pickle a table for two on Friday, near the station", True), ("pickle", "At what time?", True), ("owner", "at seven", False)]
    # Still here, it knows that.
    second = post(hub, "Booked. A window seat?", got[-1]["id"])["id"]
    hub.post("owner", "yes", second)
    [yes] = ask(hub, "read", wait="45")["messages"]
    assert yes["text"] == "yes"
    ask(hub, "post", body=json.dumps({"text": "On the phone with them.", "reply_to": yes["id"], "working": True}))
    post(hub, "Booked.", yes["id"])
    # What the work of another is about stays on this Mac.
    secret = hub.post("owner", "@web the secret plan")["id"]
    hub.read("web")
    hub.answer("web", "@pickle which day?", secret)
    hub.turns["pickle"].has_left = True
    got = ask(hub, "read", wait="45")["messages"]
    assert [m["text"] for m in got] == ["At what time?", "Booked. A window seat?", "On the phone with them.", "Booked.", "@pickle which day?"]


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
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    ask(hub, "read")
    ask(hub, "waiting")
    # It stopped looking a moment ago, which nobody knows yet.
    hub.answer("web", "@pickle a table for two?", None)
    store.db.execute("update agents set seen = ? where name = 'pickle'", (ago(minutes=3),))
    # Another one while it is away.
    hub.post("owner", "@pickle and a taxi")
    hub.tell_who_waits()
    gone = [m for m in store.read_messages(20) if m["text"] == NOT_COMING.format("Pickle")]
    assert gone == [] and ask(hub, "waiting")["waiting"] == 2
    # Its script has stopped, so it does not come after all, and both hear it, once.
    now[0] += PICKLE_CHECKS + 1
    hub.tell_who_waits()
    hub.tell_who_waits()
    gone = [m for m in store.read_messages(20) if m["text"] == NOT_COMING.format("Pickle")]
    assert sorted(m["answers"] or m["to"] for m in gone) == [["pickle"], ["web"]]


TOKEN = "t" * 40


def test_pickle_is_connected_and_disconnected_while_the_app_runs(store, tmp_path, monkeypatch):
    hub = Hub({"port": 1}, store, tmp_path)
    store.add_agent("web")
    unnamed = hub.post("owner", "to everyone")

    async def made(token, replace, old):
        return {"url": "http://127.0.0.1:1", "key": "k"}
    monkeypatch.setattr("agent_chat.remote.relay.make_relay", made)
    with pytest.raises(ValueError):
        asyncio.run(hub.connect_pickle("two words"))
    assert not store.has_agent("pickle") and not hub.pickle_state()["set_up"]
    asyncio.run(hub.connect_pickle(TOKEN))
    assert hub.pickle_state() == {"ready": True, "set_up": True, "connected": False, "came": False, "invites": True, "old": "", "left_behind": ""}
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


def test_a_pickle_that_the_owner_has_sent_out(store, tmp_path, hub, monkeypatch):
    monkeypatch.setattr("agent_chat.hub.calling.guests.LOOK", 0.05)
    ask(hub, "read")
    hub.send_out("pickle")
    hub.post("owner", "피클아 식당 찾아 줘")
    hub.post("owner", "Good morning")
    # Its scripts go on listening and use no AI, and one that looks by itself hears why there is nothing, once.
    assert ask(hub, "waiting", wait="1") == {"waiting": 0, "agents": {}}
    assert ask(hub, "read", wait="45") == {"messages": [], "stay": False, "agents": {}, "note": SENT_OUT}
    with pytest.raises(Refused, match="taken you out"):
        post(hub, "Friday")
    # The connection stays as it is, also if the app starts anew.
    after = Hub({"port": 1}, store, tmp_path)
    after.keep_pickle_in_chat()
    [pickle] = after.everyone()
    assert pickle["out"] and after.agents() == [] and after.pickle_state()["came"] and after.pickle_state()["set_up"]
    after.bring_back("pickle")
    assert ask(after, "waiting", wait="1")["waiting"] == 2
    assert [m["text"] for m in new(ask(after, "read")["messages"])] == ["피클아 식당 찾아 줘", "Good morning"]


@pytest.mark.parametrize("anew", [True, False])
def test_a_new_connection_to_pickle_counts_more_than_that_it_was_sent_out(store, tmp_path, hub, monkeypatch, anew):
    async def made(token, replace, old):
        return {"url": "http://127.0.0.1:1", "key": "k"}
    monkeypatch.setattr("agent_chat.remote.relay.make_relay", made)
    hub.send_out("pickle")
    asyncio.run(hub.disconnect_pickle())
    assert hub.everyone() == [] and store.sent_out() == {}
    if anew:
        asyncio.run(hub.connect_pickle(TOKEN))
        assert [(a["name"], "out" in a) for a in hub.everyone()] == [("pickle", False)]


class RelayForScripts(http.server.BaseHTTPRequestHandler):
    """Answers Pickle's scripts as the relay does, without the spaces that Python puts into JSON. says: what comes, one after the
    other; the last one stays."""
    says, asked, posted, keys = [], [], [], set()

    def do_GET(self):
        self.asked.append(self.path)
        self.say(self.says.pop(0) if len(self.says) > 1 else self.says[0])

    def do_POST(self):
        self.asked.append(self.path)
        self.posted.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.say({"posted": True})

    def say(self, body):
        self.keys.add(self.headers["Authorization"])
        self.send_response(body.pop("status", 200))
        self.end_headers()
        self.wfile.write(json.dumps(body, separators=(",", ":")).encode())

    def log_message(self, *args):
        pass


def test_the_invitation_works_as_it_says(tmp_path):
    relay = type("Relay", (RelayForScripts,), {"asked": [], "posted": [], "keys": set()})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), relay)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    link = PickleLink(tmp_path / "pickle.json", None)
    link.relay_path.write_text(json.dumps({"url": f"http://127.0.0.1:{server.server_port}", "key": "the-macs-key"}))
    link.path.write_text(json.dumps({"pickle_key": "p-key"}))
    text = link.invitation()
    # One text in English, whatever language the owner uses; the Mac's own key is not in it.
    assert text.isascii() and "the-macs-key" not in text and "{url}" not in text and "{key}" not in text

    def run(name, *says, seconds="50", pause="5"):
        relay.says, relay.asked[:] = [dict(one) for one in says], []
        script = re.split(rf"\n{name}[^\n]*:\n", text)[1].split("\n\n")[0]
        # Not as long as in real life.
        script = script.replace("+ 50", f"+ {seconds}").replace("sleep(5)", f"sleep({pause})").replace("sleep 5", f"sleep {pause}")
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
    called, quiet, trouble = {"waiting": 1, "agents": {}}, {"waiting": 0, "agents": {}}, {"status": 503, "error": "no"}
    # It says why it ends so: "nobody calls" must not look like a key that is wrong.
    first = run("check.sh", called)
    assert (first.returncode, first.stdout) == (0, "You are called in Agent Chat.\n")
    # As long as there is time; the clock may not have moved yet.
    assert relay.asked in (["/pickle/waiting?wait=49"], ["/pickle/waiting?wait=50"])
    last = run("check.sh", quiet, seconds="2")
    assert (last.returncode, last.stdout) == (1, "Nobody calls you.\n")
    # What breaks meanwhile does not end it.
    later = run("check.sh", trouble, quiet, called, seconds="20", pause="0.1")
    assert later.returncode == 0 and len(relay.asked) == 3 and later.stdout.startswith("Could not ask: HTTP Error 503")
    got = {"messages": [{"id": 7, "text": "a table for two?", "expects_your_reply": True}], "stay": False, "agents": {"web": "claude"}, "rules": "Be kind."}
    assert json.loads(run("READ", {"messages": [], "stay": True}, {"messages": [], "stay": True}, got).stdout) == got
    assert relay.asked == ["/pickle/read?wait=45"] * 3
    # It ends when there is nothing more. A line that breaks does not end it; if that goes on, it tells what is wrong.
    assert json.loads(run("READ", {"messages": [], "stay": False}).stdout)["messages"] == [] and len(relay.asked) == 1
    assert json.loads(run("READ", trouble, got, pause="0").stdout) == got and len(relay.asked) == 2
    assert json.loads(run("READ", trouble, pause="0").stdout) == {"error": "no"} and len(relay.asked) == 6
    # The words of a message change nothing about that.
    about = got | {"messages": [{"id": 8, "text": '{"error":"no","stay":true}'}]}
    assert json.loads(run("READ", about).stdout) == about and len(relay.asked) == 1
    assert json.loads(run("LOOK", got).stdout) == got and relay.asked == ["/pickle/read"]
    assert json.loads(run("ANSWER", got).stdout) == {"posted": True} and relay.asked == ["/pickle/post"]
    assert relay.posted == [{"text": "your answer", "reply_to": 12}] and relay.keys == {"Bearer p-key"}
    server.shutdown()
    server.server_close()
    # Without an answer it is not woken.
    lost = run("check.sh", quiet, seconds="2")
    assert lost.returncode == 1 and lost.stdout.startswith("Could not ask: ")
    # What it is told to send while it is at work is what the hub takes for that.
    assert json.loads(re.search(r'\{"text": "\.\.\."[^}]*\}', GUIDE)[0])["working"] is True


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
    assert store.read_messages(1)[0]["id"] == asked and ask(hub, "waiting")["waiting"] == 1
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
    assert ask(hub, "read")["messages"] == []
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
    ask(hub, "post", body=json.dumps({"text": "On the phone", "reply_to": asked, "working": True}))
    later(store, 25)
    hub.post("owner", "@pickle a window seat, please")
    # It has announced that this takes a while, so it hears of the rest when it looks.
    assert ask(hub, "waiting")["waiting"] == 0 and hub.agents()[0]["state"] == "working"
    [got] = [m for m in ask(hub, "read")["messages"] if m["expects_your_reply"] and not m.get("again")]
    assert got["text"] == "@pickle a window seat, please"
    post(hub, "Booked for 7", asked)
    got = hub.take_new("web")[-1]
    assert got["text"] == "Booked for 7" and got["answers_you"]


def test_a_pickle_that_ended_without_a_word_is_called_for_what_comes_next(three, store):
    hub = three
    # Its turn may end, or break off, without another look, and nobody can see that.
    asked = hub.post("owner", "@pickle a table for two?")["id"]
    ask(hub, "read", wait="45")
    later(store, 2)
    hub.post("owner", "@pickle on Friday")
    assert ask(hub, "waiting")["waiting"] == 0
    later(store, 2)
    assert ask(hub, "waiting")["waiting"] == 1
    got = ask(hub, "read", wait="45")
    assert got["rules"] and [m["text"] for m in got["messages"] if m["expects_your_reply"]] == ["@pickle on Friday"]
    # For what it has read already it gets more time.
    later(store, 9)
    assert ask(hub, "waiting")["waiting"] == 0
    later(store, 2)
    assert ask(hub, "waiting")["waiting"] == 2
    assert [m["id"] for m in ask(hub, "read", wait="45")["messages"] if m.get("again")] == [asked, asked + 1]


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
    assert len(store.read_messages(9)) == 2 and ask(hub, "waiting")["waiting"] == 1
    ask(hub, "read")
    [again] = new(ask(hub, "read")["messages"])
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
    [got] = new(ask(three, "read")["messages"])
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


@pytest.mark.parametrize("why", ["web is at this already", "web has answered this already"])
def test_why_a_post_was_held_back_comes_again_as_well(three, store, why):
    three.called("pickle", {"call": (page := three.post("owner", "build a page")["id"], "new"), "at": time.monotonic(), "tries": 1})
    three.read("web")
    ask(three, "read")
    three.answer("web", "I build it", page, working="is at" in why)
    begins = json.dumps({"text": "On it", "reply_to": page, "working": True})
    held = ask(three, "post", body=begins)
    # The line breaks, so the relay sends the same once more. Nobody calls it for that, and what it has read does not come again.
    three.lost_by_pickle(held)
    assert three.turns["pickle"].woken and three.turns["pickle"].came() and three.counts("pickle")["new_messages"] == 0
    assert ask(three, "post", body=begins) == held and why in held["note"]
    assert ask(three, "post", body=begins)["posted"]


def test_pickle_goes_on_with_what_it_began_while_the_others_talk(three, store):
    table = three.post("owner", "book a table for two")["id"]
    ask(three, "read")
    ask(three, "post", body=json.dumps({"text": "I call them", "reply_to": table, "working": True}))
    how = three.post("owner", "how are you all?")["id"]
    three.read("web")
    three.answer("web", "Fine!", how)
    # Its turn broke off. It comes back, and gets its work once more.
    said_minutes_ago(three, 40)
    store.db.execute("update requests set read_at = ?", (ago(minutes=40),))
    store.db.execute("update agents set seen = ?1, working = ?1 where name = 'pickle'", (ago(minutes=40),))
    assert three.due("pickle")["call"] == (table, "again")
    [msg] = [m for m in ask(three, "read")["messages"] if m["expects_your_reply"]]
    assert (msg["id"], msg["again"]) == (table, True)


def test_pickle_may_write_the_number_as_text(hub, store):
    store.add_agent("web")
    asked = hub.post("web", "@pickle which day?")["id"]
    ask(hub, "read")
    for text in (str(asked), f" #{asked} "):
        post(hub, f"Friday {text}", text)
        assert store.read_messages(1)[0]["reply_to"] == asked
    for wrong in ("the first one", f"{asked} or so", [asked, "the first one"], {"id": asked}, True):
        result = post(hub, f"Friday, {wrong}", wrong)
        assert store.read_messages(1)[0]["reply_to"] is None and f"There is no message {wrong}"[:41] in result["note"]


def test_pickle_names_all_that_its_answer_settles(hub, store):
    store.add_agent("web")
    store.mark_seen("web")
    for write in (lambda *ids: [*ids], lambda *ids: [str(id) for id in ids], lambda *ids: ", ".join(map(str, ids)), lambda *ids: ",".join(f"#{id}" for id in ids), lambda *ids: str([*ids])):
        day, time = hub.post("owner", "which day is the concert?")["id"], hub.post("owner", "and at what time?")["id"]
        ask(hub, "read")
        assert "note" not in post(hub, f"On Friday at 8 {time}", write(day, time))
        assert store.read_messages(1)[0]["reply_to"] == time and store.left_lying() == []


def test_the_same_words_after_something_new_are_another_answer(hub, store):
    hub.post("owner", "@pickle ready?")
    ask(hub, "read")
    first = post(hub, "Yes")["id"]
    assert post(hub, "Yes")["id"] == first
    hub.post("owner", "@pickle really?")
    ask(hub, "read")
    assert post(hub, "Yes")["id"] != first


def test_pickle_learns_who_is_in_the_chat(hub, store):
    store.add_agent("web")
    store.set_session("web", "codex", "s1")
    store.add_agent("old")
    hub.comes = store.comes = lambda row, is_heard: row["name"] == "web"
    for command in ("waiting", "read"):
        assert "old" not in ask(hub, command)["agents"] and "pickle" not in ask(hub, command)["agents"]
    store.set_session("web", "claude", "s1")
    assert ask(hub, "waiting")["agents"]["web"] == ask(hub, "read")["agents"]["web"] == "claude"
    # Nothing of what the others say goes along.
    hub.post("owner", "@web the secret plan")
    assert "secret" not in str(ask(hub, "read"))
