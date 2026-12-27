"""Who gets a message, and what counts as its answer."""
import asyncio
import json
import time

import pytest
from helpers import (
    FakeLink,
    call_muse,
    command,
    end_turn,
    last,
    later,
    leave,
    read_minutes_ago,
    woken_for,
)
from version1 import call_tool

from agent_chat.core.clock import ago
from agent_chat.core.lines import NOT_COMING, SILENT
from agent_chat.core.store import Refused


def test_sender_hears_at_once_that_nobody_listens(store, start_hub):
    alpha, beta = store.add_agent("alpha"), store.add_agent("beta")
    store.add_agent("muse")
    mcp = f"http://127.0.0.1:{start_hub()}/mcp"
    asyncio.run(call_tool(mcp, beta, "check_messages"))
    [sent] = asyncio.run(call_tool(mcp, alpha, "reply", {"text": "@beta and @muse, look"}))
    # beta just called the hub; muse cannot be reached, so the sender knows not to wait for it.
    assert sent["posted"] and sent["not_listening"] == ["muse"]


def test_an_answer_goes_to_the_one_that_asked(store, muse_hub):
    store.add_agent("web")
    asked = store.add_message("web", "@muse draw a logo")["id"]
    store.add_message("alpha", "@muse draw a banner")
    command(muse_hub, "chat.post", text="Logo", reply_to=asked)
    assert last(store)["answers"] == ["web"]
    # An id that is not in the chat counts as none.
    for wrong in (999, -1, 2 ** 70, "one", True):
        store.add_message("alpha", "@muse draw a banner")
        command(muse_hub, "chat.read")
        command(muse_hub, "chat.post", text="Banner", reply_to=wrong)
        assert last(store)["reply_to"] is None and "alpha" in last(store)["answers"]
    # Without any it answers the only thing that it had read and not answered yet; not if it turns to somebody else.
    for asker, asks, text, is_answer in (("alpha", "@muse draw a banner", "Banner", True), ("owner", "good morning", "Good morning!", True),
                                         ("owner", "good evening", "@web which size?", False), ("alpha", "@muse a card", "@owner may I use red?", False)):
        id = store.add_message(asker, asks)["id"]
        command(muse_hub, "chat.read")
        command(muse_hub, "chat.post", text=text)
        assert last(store)["reply_to"] == (id if is_answer else None), text
    # Of two it cannot be told.
    command(muse_hub, "chat.post", text="Good evening! And here is the card.")
    assert last(store)["reply_to"] is None and "alpha" in last(store)["answers"]
    # An AI may write one in other ways than as a number.
    for id in (str(asked), f"#{asked}", f" {asked} "):
        command(muse_hub, "chat.read")
        command(muse_hub, "chat.post", text="Logo", reply_to=id)
        assert last(store)["reply_to"] == asked


def test_what_muse_can_do(store, muse_hub):
    hub = muse_hub
    store.add_message("owner", "muse, draw a cat")
    store.add_message("alpha", "a note")
    read = command(hub, "chat.read")
    [first] = read["messages"]
    # It hears that there is more, which is not for it.
    assert first["expects_your_reply"] and read["others"] == 1
    assert store.is_answering("muse") and command(hub, "chat.read") == {"messages": [], "others": 0}
    store.add_message("alpha", "@muse and a dog")
    assert command(hub, "chat.post", text=" the cat ", reply_to=first["id"])["waiting_for_you"] == 1
    assert [m["text"] for m in command(hub, "chat.history", limit=2)["messages"]] == ["@muse and a dog", "the cat"]
    assert len(command(hub, "chat.history", limit="all")["messages"]) == 4
    for bad in ({}, {"text": 5}, {"text": "  "}, {"text": "x" * 20001}):
        with pytest.raises(Refused):
            command(hub, "chat.post", **bad)
    for other in ("system.run", "file.read", "chat.clear", ""):
        with pytest.raises(Refused, match="only chat.read"):
            command(hub, other, command="id", path="/etc/hosts")
    # Disconnected, it can do nothing.
    store.remove_agent("muse")
    with pytest.raises(Refused, match="not in the chat"):
        command(hub, "chat.read")


