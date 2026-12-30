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
    new,
    read_minutes_ago,
    said_minutes_ago,
    woken_for,
)
from version1 import call_tool

from agent_chat.chat.clock import ago
from agent_chat.chat.lines import NOT_COMING, SILENT
from agent_chat.store import Refused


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


def test_each_answers_for_itself_what_the_owner_says_to_everyone(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.add_agent("beta")
    for name in ("alpha", "beta"):
        store.mark_seen(name)
    hello = hub.post("owner", "good morning, who is there?")["id"]
    for name in ("alpha", "beta"):
        assert hub.read(name)[0]["expects_your_reply"]
    # Neither the one that was slower nor the one that has not even read it is too late.
    assert hub.answer("alpha", "I am.", hello)["posted"] and hub.answer("beta", "Me too.", hello)["posted"]
    assert hub.due("muse")["call"] == (hello, "new") and hub.read("muse")[0]["expects_your_reply"]
    assert hub.answer("muse", "Good morning!", hello)["posted"]
    assert [(m["sender"], m["reply_to"], m["news"]) for m in store.read_messages(3)] == [(name, hello, True) for name in ("alpha", "beta", "muse")]


def test_work_that_one_has_begun_is_not_done_twice(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.add_agent("beta")
    for name in ("alpha", "beta"):
        store.mark_seen(name)
    page = hub.post("owner", "build me a page with a logo")["id"]
    for name in ("alpha", "beta"):
        hub.read(name)
    begun = hub.answer("alpha", "I build it", page, working=True)
    assert begun["posted"] and f"The result for {page} is still waited for" in begun["note"]
    # Two that begin at once hear of each other before it shows in the chat; one that does another part says so.
    held = hub.answer("beta", "On it", page, working=True)
    assert not held["posted"] and "alpha is at this already" in held["note"] and len(store.read_messages(9)) == 2
    assert not hub.turns["beta"].held and store.owed_to_owner() == {"alpha": [page]}
    assert hub.answer("beta", "I draw the logo for it", page, working=True)["posted"]
    # Who has not read it yet is not called for it, neither now nor once it is done.
    assert hub.due("muse") is None
    hub.answer("alpha", "Here is the page", page)
    assert hub.due("muse") is None and not hub.read("muse")[0]["expects_your_reply"] and store.owed_to_owner() == {}


@pytest.mark.parametrize("first", ["it had begun", "it had not said so", "it answered something later as well"])
def test_work_that_is_done_is_not_begun_once_more(store, muse_hub, first):
    hub = muse_hub
    store.add_agent("beta")
    store.add_agent("late")
    for name in ("alpha", "beta", "late"):
        store.mark_seen(name)
    typo, soon = hub.post("owner", "fix the typo in the README")["id"], hub.post("owner", "I need it soon")["id"]
    for name in ("alpha", "beta", "muse"):
        hub.read(name)
    if first == "it had begun":
        hub.answer("alpha", "I do it", typo, working=True)
    hub.answer("alpha", "Fixed", [typo, soon] if first == "it answered something later as well" else typo)
    # All were called at the same moment, so another one may only hear now that nothing is left to do.
    # A look in between brings it nothing, so it does not know either.
    assert hub.read("beta") == []
    held = hub.answer("beta", "I begin", typo, working=True)
    assert not held["posted"] and "alpha has answered this already" in held["note"]
    assert [(m["sender"], m["text"], m["expects_your_reply"]) for m in held["messages"]] == [("alpha", "Fixed", False)]
    # The work of another one is not for Muse.
    [seen] = hub.answer("muse", "I begin", typo, working=True)["messages"]
    assert seen["text"] == ("(not for you)" if first == "it had begun" else "Fixed")
    # Sent again, it is on purpose.
    assert hub.answer("beta", "The same typo is in the guide. I begin", typo, working=True)["posted"]
    assert store.owed_to_owner() == {"beta": [typo]}
    assert "guide" not in "".join(m["text"] for m in hub.read("muse"))
    # All that have answered it count.
    logo, night = hub.post("owner", "the logo is too small")["id"], hub.post("owner", "good night")["id"]
    hub.read("beta")
    for name in ("alpha", "muse"):
        hub.read(name)
        hub.answer(name, "Good night", [logo, night])
    assert [m["sender"] for m in hub.answer("beta", "I begin", logo, working=True)["messages"]] == ["alpha", "muse"]
    hub.answer("beta", "Fixed there as well", typo)
    # Who has read it with the answers knows.
    hub.read("late")
    assert hub.answer("late", "I look for more of them", typo, working=True)["posted"]


def test_what_everyone_was_told_a_while_ago_calls_nobody_once_it_is_answered(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.mark_seen("alpha")
    hello, how = hub.post("owner", "good morning")["id"], hub.post("owner", "how are you all?")["id"]
    said_minutes_ago(hub, 11)
    # As long as nobody has said anything, it waits, however late it is.
    assert woken_for(hub) == (how, "new")
    hub.read("alpha")
    hub.answer("alpha", "Good morning, I am fine!", [hello, how])
    assert hub.due("muse") is None and not any(m["expects_your_reply"] for m in hub.read("muse"))


# It has said that it begins, or it was the only one there when it got the work.
@pytest.mark.parametrize("name, begins", [("alpha", True), ("alpha", False), ("muse", True)])
def test_work_stays_with_the_one_that_has_it_while_the_talk_goes_on(store, muse_hub, name, begins):
    hub, hub.link = muse_hub, FakeLink()
    if not begins:
        store.remove_agent("muse")
    login = hub.post("owner", "fix the login")["id"]
    store.mark_seen("alpha")
    hub.called(name, hub.due(name))
    hub.read(name)
    if begins:
        hub.answer(name, "I fix it", login, working=True)
    store.add_agent("beta")
    store.mark_seen("beta")
    how = hub.post("owner", "how are you all?")["id"]
    hub.read("beta")
    hub.answer("beta", "Fine!", how)
    # Its turn ends after a while without a word, so it is called once more, and then what it says only in its window counts.
    said_minutes_ago(hub, 20)
    later(hub, 1200, name)
    hub.turn_over(name, "")
    assert hub.due(name)["call"] == (login, "again")
    hub.called(name, hub.due(name))
    [again] = [m for m in hub.read(name) if m["expects_your_reply"]]
    assert (again["id"], again["again"]) == (login, True)
    hub.turn_over(name, "The login works again")
    assert (last(store)["text"], last(store)["reply_to"]) == ("The login works again", login)


def test_what_the_others_said_comes_also_after_a_look_at_something_else(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.add_agent("beta")
    for name in ("alpha", "beta"):
        store.mark_seen(name)
    how = hub.post("owner", "how are you all?")["id"]
    hub.read("alpha")
    hub.read("beta")
    hub.answer("beta", "Fine, I tidy up the tests", how)
    hub.post("owner", "@muse draw a cat")
    hub.post("beta", "@alpha where is the login?")
    # That is between these two. What was said to everyone comes with what the owner says next, and only once.
    assert [m["text"] for m in hub.read("alpha")] == ["@alpha where is the login?"]

    def around():
        return [m["text"] for m in hub.read("alpha") if m.get("context")]
    hub.post("owner", "and what do you do today?")
    assert around() == ["Fine, I tidy up the tests", "@muse draw a cat"]
    hub.post("owner", "I go to the dentist now")
    assert around() == []
    # What it got was lost on the way, so all of it comes again.
    hub.answer("beta", "Good luck!", hub.post("owner", "see you later")["id"])
    assert around() == ["Good luck!"]
    hub.give_back("alpha")
    assert around() == ["Good luck!"]


@pytest.mark.parametrize("has_number", [True, False])
def test_who_answers_long_after_the_talk_hears_first_how_it_went_on(store, muse_hub, has_number):
    hub, hub.link = muse_hub, FakeLink()
    store.add_agent("beta")
    for name in ("alpha", "beta"):
        store.mark_seen(name)
    hello = hub.post("owner", "good morning, how is everyone?")["id"]
    for name in ("alpha", "beta"):
        hub.read(name)
    hub.answer("alpha", "Good morning!", hello)
    away = hub.post("owner", "I go to the dentist now")["id"]
    hub.read("alpha")
    hub.answer("alpha", "Good luck!", away)
    said_minutes_ago(hub, 45)
    late = "Good morning! Fine, and you", hello if has_number else None
    held = hub.answer("beta", *late)
    assert not held["posted"] and "a while ago" in held["note"] and not hub.turns["beta"].held
    assert [(m["text"], m["expects_your_reply"]) for m in held["messages"]] == [
        ("Good morning!", False), ("I go to the dentist now", False), ("Good luck!", False)]
    # If it still matters, it goes; and so does what comes after that, or from the one that does the work.
    assert hub.answer("beta", *late)["posted"] and hub.answer("beta", "Fine again", hello)["posted"]
    job = hub.post("owner", "count the files")["id"]
    for name in ("alpha", "beta"):
        hub.read(name)
    hub.answer("beta", "I count them", job, working=True)
    hub.answer("alpha", "There are many", job)
    said_minutes_ago(hub, 45)
    assert hub.answer("beta", "There are 604", job)["posted"]


def test_an_answer_without_a_number_is_for_what_is_new(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.add_agent("beta")
    for name in ("alpha", "beta"):
        store.mark_seen(name)
    hello = hub.post("owner", "good morning")["id"]
    for name in ("alpha", "beta"):
        hub.read(name)
    hub.answer("alpha", "Good morning!", hello)
    said_minutes_ago(hub, 200)
    rain = hub.post("owner", "does it rain tomorrow?")["id"]
    hub.read("beta")
    hub.answer("beta", "Yes, from noon on")
    assert last(store)["reply_to"] == rain


def test_who_answers_the_last_of_several_hears_what_nobody_has_answered(store, muse_hub):
    hub, hub.link = muse_hub, FakeLink()
    store.add_agent("beta")
    for name in ("alpha", "beta"):
        store.mark_seen(name)
    login, how = hub.post("owner", "fix the login")["id"], hub.post("owner", "how are you all?")["id"]
    for name in ("alpha", "beta", "muse"):
        hub.read(name)
    assert f"Nobody has answered {login} yet" in hub.answer("alpha", "Fine!", how)["note"]
    # Said once: it may have left that to the others. But what it begins now without a number is that.
    assert "Nobody" not in hub.answer("alpha", "And you?", how).get("note", "")
    assert hub.answer("alpha", "I fix it", working=True)["posted"] and store.message(login)["taken"] == "alpha"
    assert "alpha is at this already" in hub.answer("beta", "I fix it", login, working=True)["note"]
    assert "Nobody" not in hub.answer("muse", "Fine as well!", how).get("note", "")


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
        assert hub.counts(name)["new_messages"] == len(ids) and [m["id"] for m in new(hub.take_new(name))] == ids
    # Whoever wants to know more looks it up.
    assert len(command(hub, "chat.history")["messages"]) == 6


def test_an_agent_can_follow_the_talk_with_everyone(store, muse_hub):
    hub = muse_hub
    for name in ("beta", "pickle"):
        store.add_agent(name)

    def got(name):
        return [(m["sender"], m.get("to"), m["text"], m["expects_your_reply"]) for m in hub.read(name)]
    slow = hub.post("owner", "who of you is slow?")["id"]
    for name in ("alpha", "beta", "muse", "pickle"):
        hub.read(name)
    hub.answer("beta", "Muse is", slow)
    hub.answer("muse", "Me? I am thorough", hub.post("owner", "@muse are you?")["id"])
    hub.post("owner", "you are the turtle then")
    beta, turtle = ("beta", ["owner"], "Muse is", False), ("owner", None, "you are the turtle then", True)
    # Who "you" is shows only in what was said to Muse before that.
    assert got("alpha") == [beta, ("owner", ["muse"], "@muse are you?", False), ("muse", ["owner"], "Me? I am thorough", False), turtle]
    # What Pickle reads leaves this Mac, so of that it hears only that it was said. It has just come, so it hears all else once more.
    assert got("pickle") == [("owner", ["all"], "who of you is slow?", False), beta, ("owner", ["muse"], "(not for you)", False),
                             ("muse", ["owner"], "(not for you)", False), turtle]
    # Who has taken something on is heard of, and its work stays with it.
    job = hub.post("owner", "fix the login")["id"]
    hub.read("beta")
    hub.answer("beta", "I begin", job, working=True)
    hub.answer("beta", "Fixed, and the key is new", job)
    hub.post("owner", "what is next?")
    login, next_ = ("owner", ["all"], "fix the login", False), ("owner", None, "what is next?", True)
    work = [("beta", ["owner"], "I begin", False), ("beta", ["owner"], "Fixed, and the key is new", False)]
    assert got("alpha")[-4:] == [("owner", None, *login[2:]), *work, next_]
    assert got("pickle")[-4:] == [("owner", None, *login[2:]), *(("beta", ["owner"], "(not for you)", False) for _ in work), next_]
    # Each line comes once, and what the owner tells one by name brings along only what all have heard.
    hub.read("beta")
    assert hub.answer("beta", "A turtle! " * 30, slow + 4)["posted"]
    hub.post("owner", "@beta fix the login")
    hub.post("owner", "@alpha and you?")
    assert [(sender, text[:9], len(text)) for sender, _, text, _ in got("alpha")] == [("beta", "A turtle!", 202), ("owner", "@alpha an", 15)]


def test_what_one_does_for_the_owner_alone_stays_on_this_mac(store, muse_hub):
    hub = muse_hub
    store.add_agent("pickle")
    asked = hub.answer("alpha", "@owner Which password shall I set?")["id"]
    hub.post("owner", "@all good morning", 0)
    # Said without a name, but for alpha alone, and so is what alpha makes of it.
    told = hub.post("owner", "take hunter2", asked)["id"]
    hub.read("alpha")
    assert hub.answer("alpha", "I set hunter2 now", told, working=True)["posted"]
    hub.post("owner", "how are you all?", 0)
    for name in ("muse", "pickle"):
        got = [m["text"] for m in hub.read(name)]
        assert got[-1] == "how are you all?" and "(not for you)" in got and "hunter2" not in "".join(got)


@pytest.mark.parametrize("asked", ["by name", "its own work"])
@pytest.mark.parametrize("names", ["both", "the last", "none", "none, by the command"])
def test_an_answer_that_is_not_for_everyone_alone_stays_on_this_mac(store, muse_hub, asked, names):
    hub = muse_hub
    store.add_agent("pickle")
    first = hub.post("owner", "@alpha which password did you set?" if asked == "by name" else "set a new password")["id"]
    hub.read("alpha")
    if asked == "its own work":
        hub.answer("alpha", "I set one", first, working=True)
    hello = hub.post("owner", "how are you all?")["id"]
    hub.read("alpha")
    assert hub.answer("alpha", "It is hunter2, and I am fine", {"both": [first, hello], "the last": hello, "none": None, "none, by the command": 0}[names])["posted"]
    for name in ("muse", "pickle"):
        got = [m["text"] for m in hub.read(name)]
        assert got[-2:] == ["how are you all?", "(not for you)"] and "hunter2" not in "".join(got)


@pytest.mark.parametrize("nothing", [None, 0])
def test_a_report_that_names_nothing_stays_on_this_mac(store, muse_hub, nothing):
    hub = muse_hub
    store.add_agent("pickle")
    card = hub.post("owner", "@alpha the card is hunter2, buy the domain")["id"]
    hub.read("alpha")
    hub.answer("alpha", "I will", card)
    hub.post("owner", "good morning everybody")
    hub.read("alpha")
    assert hub.answer("alpha", "Bought it with hunter2", nothing)["posted"]
    for name in ("muse", "pickle"):
        assert "hunter2" not in "".join(m["text"] for m in hub.read(name))


def test_work_begun_after_an_answer_to_something_later_is_not_lost(store, muse_hub):
    hub = muse_hub
    store.add_agent("pickle")
    table = hub.post("owner", "@pickle book a table")["id"]
    how = hub.post("owner", "@pickle how are you?")["id"]
    hub.read("pickle")
    hub.answer("pickle", "Fine", how)
    hub.answer("pickle", "I am calling them", table, working=True)
    assert store.has_begun("pickle")
    store.end_turn("pickle")
    assert [m["id"] for m in store.unanswered("pickle")] == [table]


def test_what_an_answer_covered_is_not_settled_by_the_begin_of_other_work(store, muse_hub):
    hub = muse_hub
    first, second = (hub.post("owner", f"@alpha {text}")["id"] for text in ("which port?", "and which host?"))
    hub.read("alpha")
    answer = hub.answer("alpha", "8080 on web", second)["id"]
    job = hub.post("owner", "@alpha fix the login")["id"]
    hub.read("alpha")
    hub.answer("alpha", "I begin", job, working=True)
    store.end_turn("alpha")
    assert store.message(first)["settled"] == [answer] and [m["id"] for m in store.unanswered("alpha")] == [job]


def test_who_goes_on_with_what_another_one_is_at_says_so_only_here(store, muse_hub):
    hub = muse_hub
    beta = store.add_agent("beta")
    page = hub.post("owner", "build me a page")["id"]
    # It got that alone, so it need not say that it has begun.
    hub.read("alpha")
    hub.identify(beta)
    hub.read("beta")
    assert [hub.answer("beta", "I make the header", page, working=True)["posted"] for _ in range(2)] == [False, True]
    assert [m["text"] for m in hub.read("muse")] == ["build me a page", "(not for you)"]


def test_an_answer_to_another_ai_as_well_stays_on_this_mac(store, muse_hub):
    hub = muse_hub
    store.add_agent("pickle")
    store.add_agent("beta")
    lunch = hub.post("owner", "what shall we eat?")["id"]
    port = hub.post("beta", "@alpha which password did you set?")["id"]
    how = hub.post("owner", "and how are you all?")["id"]
    hub.read("alpha")
    hub.answer("alpha", "It is hunter2, and I am fine", [port, how])
    # What another one has told it about the same goes into its answer, and that is for everyone.
    asked = hub.answer("alpha", "@beta what do you like?", lunch)["id"]
    hub.read("beta")
    hub.answer("beta", "Pizza", asked)
    hub.read("alpha")
    hub.answer("alpha", "beta and I like pizza", lunch)
    for name in ("muse", "pickle"):
        got = [m["text"] for m in hub.read(name)]
        assert "beta and I like pizza" in got and "hunter2" not in "".join(got)


def test_what_came_of_a_talk_with_one_stays_on_this_mac(store, muse_hub):
    hub = muse_hub
    store.add_agent("pickle")
    lunch = hub.post("owner", "where shall we eat?")["id"]
    hub.read("alpha")
    where = hub.answer("alpha", "@owner Where are you?", lunch)["id"]
    hub.post("owner", "at the clinic", where)
    hub.read("alpha")
    # What the owner told it goes into its answer to everyone, also once it has thanked them for that.
    hub.answer("alpha", "The clinic, I see", store.read_messages(1)[0]["id"])
    hub.answer("alpha", "There is a good place beside the clinic", lunch)
    # And one that does not say what it answers may mean anything, also if only one thing is open.
    password = hub.post("owner", "@alpha which password did you set?")["id"]
    hub.read("alpha")
    hub.answer("alpha", "I look it up", password)
    hub.post("owner", "how are you all?")
    hub.read("alpha")
    hub.answer("alpha", "It is hunter2")
    for name in ("muse", "pickle"):
        said = "".join(m["text"] for m in hub.read(name))
        assert "how are you all?" in said and "clinic" not in said and "hunter2" not in said


def test_what_was_said_before_it_came_is_not_for_an_agent(store, muse_hub):
    hub = muse_hub
    card = hub.post("owner", "the card is 1234")["id"]
    hub.read("alpha")
    hub.answer("alpha", "1234, noted", card)
    for name in ("pickle", "beta"):
        store.add_agent(name)
    hub.post("owner", "good morning, all of you")
    for name in ("pickle", "beta"):
        assert [m["text"] for m in hub.read(name)] == ["good morning, all of you"]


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
