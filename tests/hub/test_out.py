"""The owner sends an agent out of the chat, and brings it back."""
import asyncio

import pytest
from helpers import leave, new, said_minutes_ago

from agent_chat.chat.clock import ago
from agent_chat.chat.lines import COME_BACK, GONE, SENT_OUT
from agent_chat.hub import Hub
from agent_chat.store import Refused
from agent_chat.store.agents import OUT_DAYS, hash_key


@pytest.fixture
def hub(store, tmp_path):
    """The chat of web and api, both there. keys: what each identifies itself with."""
    hub = Hub({"port": 0}, store, tmp_path)
    hub.keys = {name: store.add_agent(name) for name in ("web", "api")}
    for name in hub.keys:
        hub.read(name)
    return hub


def names(agents):
    return [a["name"] for a in agents]


def shown(hub, name):
    return next(a for a in hub.everyone() if a["name"] == name)


def test_one_that_is_sent_out_neither_reads_nor_writes(hub, store):
    hub.post("owner", "@web which port?")
    hub.send_out("web")
    with pytest.raises(Refused) as refused:
        hub.identify(hub.keys["web"])
    assert str(refused.value) == f"{SENT_OUT} {COME_BACK}"
    # The others know nothing of it any more; the owner sees where it is.
    assert names(hub.history(1)["agents"]) == ["api"] and store.owed_to_owner() == {}
    assert names(hub.everyone()) == ["api", "web"]
    assert shown(hub, "web")["out"] and shown(hub, "web")["state"] == "away" and "out" not in shown(hub, "api")
    with pytest.raises(ValueError):
        hub.send_out("web")
    # Another one that does not know its key may just have lost it.
    with pytest.raises(Refused, match="Run: agent-chat join"):
        hub.identify("ac_unknown")


def test_nobody_waits_for_one_that_is_sent_out(hub, store):
    asked = hub.post("api", "@web which host?")["id"]
    hub.post("owner", "@web which port?")
    hub.read("web")
    hub.send_out("web")
    # The owner knows. The agent that waits hears it, once.
    [note] = [m for m in store.read_messages(9) if m["sender"] == "Agent Chat"]
    assert (note["text"], note["reply_to"], note["answers"]) == (GONE.format("web"), asked, ["api"])
    said = hub.answer("api", "@web and which user?", None)
    assert said["not_listening"] == ["web"] and "The owner has taken web out of the chat" in said["note"]


def test_one_sent_out_while_it_is_called_is_called_anew_once_it_is_back(hub, store):
    store.add_agent("muse")
    hub.post("owner", "@muse draw a cat")

    async def ring():
        hub.send_out("muse")
        return True
    asyncio.run(hub.call("muse", ring))
    hub.turn_over("muse", "Here is the cat")
    hub.bring_back("muse")
    hub.post("owner", "@muse draw a dog")
    assert hub.due("muse")


def test_a_turn_may_end_after_its_agent_was_sent_out(hub):
    hub.send_out("web")
    hub.turn_over("web", "Done")


async def open_and_send_out(hub, store):
    hub.opening["web"] = asyncio.create_task(hub.open_window(store.row("web")))
    hub.send_out("web")
    hub.bring_back("web")
    assert "web" not in hub.opening
    await asyncio.sleep(0)


def test_one_sent_out_just_as_its_window_opens_can_be_opened_again(hub, store):
    asyncio.run(open_and_send_out(hub, store))


@pytest.mark.parametrize("has_read", [True, False])
def test_what_it_had_begun_is_for_the_one_that_the_owner_asks(hub, store, has_read):
    page = hub.post("owner", "build me a page")["id"]
    hub.read("web")
    if has_read:
        hub.read("api")
    hub.answer("web", "I build it", page, working=True)
    hub.send_out("web")
    hub.tell_who_waits()
    # The owner was told that nothing comes of it, so no other one begins it unasked.
    assert hub.call_for("api") is None
    again = hub.post("owner", "@api can you build it?")["id"]
    hub.read("api")
    assert hub.answer("api", "I build it", [page, again], working=True)["posted"]


@pytest.mark.parametrize("has_read", [True, False])
def test_what_it_had_asked_calls_nobody_any_more(hub, store, has_read):
    asked = hub.post("api", "@web is it up?")["id"]
    hub.read("web")
    hub.post("web", "@api shall I start it again?")
    hub.post("web", "It is up.", asked)
    if has_read:
        hub.read("api")
    hub.send_out("web")
    if has_read:
        store.db.execute("update requests set read_at = ?", (ago(minutes=9),))
        assert hub.call_for("api") is None
    else:
        # What it had answered still comes.
        assert [(m["text"], m["expects_your_reply"]) for m in new(hub.read("api"))][:2] == [("@api shall I start it again?", False), ("It is up.", False)]