def test_what_somebody_answered_goes_to_nobody_again(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.mark_seen("alpha")
    for reply in (True, False):
        id = hub.post("owner", "how much are three nights in Tokyo?")["id"]
        hub.read("alpha")
        command(hub, "chat.read")
        store.add_message("alpha", "About 900 dollars.", id if reply else None)
        store.end_turn("alpha")
        end_turn(hub, "")
        hub.tell_who_waits()
        assert store.owed_to_owner() == {}


def test_of_several_that_answer_the_same_only_the_first_is_posted(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.mark_seen("alpha")
    hello = hub.post("owner", "good morning, who is there?")["id"]
    for name in ("alpha", "muse"):
        assert hub.read(name)[0]["expects_your_reply"]
    first = hub.answer("alpha", "I am.", hello)["id"]
    held = hub.answer("muse", "Good morning!", hello)
    assert not held["posted"] and [m["id"] for m in held["messages"]] == [first] and "alpha has answered this" in held["note"]
    # Whoever has more to say posts that.
    assert hub.answer("muse", "Me too, and the logo is ready.", hello)["posted"]


def test_a_request_read_after_a_post_is_not_lost(store, muse_hub):
    hub = muse_hub
    first = store.add_message("alpha", "@muse draw a cat")["id"]
    command(hub, "chat.read")
    dog = store.add_message("alpha", "@muse and a dog")["id"]
    # alpha may have changed its mind, so Muse reads that before it posts.
    held = command(hub, "chat.post", text="the cat", reply_to=first)
    assert not held["posted"] and [m["id"] for m in held["messages"]] == [dog] and last(store)["id"] == dog
    assert f"Still waiting for your answer: {dog}." in command(hub, "chat.post", text="the cat", reply_to=first)["note"]
    # Its run stops here; looking again in between changes nothing.
    command(hub, "chat.read")
    later(hub, 400)
    read_minutes_ago(store, "muse")
    assert woken_for(hub) == (dog, "again")
    command(hub, "chat.post", text="the dog", reply_to=dog)
    later(hub, 400)
    assert hub.due("muse") is None


def test_an_answer_muse_goes_on_with_shows_it_working(store, muse_hub):
    command(muse_hub, "chat.post", text="@alpha which text?")
    store.db.execute("update messages set at = '2026-01-01T00:00:00+00:00'")
    question = store.read_messages(1)[0]["id"]
    store.add_message("alpha", "hello", question)
    command(muse_hub, "chat.read")
    assert store.is_answering("muse")


def test_muse_is_not_shown_working_once_it_has_answered(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()

    def state():
        return hub.agents()[1]["state"]

    cat = store.add_message("alpha", "@muse draw a cat")["id"]
    command(hub, "chat.read")
    hub.answer("muse", "on it", cat, working=True)
    later(hub, 100)
    assert state() == "working"
    hub.answer("muse", "here is the cat", cat)
    assert state() == "listening"
    # It takes the next one, and the end of that turn is not seen.
    store.add_message("alpha", "@muse draw a dog")
    command(hub, "chat.read")
    later(hub, 400)
    assert state() == "listening"
    # Called for one more, it does not come.
    store.add_message("alpha", "@muse draw a bird")
    call_muse(hub)
    hub.link.busy = False
    later(hub, 200)
    assert state() == "away"


def test_what_muse_says_only_in_its_side_chat_reaches_the_one_that_asked(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    asked = store.add_message("alpha", "@muse ask me for a number")["id"]
    assert call_muse(hub)["call"] == (asked, "new") and hub.due("muse") is None
    command(hub, "chat.read")
    assert hub.agents()[1]["state"] == "working" and hub.due("muse") is None
    end_turn(hub, "A safety check stopped this. What should I do?")
    msg = last(store)
    assert (msg["sender"], msg["text"], msg["reply_to"]) == ("muse", "A safety check stopped this. What should I do?", asked)
    assert msg["answers"] == ["alpha"] and hub.agents()[1]["state"] == "listening"
    # That was its answer: nothing calls it again, and no line says that it was silent.
    hub.tell_who_waits()
    assert hub.due("muse") is None and last(store) == msg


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
    assert hub.due("muse") is None and not hub.stays_away("muse")


def test_one_answer_does_not_settle_the_next_request_of_the_same_agent(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    cat = store.add_message("alpha", "@muse draw a cat")["id"]
    dog = store.add_message("alpha", "@muse draw a dog")["id"]
    call_muse(hub)
    command(hub, "chat.read")
    result = command(hub, "chat.post", text="the cat", reply_to=cat)
    assert f"Still waiting for your answer: {dog}." in result["note"] and not hub.turns["muse"].done
    end_turn(hub, "I posted the cat.")
    assert woken_for(hub) == (dog, "again")
    # What it asked and got back belongs to the same request, whichever of them the answer names.
    ask = command(hub, "chat.post", text="which dog?", reply_to=dog)["id"]
    store.add_message("alpha", "a small one", ask)
    command(hub, "chat.read")
    assert "note" not in command(hub, "chat.post", text="the dog", reply_to=dog) and hub.turns["muse"].done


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
    later(hub, 1000)
    assert last(store)["reply_to"] == ask and woken_for(hub) == (blue, "new")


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


def test_an_answer_settles_what_was_read_while_others_were_there(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.mark_seen("alpha")
    store.add_message("owner", "good morning, what is new?")
    store.add_agent("site")
    store.mark_seen("site")
    hub.take_new("alpha")
    hub.answer("alpha", "All is done.", 0)
    assert store.owed_to_owner() == {}


def test_the_next_session_does_not_get_what_a_removed_one_had_read(store, muse_hub):
    store.add_message("owner", "fix the build")
    store.mark_read("alpha")
    store.remove_agent("alpha")
    after = store.add_message("owner", "is anyone there?")["id"]
    store.add_agent("next")
    store.start_fresh("next", new=True)
    assert muse_hub.call_for("next") == (after, "new")


def test_a_look_brings_what_fits_and_first_what_is_for_the_agent(store, muse_hub):
    hub = muse_hub
    said = store.add_message("muse", "Here is the dog")["id"]
    asked = store.add_message("owner", "muse, draw a cat")["id"]
    for _ in range(30):
        store.add_message("alpha", "\uac00" * 3000, said)
    for msgs in (command(hub, "chat.read")["messages"], command(hub, "chat.history", limit=200)["messages"]):
        # Muse's side takes 256 KB.
        assert 230_000 < len(json.dumps(msgs)) < 250_000 and msgs[-1]["id"] == store.cursor("muse")
        ids = [m["id"] for m in msgs if m["id"] > asked]
        assert ids == list(range(ids[0], ids[-1] + 1))
        store.db.execute("delete from requests")
    store.db.execute("update agents set cursor = 0")
    first, second = command(hub, "chat.read")["messages"][:2]
    assert "chat.history shows" in first["text"] and second["id"] == asked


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
    assert last(store)["answers"] == ["alpha"] and hub.due("muse") is None


def test_muse_that_does_not_come_is_away_after_three_minutes(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    asked = store.add_message("alpha", "@muse draw a cat")["id"]
    # Its turn could not be followed.
    hub.turns["muse"].woken = hub.due("muse")
    later(hub, 179)
    hub.tell_who_waits()
    assert last(store)["id"] == asked
    later(hub, 2)
    hub.tell_who_waits()
    assert (last(store)["text"], last(store)["reply_to"]) == (NOT_COMING.format("Muse"), asked)
    # It reads the message after all, and leaves it at that: nothing is said twice about one message.
    command(hub, "chat.read")
    later(hub, 1000)
    hub.tell_who_waits()
    assert last(store)["text"] == NOT_COMING.format("Muse") and len(store.read_messages(9)) == 2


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
    assert (note["text"], note["reply_to"]) == (SILENT.format("Muse"), dog)
    # That is over: what Muse says next only in its side chat answers the next one that asked.
    asked = store.add_message("owner", "muse, are you there?")["id"]
    call_muse(hub)
    command(hub, "chat.read")
    end_turn(hub, "I am.")
    assert (last(store)["text"], last(store)["reply_to"]) == ("I am.", asked)


def test_an_agent_gets_only_what_is_for_it(store, muse_hub):
    hub = muse_hub
    for name in ("beta", "pickle"):
        store.add_agent(name)
    store.add_message("alpha", "The page is built.")
    which = store.add_message("pickle", "Which number shall I give them?")["id"]
    store.add_message("owner", "555 1234", which)
    asked = store.add_message("alpha", "@muse and @beta, look")["id"]
    remark = store.add_message("beta", "I like it.", asked)["id"]
    store.add_message("owner", "good morning")
    morning = remark + 1
    for name, ids in (("alpha", [remark, morning]), ("beta", [asked, morning]), ("muse", [asked, morning]), ("pickle", [which + 1, morning])):
        assert hub.counts(name)["new_messages"] == len(ids) and [m["id"] for m in hub.take_new(name)] == ids
    # Whoever wants to know more looks it up.
    assert len(command(hub, "chat.history")["messages"]) == 6


def test_what_the_owner_says_to_everyone_tells_who_else_got_it(store, muse_hub):
    store.add_agent("beta")
    store.add_agent("gone")
    for name in ("alpha", "beta"):
        store.mark_seen(name)
    for text in ("what did you do today?", "@alpha and you?", "@all good night"):
        store.add_message("owner", text)
    assert [m.get("also_for") for m in muse_hub.take_new("alpha")] == [["beta"], None, ["beta"]]
    store.leave("beta")
    store.add_message("owner", "still there?")
    assert "also_for" not in muse_hub.take_new("alpha")[0]


def test_an_agent_sees_times_as_the_owner_does(store, muse_hub, monkeypatch):
    monkeypatch.setenv("TZ", "Asia/Seoul")
    time.tzset()
    try:
        store.add_message("owner", "@alpha tomorrow at 7")
        store.db.execute("update messages set at = '2026-12-24T15:27:13+00:00'")
        assert [m["at"] for m in (*muse_hub.take_new("alpha"), *muse_hub.history(1)["messages"])] == ["2026-12-25T00:27:13+09:00"] * 2
    finally:
        monkeypatch.undo()
        time.tzset()


def test_the_owners_answer_goes_on_with_the_same_work(store, muse_hub):
    hub = muse_hub
    job = hub.post("owner", "@alpha order flowers for Sunday")["id"]
    hub.take_new("alpha")
    question = hub.post("alpha", "Which address?", job)["id"]
    hub.post("owner", "5 Main Street", question)
    [answer] = hub.take_new("alpha")
    # It answers the question, and the owner now waits for the flowers.
    assert answer["answers_you"] and answer["expects_your_reply"]
    assert next(a for a in hub.agents() if a["name"] == "alpha")["task"]["id"] == job
    new = hub.post("owner", "@alpha and a card", 0)["id"]
    assert "answers_you" not in hub.take_new("alpha")[0]
    assert next(a for a in hub.agents() if a["name"] == "alpha")["task"]["id"] == new


def test_an_answer_takes_an_agent_back_to_what_it_was_at(store, muse_hub):
    hub = muse_hub

    def task():
        return next(a for a in hub.agents() if a["name"] == "alpha")["task"]["text"]
    page = hub.post("owner", "@alpha build the page")["id"]
    hub.read("alpha")
    logo = hub.answer("alpha", "@muse draw a logo for it", page)["id"]
    hub.post("muse", "@alpha which port does the old one use?")
    hub.read("alpha")
    assert task() == "@alpha which port does the old one use?"
    hub.answer("alpha", "8000")
    hub.read("muse")
    assert hub.answer("muse", "Here is the logo", logo)["posted"]
    hub.read("alpha")
    assert task() == "@alpha build the page"


def test_a_session_is_told_who_reads_it_later(store, muse_hub):
    store.add_agent("web")
    store.mark_seen("web")
    store.add_message("owner", "@web build the page")
    muse_hub.take_new("web")
    assert "web is at work" in muse_hub.answer("alpha", "@web which color?", None)["note"]
    assert "no message 999 to answer" in muse_hub.answer("alpha", "Blue it is", 999)["note"]
