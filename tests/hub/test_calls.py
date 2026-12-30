"""Whom the hub calls and when, and what it says if no answer comes."""
import asyncio
import json
import os
import time
from datetime import UTC, datetime, timedelta

import pytest
from helpers import (
    FakeLink,
    call_muse,
    command,
    end_turn,
    last,
    later,
    leave,
    new,
    read_minutes_ago,
    said_minutes_ago,
    woken_for,
)
from version1 import call_tool

import agent_chat.agents.guests.pickle
import agent_chat.chat.lines
import agent_chat.hub
import agent_chat.remote.phone
import agent_chat.remote.relay
import agent_chat.server.page
import agent_chat.server.run
from agent_chat.agents.guests.muse import TURN_SECONDS
from agent_chat.chat.clock import ago
from agent_chat.chat.lines import CLEARED, GONE, NOT_COMING, SILENT
from agent_chat.hub import Hub
from agent_chat.store import Refused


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


def test_muse_is_in_the_chat_while_it_is_paired(store, tmp_path):
    hub = Hub({"port": 1}, store, tmp_path)
    hub.link = FakeLink()
    store.add_message("owner", "before")
    hub.keep_muse_in_chat()
    [muse] = hub.agents()
    assert muse["name"] == "muse" and "muse" in muse["aliases"] and muse["state"] == "listening" and "note" not in muse
    assert command(hub, "chat.read")["messages"] == []
    # A short drop is not worth a word; a long one is, and so is a pairing removed in the Muse app.
    hub.link.connected = False
    hub.keep_muse_in_chat()
    assert "note" not in hub.agents()[0] and hub.agents()[0]["state"] == "listening"
    hub.linked_at -= 61
    assert "internet" in hub.agents()[0]["note"] and hub.agents()[0]["state"] == "away"
    hub.link.paired = False
    hub.keep_muse_in_chat()
    assert "not connected" in hub.agents()[0]["note"]
    asyncio.run(hub.disconnect_muse())
    hub.keep_muse_in_chat()
    assert hub.agents() == []


def test_a_muse_that_the_owner_has_sent_out(store, tmp_path):
    hub = Hub({"port": 1}, store, tmp_path)
    called = []

    async def wake(on_end):
        called.append(on_end)
        return True
    hub.link = FakeLink(wake)
    hub.keep_muse_in_chat()
    hub.post("owner", "@muse draw a cat")
    asyncio.run(hub.call_all())
    assert len(called) == 1
    hub.send_out("muse")
    # What it writes at the end of that turn stays outside as well.
    called[0]("A cat.")
    hub.post("owner", "뮤즈야 강아지도 그려 줘")
    hub.keep_muse_in_chat()
    asyncio.run(hub.call_all())
    assert len(called) == 1 and [m["sender"] for m in store.read_messages(9)] == ["owner", "owner"]
    with pytest.raises(Refused, match="taken you out"):
        command(hub, "chat.read")
    # The pairing stays, also if the app starts anew.
    after = Hub({"port": 1}, store, tmp_path)
    after.link, after.paired = hub.link, True
    after.keep_muse_in_chat()
    [muse] = after.everyone()
    assert muse["out"] and muse["paired"] and after.agents() == []
    after.bring_back("muse")
    asyncio.run(after.call_all())
    assert len(called) == 2 and [m["text"] for m in command(after, "chat.read")["messages"]][-1] == "뮤즈야 강아지도 그려 줘"


def test_a_new_pairing_counts_more_than_that_muse_was_sent_out(store, tmp_path):
    hub = Hub({"port": 1}, store, tmp_path)
    hub.link = FakeLink()
    hub.keep_muse_in_chat()
    hub.send_out("muse")
    asyncio.run(hub.disconnect_muse())
    assert hub.everyone() == []
    hub.keep_muse_in_chat()
    hub.link.paired = hub.link.connected = True
    hub.keep_muse_in_chat()
    assert [(a["name"], "out" in a) for a in hub.everyone()] == [("muse", False)]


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
    later(hub, 400)
    assert hub.due("muse") is None
    read_minutes_ago(store, "muse")
    assert woken_for(hub) == (lost, "again")
    [msg] = command(hub, "chat.read")["messages"]
    assert msg["id"] == lost and msg["again"] and msg["expects_your_reply"] != (kind == "answer")
    # Only once. But when the owner then tells Muse to look at the chat, it finds what still waits.
    later(hub, 400)
    read_minutes_ago(store, "muse")
    assert hub.due("muse") is None
    [msg] = command(hub, "chat.read")["messages"]
    assert msg["id"] == lost and msg["again"]