def test_its_last_answer_still_reaches_the_one_that_waits_for_it(hub, store):
    asked = hub.post("api", "@web which port?")["id"]
    hub.read("web")
    hub.answer("web", "8000. Is that one free on your side?", asked)
    hub.send_out("web")
    assert hub.call_for("api")
    [answer] = new(hub.read("api"))
    assert answer["answers_you"] and not answer["expects_your_reply"]
    # What it asked back is over.
    assert not store.unanswered("api") and not hub.call_for("api")


def test_back_in_the_chat_it_gets_what_was_written_to_it(hub, store):
    hub.post("owner", "@web old")
    hub.answer("web", "done", hub.read("web")[-1]["id"])
    hub.send_out("web")
    hub.post("owner", "@web which port?")
    hub.post("owner", "Good morning")
    hub.answer("api", "Good morning!", hub.read("api")[-1]["id"])
    said_minutes_ago(hub, 11)
    hub.bring_back("web")
    assert names(hub.everyone()) == names(hub.agents()) == ["api", "web"] and "out" not in shown(hub, "web")
    assert hub.identify(hub.keys["web"]) == "web" and hub.call_for("web")
    # To everyone somebody has spoken since, and that talk is over.
    assert [m["text"] for m in hub.read("web") if m["expects_your_reply"]] == ["@web which port?"]
    with pytest.raises(ValueError):
        hub.bring_back("web")


@pytest.mark.parametrize("name", ["pickle", "web"])
def test_what_was_said_to_everyone_meanwhile_is_not_for_it(hub, store, name):
    store.add_agent("pickle")
    hub.read(name)
    hub.identify(hub.keys["api"])
    hub.send_out(name)
    card = hub.post("owner", "just between us, the card is 1234")["id"]
    hub.read("api")
    hub.answer("api", "1234, noted", card)
    lunch = hub.post("owner", "what shall we eat?")["id"]
    hub.post("owner", "@all remember the card")
    hub.bring_back(name)
    # Nobody has answered the last two yet.
    assert hub.call_for(name) is None and hub.counts(name) == {"new_messages": 0, "expecting_your_reply": 0}
    hub.read("api")
    hub.answer("api", "Something for less than 1234", lunch)
    hub.post("owner", f"@{name} are you back?")
    hub.post("owner", "good evening, all of you")
    got = hub.read(name)
    assert [m["text"] for m in new(got)] == [f"@{name} are you back?", "good evening, all of you"]
    # What Pickle reads leaves this Mac, and an answer to what it did not hear says too much as well.
    assert [m["text"] for m in got if m.get("context")] == ["(not for you)" if name == "pickle" else "Something for less than 1234"]


@pytest.fixture
def two(hub, store):
    """The names of two that are there while web is out."""
    hub.keys["beta"] = store.add_agent("beta")
    for name in ("api", "beta"):
        hub.identify(hub.keys[name])
    hub.send_out("web")
    return "api", "beta"


def test_what_nobody_was_there_to_hear_waits_for_it(hub, store, two):
    hub.post("owner", "just between us, the card is 1234")
    for name in two:
        hub.read(name)
    for name in two:
        hub.session_over(name)
        leave(store, name)
    # The page says that the next one that comes gets it.
    hub.post("owner", "somebody has to fix the login")
    hub.bring_back("web")
    assert hub.call_for("web") and [m["text"] for m in hub.read("web")] == ["somebody has to fix the login"]


def test_nobody_waits_until_it_has_read_what_was_said_meanwhile(hub, store, two):
    hub.post("owner", "@web which port?")
    lunch = hub.post("owner", "what shall we eat?")["id"]
    for name in two:
        hub.read(name)
    hub.bring_back("web")
    hub.identify(hub.keys["web"])
    for name in two:
        hub.session_over(name)
    hub.tell_who_waits()
    # All that were there have left it to the others, so one of them gets it once more.
    assert [hub.call_for(name) for name in ("web", *two)] == [(lunch - 1, "new"), (lunch, "again"), None]