def test_what_the_owner_says_to_everyone_calls_each_until_one_has_it(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.mark_seen("alpha")
    page = hub.post("owner", "build me a page")["id"]
    assert woken_for(hub) == hub.call_for("alpha") == (page, "new")
    # To read it is not to take it.
    assert hub.read("alpha")[0]["also_for"] == ["muse"] and woken_for(hub) == (page, "new")
    hub.answer("alpha", "I build it", page, working=True)
    assert hub.due("muse") is None and store.owed_to_owner() == {"alpha": [page]}
    # Muse would do the same, and hears that alpha is at it.
    assert not command(hub, "chat.read")["messages"][0]["expects_your_reply"]
    assert "alpha is at this already" in command(hub, "chat.post", text="I do it", reply_to=page, working=True)["note"]


def test_what_all_leave_to_each_other_goes_to_one_and_then_the_owner_hears_it(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.mark_seen("alpha")
    trip = hub.post("owner", "how much are three nights in Tokyo?")["id"]
    call_muse(hub)
    command(hub, "chat.read")
    hub.called("alpha", hub.due("alpha"))
    hub.read("alpha")
    end_turn(hub, "alpha has it")
    hub.tell_who_waits()
    # alpha is still at it.
    assert store.owed_to_owner() == {}
    hub.turn_over("alpha", "Three nights are about 900 dollars, with the flight and a hotel near the station.")
    hub.tell_who_waits()
    assert store.owed_to_owner() == {"alpha": [trip]} and hub.due("muse") is None
    assert hub.due("alpha")["call"] == (trip, "again")
    [msg] = hub.read("alpha")
    assert msg["again"] and msg["expects_your_reply"]
    hub.turn_over("alpha", "")
    hub.tell_who_waits()
    hub.tell_who_waits()
    assert (last(store)["text"], last(store)["reply_to"], last(store)["news"]) == (SILENT.format("alpha"), trip, True)
    assert len(store.read_messages(9)) == 2


# Whether something asks for work cannot be told by its words.
@pytest.mark.parametrize("text", ["can someone fix the login?", "merge the PR", "커밋하고 푸시해", "로그인이 안됩니다", "the login page is all white"])
def test_what_nobody_took_outlives_the_answers_to_what_was_said_after_it(store, muse_hub, text):
    hub, hub.link = muse_hub, FakeLink()
    store.mark_seen("alpha")
    login, hello = hub.post("owner", text)["id"], hub.post("owner", "and good morning by the way")["id"]
    hub.read("alpha")
    call_muse(hub)
    command(hub, "chat.read")
    command(hub, "chat.post", text="Good morning!", reply_to=hello)
    end_turn(hub, "")
    hub.turn_over("alpha", "That is for the others")
    hub.tell_who_waits()
    assert hub.due("alpha")["call"] == (login, "again") and hub.due("muse") is None
    # If that one does not do it either, the owner hears it.
    hub.called("alpha", hub.due("alpha"))
    hub.read("alpha")
    hub.turn_over("alpha", "")
    hub.tell_who_waits()
    assert (last(store)["text"], last(store)["reply_to"]) == (SILENT.format("alpha"), login)


def test_who_was_busy_still_gets_a_request_that_nobody_took(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.mark_seen("alpha")
    login, hello = hub.post("owner", "커밋하고 푸시해")["id"], hub.post("owner", "I am tired today")["id"]
    call_muse(hub)
    command(hub, "chat.read")
    command(hub, "chat.post", text="Get some rest!", reply_to=hello)
    said_minutes_ago(hub, 25)
    assert hub.due("alpha")["call"] == (login, "new")
    assert {m["id"]: m["expects_your_reply"] for m in new(hub.read("alpha"))} == {login: True, hello: False}


def test_an_answer_names_all_that_it_settles(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.mark_seen("alpha")
    rain, bike = hub.post("owner", "does it rain tomorrow?")["id"], hub.post("owner", "I want to take the bike")["id"]
    hub.read("alpha")
    call_muse(hub)
    command(hub, "chat.read")
    end_turn(hub, "")
    sent = hub.answer("alpha", "Yes, from noon on", f"{rain},{bike}")
    assert (last(store)["reply_to"], sent.get("note")) == (bike, None)
    hub.turn_over("alpha", "")
    hub.tell_who_waits()
    assert store.left_lying() == [] and hub.due("alpha") is hub.due("muse") is None and last(store)["sender"] == "alpha"
    # The same for what was asked of it by name, and for work that it takes on.
    login, today = hub.post("owner", "@alpha fix the login")["id"], hub.post("owner", "@alpha it has to be today")["id"]
    hub.read("alpha")
    assert "note" not in hub.answer("alpha", "It works again", [login, today]) and store.unanswered("alpha") == []
    page, soon = hub.post("owner", "build me a page")["id"], hub.post("owner", "I need it soon")["id"]
    hub.read("alpha")
    hub.answer("alpha", "I build it", f"{page}, {soon}", working=True)
    assert [store.taken_by(id, "muse") for id in (page, soon)] == ["alpha", "alpha"] and hub.due("muse") is None
    assert "alpha is at this already" in hub.answer("muse", "I do it", [page, soon], working=True)["note"]


@pytest.mark.parametrize("ids", ["both", "the last"])
def test_what_an_answer_has_settled_as_well_does_not_come_again(store, muse_hub, ids):
    hub = muse_hub
    store.mark_seen("alpha")
    login, how = hub.post("owner", "fix the login")["id"], hub.post("owner", "and how are you?")["id"]
    hub.read("alpha")
    hub.answer("alpha", "Fine, and the login works", [login, how] if ids == "both" else how)
    hub.session_over("alpha")
    hub.tell_who_waits()
    assert store.left_lying() == [] and hub.call_for("alpha") is None


def test_an_answer_settles_only_what_its_reader_asked(store, muse_hub):
    hub = muse_hub
    store.add_agent("beta")
    for name in ("alpha", "beta"):
        store.mark_seen(name)
    logo, page = hub.post("beta", "@alpha which logo?")["id"], hub.post("owner", "@alpha which page?")["id"]
    hub.read("alpha")
    # beta does not get what goes to the owner.
    assert f"Still waiting for your answer: {logo}." in hub.answer("alpha", "The first of both", [logo, page])["note"]
    assert last(store)["reply_to"] == page and last(store)["answers"] == []
    # Nor does the owner get what goes to beta. It hears so, and only once.
    hello, port = hub.post("owner", "how are you all?")["id"], hub.post("beta", "@alpha which port?")["id"]
    hub.read("alpha")
    note = hub.answer("alpha", "8000, and I am fine", [hello, port])["note"]
    assert f"This went to beta only. Answer {hello} by itself." in note and "Nobody has answered" not in note
    assert last(store)["answers"] == ["beta"] and [m["id"] for m in store.left_lying()] == [hello]
    assert "note" not in hub.answer("alpha", "I am fine") and last(store)["reply_to"] == hello


@pytest.mark.parametrize("goes", ["it leaves", "it is taken off the list"])
@pytest.mark.parametrize("has_read", [True, False])
def test_what_one_had_begun_that_is_gone_for_good_goes_to_another(store, muse_hub, goes, has_read):
    hub, hub.link = muse_hub, FakeLink()
    store.mark_seen("alpha")
    page, done = hub.post("owner", "build me a page")["id"], hub.post("owner", "and draw a cat")["id"]
    hub.read("alpha")
    if has_read:
        call_muse(hub)
        command(hub, "chat.read")
        end_turn(hub, "")
    hub.answer("alpha", "I do both", [page, done], working=True)
    hub.answer("alpha", "Here is the cat", done)
    assert hub.due("muse") is None
    (store.leave if goes == "it leaves" else store.remove_agent)("alpha")
    hub.scored.clear()
    hub.tell_who_waits()
    assert hub.due("muse")["call"] == (page, "again" if has_read else "new")
    # Not what it has done.
    assert {m["id"]: m["expects_your_reply"] for m in new(hub.read("muse"))} == ({page: True} if has_read else {page: True, done: False})


def test_what_the_owner_has_stopped_goes_to_nobody_but_the_one_they_ask(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.mark_seen("alpha")
    page = hub.post("owner", "build me a page")["id"]
    hub.read("alpha")
    hub.answer("alpha", "I build it", page, working=True)
    # As when the owner stops it.
    store.drop("alpha")
    hub.tell_who_waits()
    assert hub.due("muse") is None
    again = hub.post("owner", "@muse can you build it?")["id"]
    call_muse(hub)
    command(hub, "chat.read")
    # alpha is not at it any more, so nobody is told to leave it to alpha.
    assert command(hub, "chat.post", text="I build it", reply_to=[page, again], working=True)["posted"]
    assert store.message(page)["taken"] == "muse"


def test_the_owner_hears_that_the_one_that_took_it_is_gone(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.mark_seen("alpha")
    page = hub.post("owner", "build me a page")["id"]
    hub.read("alpha")
    hub.answer("alpha", "I build it", page, working=True)
    store.set_process("alpha", 999999)
    hub.tell_who_waits()
    # What it had begun may be half done, so nobody else goes on with it unasked.
    assert (last(store)["text"], last(store)["reply_to"]) == (NOT_COMING.format("alpha"), page) and hub.due("muse") is None


def test_a_post_sent_twice_over_a_bad_connection_appears_once(store, muse_hub):
    asked = store.add_message("alpha", "@muse draw a cat")["id"]
    first = command(muse_hub, "chat.post", text="the cat", reply_to=asked)
    assert command(muse_hub, "chat.post", text="the cat", reply_to=asked) == first
    command(muse_hub, "chat.post", text="another cat", reply_to=asked)
    assert [m["text"] for m in store.read_messages(9)] == ["@muse draw a cat", "the cat", "another cat"]
    # Also to somebody who is not there. Once that one has come, it is on purpose.
    sent = command(muse_hub, "chat.post", text="@alpha is it good?")
    assert sent["not_listening"] == ["alpha"] and command(muse_hub, "chat.post", text="@alpha is it good?") == sent
    store.mark_seen("alpha")
    assert command(muse_hub, "chat.post", text="@alpha is it good?")["id"] > sent["id"]


@pytest.mark.parametrize("ids", [True, None, 0])
def test_a_post_that_is_sent_again_to_a_hub_that_has_just_started_appears_once(store, muse_hub, tmp_path, ids):
    cat, dog = (store.add_message("alpha", f"@muse draw a {pet}")["id"] for pet in ("cat", "dog"))
    command(muse_hub, "chat.read")

    def post(hub=None, text="Done", **more):
        hub = hub or Hub({"port": 1}, store, tmp_path)
        return command(hub, "chat.post", text=text, **({"reply_to": cat} if ids else {"reply_to": ids}) | more)["id"]
    begun = post(muse_hub, working=True)
    assert post(working=True) == begun
    # The same words as the result are another post, and so is all else.
    first = post()
    assert first > begun and post() == first
    other = post(text="Here is the cat")
    assert other > first and post(text="Here is the cat", reply_to=dog) > other
    again = post()
    store.db.execute("update messages set at = ?", (ago(minutes=6),))
    later = post()
    assert later > again
    hub = Hub({"port": 1}, store, tmp_path)
    command(hub, "chat.read")
    assert post(hub) > later


def test_a_wake_lost_with_the_connection_goes_out_again_soon(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.add_message("alpha", "@muse draw a cat")
    hub.turns["muse"].woken = hub.due("muse")
    later(hub, 65)
    assert hub.due("muse") is None
    hub.link.since = time.monotonic() - 30
    hub.turns["muse"].woken = hub.due("muse")
    assert hub.turns["muse"].woken["tries"] == 2 and hub.due("muse") is None


def test_muse_paired_again_is_called_at_once(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    hub.turns["muse"].woken, hub.turns["muse"].refused, hub.turns["muse"].retry_at = {"call": (9, "new"), "at": time.monotonic(), "tries": 3}, 5, time.monotonic() + 600
    hub.keep_muse_in_chat()
    store.add_message("alpha", "@muse draw a cat")
    assert hub.due("muse") and hub.turns["muse"].retry_at == 0 and hub.agents()[1]["state"] == "listening"


def test_what_was_for_muse_goes_to_nobody_once_it_left(store, muse_hub):
    store.add_message("owner", "@muse draw a cat")
    store.remove_agent("muse")
    assert muse_hub.counts("alpha") == {"new_messages": 0, "expecting_your_reply": 0}


def test_muse_paired_again_skips_what_is_long_over(store, muse_hub):
    old = store.add_message("alpha", "@muse draw a cat")["id"]
    store.db.execute("update messages set at = '2026-01-01T00:00:00+00:00' where id = ?", (old,))
    muse_hub.link = FakeLink()
    muse_hub.keep_muse_in_chat()
    assert muse_hub.due("muse") is None
    recent = store.add_message("alpha", "@muse and a dog")["id"]
    muse_hub.keep_muse_in_chat()
    assert woken_for(muse_hub) == (recent, "new")


def test_one_wake_covers_all_that_waits(store, muse_hub):
    hub = muse_hub
    assert hub.due("muse") is None
    store.add_message("alpha", "a note for nobody")
    assert hub.due("muse") is None
    first = store.add_message("alpha", "@muse draw a cat")["id"]
    assert woken_for(hub) == (first, "new")
    # Muse was woken and has not come yet: a second message waits for the same visit.
    hub.turns["muse"].woken = hub.due("muse")
    store.add_message("alpha", "@muse and a dog")
    assert hub.due("muse") is None
    # It never comes: again after ten minutes and an hour, and by then everyone is told.
    for tries, gap in ((2, 601), (3, 3601)):
        assert not hub.stays_away("muse")
        later(hub, gap)
        hub.turns["muse"].woken = hub.due("muse")
        assert hub.turns["muse"].woken["tries"] == tries
        assert hub.due("muse") is None
    later(hub, 3601)
    assert hub.stays_away("muse") and hub.due("muse") is None
    # A new message gets its own try.
    store.add_message("alpha", "@muse still there?")
    assert hub.due("muse")["tries"] == 4
    command(hub, "chat.read")
    assert not hub.stays_away("muse")


def test_muse_is_not_woken_while_it_is_there(store, muse_hub):
    hub = muse_hub
    command(hub, "chat.read")
    store.add_message("alpha", "@muse draw a cat")
    # Between two calls of one turn.
    later(hub, 5)
    assert hub.due("muse") is None
    # Done with all it had, it may be called again sooner.
    hub.turns["muse"].done = True
    assert hub.due("muse")
    hub.turns["muse"].done = False
    # It took a request and is drawing.
    command(hub, "chat.read")
    store.add_message("alpha", "@muse and a dog")
    later(hub, 60)
    assert hub.due("muse") is None
    # Once it has answered, the next message wakes it at once.
    store.add_message("muse", "here is the cat")
    assert hub.due("muse")


def test_what_wakes_muse(store, muse_hub):
    hub = muse_hub
    hello = store.add_message("owner", "hello")["id"]
    assert woken_for(hub) == (hello, "new")
    # Muse may say hello as well, but not when that is long over; also once alpha is taken off the list.
    store.add_message("alpha", "hi", hello)
    assert woken_for(hub) == (hello, "new")
    store.db.execute("update messages set at = ?", (ago(minutes=11),))
    hub.scored.clear()
    assert hub.due("muse") is None
    store.remove_agent("alpha")
    assert hub.due("muse") is None
    # Alone in the chat, Muse is called however long the Mac was offline.
    old = store.add_message("owner", "draw a cat")["id"]
    store.db.execute("update messages set at = ?", ((datetime.now(UTC) - timedelta(hours=5)).isoformat(),))
    assert woken_for(hub) == (old, "new")
    store.add_agent("alpha")
    named = store.add_message("owner", "muse, look")["id"]
    for _ in range(60):
        store.add_message("alpha", "a note")
    assert woken_for(hub) == (named, "new")
    # Read but left unanswered for five minutes.
    command(hub, "chat.read")
    later(hub, 400)
    assert hub.due("muse") is None
    read_minutes_ago(store, "muse")
    assert woken_for(hub) == (named, "again")
    # An answer to its own question wakes it too.
    store.add_message("muse", "@alpha which color?")
    question = store.read_messages(1)[0]["id"]
    answer = store.add_message("alpha", "blue")["id"]
    assert woken_for(hub) == (answer, "new")
    # The next thing alpha says may belong to it, as with every agent. What it reports after that does not, but a second
    # answer to the question does.
    store.add_message("alpha", "or green")
    store.mark_read("muse")
    store.add_message("alpha", "tests pass")
    store.add_message("alpha", "committed")
    assert hub.due("muse") is None
    more = store.add_message("alpha", "dark blue, to be exact", question)["id"]
    assert woken_for(hub) == (more, "new")


def test_a_wake_that_fails_is_tried_again_and_none_goes_out_without_a_connection(store, muse_hub, monkeypatch):
    hub, results, tried = muse_hub, [False, True], []

    async def wake(on_end):
        tried.append(hub.link.connected)
        return results.pop(0)

    clock, passes = [1000.0], []
    monkeypatch.setattr("agent_chat.hub.calling.calls.time", type("Clock", (), {
        "monotonic": staticmethod(lambda: clock[0]), "time": staticmethod(lambda: clock[0])}))

    async def nap(seconds):
        # Each pass of the loop is 20 seconds here; the connection comes up after two.
        clock[0] += 20
        passes.append(len(tried))
        hub.link.connected = len(passes) >= 2
        hub.stopping = len(passes) == 8

    hub.link = FakeLink(wake)
    hub.link.connected = False
    monkeypatch.setattr(hub, "anything", nap)
    call = store.add_message("alpha", "@muse draw a cat")["id"]
    asyncio.run(hub.keep_calling())
    assert tried == [True, True] and passes == [0, 0, 1, 1, 2, 2, 2, 2]
    assert hub.turns["muse"].woken["call"] == (call, "new")

    # Refused again and again, everyone is told that Muse does not come.
    hub.turns["muse"].woken, hub.stopping = None, False
    results.extend([False] * 9)
    passes.clear()
    asyncio.run(hub.keep_calling())
    assert hub.turns["muse"].refused >= 3 and hub.stays_away("muse")
    muse = hub.agents()[1]
    assert muse["state"] == "away" and "Muse app" in muse["note"]


def test_pairing_anew_during_a_wake_lets_the_call_go_out_again(store, muse_hub, monkeypatch):
    hub, tried = muse_hub, []

    async def wake(on_end):
        tried.append(1)
        if len(tried) == 1:
            hub.turns["muse"].woken = None
        return True

    async def nap(seconds):
        hub.stopping = len(tried) >= 2

    hub.link = FakeLink(wake)
    monkeypatch.setattr(hub, "anything", nap)
    store.add_message("alpha", "@muse draw a cat")
    asyncio.run(hub.keep_calling())
    assert len(tried) == 2 and hub.turns["muse"].woken["tries"] == 1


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
    assert (note["sender"], note["text"], note["reply_to"]) == ("Agent Chat", SILENT.format("Muse"), asked)
    assert note["answers"] == ["alpha"]
    assert hub.counts("alpha")["expecting_your_reply"] == 1
    # Said once, and the call is over.
    hub.tell_who_waits()
    assert last(store) == note and hub.due("muse") is None


def test_muse_that_goes_on_after_its_turn_seemed_over_still_gets_the_message(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    asked = store.add_message("alpha", "@muse draw a logo")["id"]
    call_muse(hub)
    end_turn(hub, "Let me check the chat.")
    [msg] = command(hub, "chat.read")["messages"]
    assert msg["id"] == asked and msg["expects_your_reply"]
    command(hub, "chat.post", text="the logo", reply_to=asked)
    assert command(hub, "chat.read")["messages"] == [] and hub.store.unanswered("muse") == []


def test_whoever_calls_again_need_not_wait_an_hour(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.add_message("alpha", "@muse draw a cat")
    for _ in range(2):
        call_muse(hub)
        end_turn(hub, "")
    later(hub, 601)
    assert hub.due("muse") is None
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
    later(hub, 9999)
    later(hub, 9999)
    assert hub.due("muse") is None
    hub.tell_who_waits()
    assert last(store)["text"] == NOT_COMING.format("Muse")


def test_silence_at_the_last_call_is_told(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.add_message("alpha", "@muse draw a cat")
    for _ in range(2):
        call_muse(hub)
        end_turn(hub, "")
    later(hub, 601)
    dog = store.add_message("owner", "muse, draw a dog")["id"]
    assert call_muse(hub)["tries"] == 3
    command(hub, "chat.read")
    end_turn(hub, "")
    assert hub.due("muse") is None
    hub.tell_who_waits()
    hub.tell_who_waits()
    assert [m["reply_to"] for m in store.read_messages(50) if m["text"] == SILENT.format("Muse")] == [dog]


def test_muse_is_not_told_that_a_session_left_with_its_result(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.mark_seen("alpha")
    logo = store.add_message("alpha", "@muse draw a logo")["id"]
    command(hub, "chat.read")
    command(hub, "chat.post", text="Here it is. Want any changes?", reply_to=logo)
    hub.take_new("alpha")
    store.set_process("alpha", 2 ** 22 + 1)
    leave(store, "alpha")
    hub.tell_who_waits()
    later(hub, 1000)
    assert last(store)["sender"] == "muse" and hub.due("muse") is None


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


def test_an_answer_after_a_look_at_the_history_only_counts_too(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    asked = store.add_message("alpha", "@muse which color goes with green?")["id"]
    call_muse(hub)
    command(hub, "chat.history")
    end_turn(hub, "Orange.")
    assert last(store)["text"] == "Orange." and last(store)["reply_to"] == asked and hub.due("muse") is None


def test_muse_that_never_looks_is_called_twice_and_then_everyone_who_asked_hears_it(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    asked = store.add_message("alpha", "@muse draw a cat")["id"]
    call_muse(hub)
    end_turn(hub, "")
    assert call_muse(hub) and hub.turns["muse"].woken["tries"] == 2
    owner = store.add_message("owner", "muse, are you there?")["id"]
    later(hub, 181)
    # Its turn goes on, so it may still come.
    hub.tell_who_waits()
    assert last(store)["id"] == owner
    end_turn(hub, "")
    hub.tell_who_waits()
    notes = store.read_messages(2)
    assert [(n["sender"], n["text"], n["reply_to"]) for n in notes] == [
        ("Agent Chat", NOT_COMING.format("Muse"), asked), ("Agent Chat", NOT_COMING.format("Muse"), owner)]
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
        assert last(store)["text"] == NOT_COMING.format("Muse") and len(store.read_messages(9)) == 2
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
    later(hub, 400)
    hub.tell_who_waits()
    assert last(store)["reply_to"] == dog
    hub.link.connected = True
    assert woken_for(hub) == (dog, "again")


def test_what_muse_read_before_the_mac_slept_calls_it_again(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    asked = store.add_message("alpha", "@muse draw a cat")["id"]
    command(hub, "chat.read")
    later(hub, 400)
    read_minutes_ago(store, "muse", 9 * 60)
    assert woken_for(hub) == (asked, "again")


def test_a_turn_whose_end_was_not_seen_does_not_keep_muse_from_being_called(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    cat = store.add_message("alpha", "@muse draw a cat")["id"]
    call_muse(hub)
    command(hub, "chat.read")
    store.add_message("alpha", "@muse and a dog")
    # Muse may be at a long job without a word.
    later(hub, TURN_SECONDS - 1)
    assert hub.due("muse") is None
    later(hub, 2)
    assert hub.due("muse")
    # Once it has answered all there was, ten seconds are enough.
    command(hub, "chat.read")
    command(hub, "chat.post", text="both", reply_to=cat + 1)
    bird = store.add_message("alpha", "@muse and a bird")["id"]
    assert hub.due("muse") is None
    later(hub, 11)
    assert woken_for(hub) == (bird, "new")


def test_who_asked_a_session_hears_that_it_left(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.add_agent("site")

    def lines():
        hub.tell_who_waits()
        texts = NOT_COMING.format("site"), GONE.format("site")
        return [(m["reply_to"], m["answers"]) for m in store.read_messages(50) if m["text"] in texts]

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
    store.set_process("site", 2 ** 22 + 1)
    assert lines() == lines() == [(port, ["alpha"]), (host, ["alpha"])]
    # The owner hears it as well.
    store.mark_seen("site")
    store.set_process("site", None)
    store.set_working("site", False)
    page = store.add_message("owner", "@site make a page")["id"]
    leave(store, "site")
    assert lines()[2:] == [(page, [])] and last(store)["news"]
    # One that has answered may go.
    store.mark_seen("site")
    store.set_process("site", None)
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
    assert lines()[3:] == [(late, ["alpha"])] and last(store)["text"] == GONE.format("site")


def test_the_owner_hears_that_a_session_left_before_its_helper_answered(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.add_agent("site")
    store.mark_seen("site")
    page = store.add_message("owner", "@site make a page")["id"]
    hub.take_new("site")
    logo = hub.answer("site", "@muse a logo please", page)["id"]
    store.set_process("site", 2 ** 22 + 1)
    leave(store, "site")
    hub.tell_who_waits()
    assert last(store)["id"] == logo
    command(hub, "chat.read")
    command(hub, "chat.post", text="the logo", reply_to=logo)
    hub.tell_who_waits()
    hub.tell_who_waits()
    assert [(m["reply_to"], m["news"]) for m in store.read_messages(50) if m["text"] == NOT_COMING.format("site")] == [(page, True)]


def test_what_was_answered_from_the_history_calls_nobody_again(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    cat = store.add_message("alpha", "@muse draw a cat")["id"]
    command(hub, "chat.history")
    assert command(hub, "chat.post", text="the cat", reply_to=cat)["waiting_for_you"] == 0
    later(hub, 1000)
    assert hub.due("muse") is None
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


def test_agents_that_wait_for_muse_hear_that_it_was_disconnected(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    read = store.add_message("alpha", "@muse draw a cat")["id"]
    command(hub, "chat.read")
    store.add_message("owner", "muse, and a dog")
    asyncio.run(hub.disconnect_muse())
    note = last(store)
    assert (note["text"], note["reply_to"], note["answers"]) == (GONE.format("Muse"), read, ["alpha"])
    assert store.read_messages(2)[0]["sender"] == "owner"
    result = hub.answer("alpha", "@muse are you there?", 0)
    assert result["not_listening"] == ["muse"] and "Settings" in result["note"]


def test_the_owners_answer_to_muse_calls_it_though_sessions_are_there(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.mark_seen("alpha")
    asked = store.add_message("owner", "muse, draw a logo")["id"]
    command(hub, "chat.read")
    command(hub, "chat.post", text="Which color?", reply_to=asked)
    later(hub, 400)
    blue = store.add_message("owner", "blue")["id"]
    store.mark_read("alpha")
    assert hub.agents()[1]["waits"] == blue and woken_for(hub) == (blue, "new")
    [msg] = command(hub, "chat.read")["messages"]
    assert msg["expects_your_reply"] and hub.agents()[1]["waits"] is None and hub.agents()[1]["owes"] == [blue]
    # What follows something that was no question is for everyone again.
    command(hub, "chat.post", text="Here it is", reply_to=blue)
    later(hub, 400)
    page = store.add_message("owner", "put it on the page")["id"]
    assert woken_for(hub) == hub.call_for("alpha") == (page, "new")


def test_who_waits_hears_of_a_crash_after_a_quick_answer(store, muse_hub, claude):
    hub = muse_hub
    store.set_process("alpha", claude.pid)
    job = store.add_message("muse", "@alpha run the long tests")["id"]
    port = store.add_message("muse", "@alpha and which port is it?")["id"]
    hub.take_new("alpha")
    hub.answer("alpha", "8000", port)
    hub.tell_who_waits()
    assert store.read_messages(1)[0]["text"] == "8000"
    claude.kill()
    claude.wait()
    store.db.execute("update agents set seen = ?", (ago(minutes=9),))
    hub.tell_who_waits()
    [note] = store.read_messages(1)
    assert (note["text"], note["reply_to"]) == (NOT_COMING.format("alpha"), job)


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


def test_what_a_session_got_alone_comes_once_more_also_when_another_one_is_there(store, muse_hub):
    hub = muse_hub
    store.add_message("owner", "good morning, I am back at noon")
    hub.take_new("alpha")
    read_minutes_ago(store, "alpha")
    # The new session does not get it any more, since alpha has read it.
    store.add_agent("beta")
    store.mark_seen("beta")
    assert [m["again"] for m in hub.take_new("alpha")] == [True]
    # Else each wait of alpha's would end with it within seconds, for half an hour.
    assert hub.counts("alpha")["expecting_your_reply"] == 0 and hub.take_new("alpha") == []


def test_silence_matters_where_somebody_waits(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    question = store.add_message("muse", "@alpha which color do you like?")["id"]
    blue = store.add_message("alpha", "blue", question)
    # Nobody asked for anything, so Muse may leave it at that.
    assert call_muse(hub)
    command(hub, "chat.read")
    end_turn(hub, "")
    hub.tell_who_waits()
    assert last(store) == blue and hub.due("muse") is None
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
        assert (last(store)["text"], last(store)["reply_to"], last(store)["answers"]) == (SILENT.format("Muse"), logo, ["alpha"])
    assert hub.due("muse") is None and len(store.read_messages(50)) == 6


def test_a_remark_that_calls_nobody_is_pointed_out(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    logo = hub.answer("muse", "@alpha here is the logo", hub.answer("alpha", "@muse draw a logo", 0)["id"])["id"]
    assert "write @muse" in hub.answer("alpha", "good, but smaller", logo)["note"]
    for text in ("@owner the logo is there", "@muse smaller, please"):
        assert "note" not in hub.answer("alpha", text, logo)
    assert "note" not in hub.answer("alpha", "done", store.add_message("owner", "a logo, please")["id"])


def test_sessions_get_a_moment_to_call_again_before_they_count_as_gone(store, muse_hub, monkeypatch):
    hub, hub.link, clock = muse_hub, FakeLink(), [1000.0]
    monkeypatch.setattr("agent_chat.hub.calling.calls.SETTLING", 15)
    monkeypatch.setattr("agent_chat.hub.calling.calls.time", type("Clock", (), {
        "monotonic": staticmethod(time.monotonic), "time": staticmethod(lambda: clock[0])}))
    told = []
    monkeypatch.setattr(hub, "tell_who_waits", lambda: told.append(clock[0]))

    async def nap(seconds):
        # The Mac sleeps for an hour after 20 seconds.
        clock[0] += 3600 if clock[0] == 1020 else 5
        hub.stopping = clock[0] > 4640

    monkeypatch.setattr(hub, "anything", nap)
    asyncio.run(hub.keep_calling())
    assert told == [1015, 1020, 4635, 4640]


@pytest.mark.parametrize("ends", ["it goes on", "nothing comes"])
def test_what_goes_on_in_the_background_is_waited_for(store, muse_hub, ends):
    hub = muse_hub
    store.mark_seen("alpha")
    asked = hub.post("owner", "@alpha run the long tests")["id"]
    hub.read("alpha")
    # Its turn is over, but the tests run on, and Claude Code goes on with it by itself once they are done.
    hub.session_over("alpha", busy=True)
    assert hub.agents()[0]["state"] == "working" and hub.call_for("alpha") is None
    if ends == "it goes on":
        hub.answer("alpha", "All 12 pass.", asked)
        hub.session_over("alpha")
        assert hub.agents()[0]["state"] == "listening" and store.owed_to_owner() == {}
        return
    # What runs may be a server that never ends.
    later(hub, 700, "alpha")
    hub.turns["alpha"].rests_at -= 700
    read_minutes_ago(store, "alpha")
    assert hub.agents()[0]["state"] == "listening" and hub.due("alpha")["call"] == (asked, "again")


def test_all_four_are_called_and_answer_in_the_same_way(store, muse_hub, tmp_path):
    (tmp_path / "pickle.json").write_text('{"url": "http://127.0.0.1:1", "key": "k"}')
    hub = muse_hub
    hub.keep_pickle_in_chat()
    hub.link = FakeLink()
    store.add_agent("beta", "codex")
    four = ["alpha", "muse", "beta", "pickle"]
    for text in ("good morning", "@all good morning", "@alpha @muse @beta @pickle good morning"):
        said = hub.post("owner", text)["id"]
        assert [hub.call_for(name) for name in four] == [(said, "new")] * 4
        for name in four:
            [got] = new(hub.read(name))
            assert got["expects_your_reply"]
        for name in four:
            assert hub.answer(name, "Good morning!", said)["posted"]
        assert store.owed_to_owner() == {}
    # What one of them asks another reaches that one alone, and its answer comes back.
    for asker, asked in zip(four, [*four[1:], four[0]]):
        question = hub.answer(asker, f"@{asked} which port?")["id"]
        assert [name for name in four if hub.call_for(name)] == [asked]
        hub.read(asked)
        hub.answer(asked, "8000", question)
        [got] = new(hub.read(asker))
        assert got["answers_you"] and got["text"] == "8000" and not any(map(hub.call_for, four))


def test_thanks_wake_nobody(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.mark_seen("alpha")
    hub.post("owner", "@alpha 고마워!")
    assert hub.counts("alpha")["expecting_your_reply"] == 0
    hub.post("owner", "다들 정말 고마워요")
    assert hub.call_for("muse") is hub.call_for("alpha") is None
    hub.post("owner", "draw a cat")
    assert hub.call_for("muse") and hub.call_for("alpha")


def test_one_that_still_waits_for_the_other_half_is_not_called_silent(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.add_agent("beta")
    for name in ("alpha", "beta"):
        store.mark_seen(name)
    hub.post("owner", "@alpha make a page, with a title of beta's and a banner of muse's")
    hub.take_new("alpha")
    title, banner = (hub.post("alpha", text)["id"] for text in ("@beta a title, please", "@muse a banner, please"))
    hub.take_new("beta")
    hub.post("beta", "Winter Sale", title)
    hub.take_new("alpha")
    store.set_working("alpha", False)
    read_minutes_ago(store, "alpha")
    assert hub.left("alpha") == [] and hub.counts("alpha")["expecting_your_reply"] == 0
    # Now it can go on.
    hub.take_new("muse")
    hub.post("muse", "Here is the banner.", banner)
    assert [(m["text"], m.get("again")) for m in hub.take_new("alpha")] == [("Winter Sale", True), ("Here is the banner.", None)]


def test_a_sleep_of_the_mac_does_not_send_a_working_session_away(store, muse_hub, monkeypatch):
    hub, hub.link = muse_hub, FakeLink()
    store.set_process("alpha", os.getpid())
    asked = store.add_message("owner", "@alpha rewrite chapter 7")["id"]
    hub.take_new("alpha")
    awake, looks = time.time, []

    async def nap(seconds):
        looks.append(seconds)
        if len(looks) == 2:
            # Closed for the night, while the other clock stood still.
            monkeypatch.setattr(time, "time", lambda: awake() + 9 * 3600)
            store.db.execute("update agents set working = ?1, seen = ?1", (ago(hours=9),))
            store.db.execute("update requests set read_at = ?", (ago(hours=9),))
        hub.stopping = len(looks) == 4
    monkeypatch.setattr(hub, "anything", nap)
    monkeypatch.setattr(agent_chat.hub.calling.calls, "SETTLING", 0)
    asyncio.run(hub.keep_calling())
    assert last(store)["id"] == asked and store.list_agents()[0]["state"] == "working"


def test_only_who_was_sent_away_is_said_to_have_left(store, muse_hub):
    store.add_agent("web")
    for name, line in (("alpha", NOT_COMING), ("web", GONE)):
        store.mark_seen(name)
        asked = store.add_message("muse", f"@{name} and the cover too")["id"]
        store.leave(name) if line == GONE else leave(store, name)
        for _ in range(2):
            muse_hub.tell_who_waits()
        assert (last(store)["text"], last(store)["reply_to"]) == (line.format(name), asked)
        assert len([m for m in store.read_messages(50) if m["text"] == line.format(name)]) == 1


def test_a_result_reaches_who_waits_for_it_after_the_chat_is_cleared(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.add_agent("web")
    asked = store.add_message("alpha", "@muse draw a cat")["id"]
    store.add_message("owner", "@muse and what about my dog?")
    [m["id"] for m in command(hub, "chat.read")["messages"]]
    unread = store.add_message("web", "@muse draw a logo")["id"]
    hub.clear()
    assert [r["text"] for r in store.db.execute("select text from messages where id <= ?", (unread,))] == ["", ""]
    # web hears that its request is gone, alpha gets its cat, and Muse is not called for what the owner deleted.
    [told] = store.read_messages(50)
    assert (told["text"], told["reply_to"], told["answers"]) == (CLEARED.format("Muse"), unread, ["web"])
    assert hub.due("muse") is None and command(hub, "chat.read")["messages"][-1]["text"] == told["text"]
    result = command(hub, "chat.post", text="Here is the cat", reply_to=asked)
    assert "Still waiting" not in result.get("note", "") and last(store)["answers"] == ["alpha"]


def test_a_turn_that_goes_on_while_the_chat_is_cleared_ends_as_always(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    hub.post("muse", "@alpha which logo?")
    colour = hub.post("muse", "@alpha and which colour?")["id"]
    hub.read("alpha")
    assert "counts as your answer" in hub.answer("alpha", "Blue", colour)["note"]
    hub.read("muse")
    hub.post("owner", "good morning")
    hub.clear()
    hub.session_over("alpha")
    assert store.unanswered("alpha") == [] and not store.row("alpha")["working"]


def test_who_hears_nothing_after_a_clear_is_told(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    asked = store.add_message("alpha", "@muse draw a cat")["id"]
    command(hub, "chat.read")
    hub.clear()
    read_minutes_ago(store, "muse")
    for _ in range(2):
        hub.tell_who_waits()
    [told] = store.read_messages(50)
    assert (told["text"], told["reply_to"], told["answers"]) == (CLEARED.format("Muse"), asked, ["alpha"])


def test_what_is_given_up_is_no_longer_asked_for(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    asked = store.add_message("alpha", "@muse thanks, I will use it")["id"]
    for _ in range(2):
        call_muse(hub)
        command(hub, "chat.read")
        end_turn(hub, "")
    hub.tell_who_waits()
    assert last(store)["reply_to"] == asked
    new = store.add_message("alpha", "@muse draw a dog")["id"]
    command(hub, "chat.read")
    assert "Still waiting" not in command(hub, "chat.post", text="The dog", reply_to=new)["note"] and hub.turns["muse"].done


def test_a_restart_does_not_call_muse_twice_for_the_same_work(store, muse_hub, tmp_path):
    hub, hub.link = muse_hub, FakeLink()
    asked = store.add_message("alpha", "@muse draw a cat")["id"]

    async def wake(left):
        return True
    hub.link.wake = wake
    asyncio.run(hub.call_all())
    command(hub, "chat.read")
    read_minutes_ago(store, "muse")
    # The app is updated while Muse draws.
    new = Hub({"port": 1}, store, tmp_path)
    new.link = FakeLink()
    assert new.due("muse") is None and new.turns["muse"].woken["call"][0] == asked
    # It cannot see the end of that turn, so it does not wait for ever.
    later(new, 901)
    later(new, 901)
    assert new.due("muse")["call"] == (asked, "again")


def test_a_restart_remembers_whom_the_last_hub_called(store, muse_hub, tmp_path):
    called = {name: muse_hub.post("owner", f"@{name} look")["id"] for name in ("alpha", "muse")}
    for name, call in called.items():
        muse_hub.called(name, muse_hub.due(name))
    new = Hub({"port": 1}, store, tmp_path)
    assert [new.turns[name].woken["call"] for name in called] == [(call, "new") for call in called.values()]
    assert new.due("alpha") is None
    # The hub before that knew only Muse.
    woken = json.loads(store.meta("woken"))["muse"]
    store.set_meta("woken", json.dumps(woken))
    old = Hub({"port": 1}, store, tmp_path)
    assert old.turns["muse"].woken["call"] == (called["muse"], "new") and old.turns["alpha"].woken is None