def test_among_what_was_said_meanwhile_it_finds_what_names_it(hub, store):
    store.add_agent("pickle")
    hub.identify(hub.keys["api"])
    table = hub.post("owner", "@pickle book a table for Friday")["id"]
    hub.read("pickle")
    booked = hub.answer("pickle", "Friday at 7", table)["id"]
    hub.send_out("pickle")
    for text in ("the card is 1234", "@pickle book a dentist", "or was it 1235?"):
        hub.post("owner", text)
    hub.bring_back("pickle")
    assert hub.call_for("pickle") and [m["text"] for m in hub.read("pickle")] == ["@pickle book a dentist"]
    # Left unanswered it comes once more, and nothing else does.
    store.db.execute("update requests set read_at = ?", (ago(minutes=9),))
    assert [m["text"] for m in hub.read("pickle")] == ["@pickle book a dentist"]
    # It remembers nothing, so what somebody goes back to comes along, but only if that was for it.
    hub.answer("pickle", "Monday at 9", table + 3)
    hub.turns["pickle"].has_left = True
    hub.turns["pickle"].knows_rules = False
    hub.post("owner", "make it 8", booked)
    hub.read("api")
    hub.answer("api", "@pickle can you pay with it?", table + 2)
    got = [m["text"] for m in hub.read("pickle")]
    assert got[:2] == ["@pickle book a table for Friday", "Friday at 7"] and got[-2:] == ["make it 8", "@pickle can you pay with it?"]
    assert "1234" not in "".join(got)


def test_what_was_cleared_meanwhile_stays_away(hub):
    hub.send_out("web")
    hub.post("owner", "@web which port?")
    hub.clear()
    hub.bring_back("web")
    assert hub.read("web") == [] and hub.call_for("web") is None


@pytest.mark.parametrize("text", ["@web fix it", "@쇼핑몰 fix it", "@claude fix it", "클로드야 고쳐 줘"])
def test_what_is_for_one_that_is_out_is_for_nobody_else(hub, store, text):
    store.set_aliases("web", ["쇼핑몰"])
    hub.send_out("web")
    hub.send_out("api")
    hub.bring_back("api")
    store.db.execute("update agents set kind = 'codex' where name = 'api'")
    assert hub.post("owner", text)["to"] == ["web"] and hub.call_for("api") is None


def test_of_the_same_kind_those_in_the_chat_are_meant(hub):
    hub.send_out("web")
    assert hub.post("owner", "@claude fix it")["to"] == ["api"]


def test_another_may_take_its_name(hub, store):
    hub.send_out("web")
    key = store.add_agent("web")
    assert names(hub.everyone()) == ["api", "web"] and hub.identify(key) == "web"
    with pytest.raises(Refused, match="taken you out"):
        hub.identify(hub.keys["web"])
    with pytest.raises(ValueError):
        hub.bring_back("web")
    # That one is sent out as well: the owner gets back the last one that had the name.
    hub.send_out("web")
    hub.bring_back("web")
    assert hub.identify(key) == "web"


def test_it_does_not_come_back_by_itself_however_long_it_is_out(hub, store):
    hub.send_out("web")
    store.set_meta("sent_out", store.meta("sent_out").replace(ago()[:10], ago(days=OUT_DAYS + 1)[:10]))
    assert names(hub.everyone()) == ["api"]
    with pytest.raises(Refused, match="taken you out"):
        hub.identify(hub.keys["web"])


def test_off_the_list_as_well_it_stays_out_until_its_user_asks_for_it(hub, store):
    hub.identify(hub.keys["web"])
    # Not one that is there.
    with pytest.raises(ValueError):
        hub.take_off_list("web")
    hub.send_out("web")
    hub.take_off_list("web")
    assert names(hub.everyone()) == ["api"] and not store.outside()
    with pytest.raises(ValueError):
        hub.bring_back("web")
    with pytest.raises(Refused, match="taken you out"):
        hub.identify(hub.keys["web"])
    # As `join` does it.
    assert store.bring_back(hash_key(hub.keys["web"])) == "web" and hub.identify(hub.keys["web"]) == "web"


def test_a_guest_that_is_out_stays_on_the_list(hub, store):
    store.add_agent("pickle")
    hub.send_out("pickle")
    with pytest.raises(ValueError):
        hub.take_off_list("pickle")
    assert names(hub.everyone()) == ["web", "api", "pickle"]


def test_one_that_has_left_by_itself_cannot_be_sent_out(hub, store):
    store.leave("web")
    with pytest.raises(ValueError):
        hub.send_out("web")
    assert shown(hub, "web")["left"]


def test_the_page_hears_of_it_at_once(hub):
    events = hub.queues = {FakeQueue()}
    [queue] = events
    hub.tell_app()
    hub.send_out("web")
    hub.bring_back("web")
    assert [["out" in a for a in said["agents"]] for said in queue.said if "agents" in said][-2:] == [[False, True], [False, False]]


class FakeQueue:
    def __init__(self):
        self.said = []

    def put_nowait(self, event):
        self.said.append(event)
