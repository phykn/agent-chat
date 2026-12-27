import asyncio
import time

import httpx2
import pytest
from helpers import PNG

from agent_chat.chat import pictures
from agent_chat.chat.messages import NICKNAMES, ends_with_question
from agent_chat.hub import Hub
from agent_chat.server.page import PAGE_LIMIT
from agent_chat.store import Store


@pytest.fixture
def web(start_hub):
    with httpx2.Client(base_url=f"http://127.0.0.1:{start_hub()}") as web:
        yield web


def test_older_messages_and_search(store, web):
    store.add_agent("novel")
    for i in range(PAGE_LIMIT + 5):
        store.add_message("novel", f"장면 {i}, 100% 끝")
    latest = web.get("/api/chat").json()
    assert latest["more"] and len(latest["messages"]) == PAGE_LIMIT and latest["messages"][-1]["text"].startswith(f"장면 {PAGE_LIMIT + 4}")
    older = web.get("/api/chat", params={"before": latest["messages"][0]["id"]}).json()
    assert not older["more"] and [m["id"] for m in older["messages"]] == [1, 2, 3, 4, 5]
    # All the words have to be there, in any order; what SQL gives a meaning is only text here.
    assert [m["id"] for m in web.get("/api/search", params={"text": "끝 장면 503"}).json()["messages"]] == [504]
    assert len(web.get("/api/search", params={"text": "100%"}).json()["messages"]) == 100
    assert web.get("/api/search", params={"text": "100_"}).json()["messages"] == []
    assert len(web.get("/api/search", params={"text": "nov"}).json()["messages"]) == 100
    web.post("/api/clear", json={})
    assert web.get("/api/search", params={"text": "장면"}).json()["messages"] == [] and not web.get("/api/chat").json()["more"]


def test_the_search_knows_what_the_owner_calls_each(store, web, monkeypatch):
    monkeypatch.setattr("agent_chat.agents.sessions.codex.is_open", lambda *_: True)
    store.add_agent("web")
    store.add_agent("tests", "codex")
    for name in ("muse", "pickle"):
        store.add_agent(name)
        store.set_aliases(name, NICKNAMES[name])
    store.set_aliases("web", ["누리집"])
    for sender in ("owner", "web", "tests", "muse", "pickle", "Agent Chat"):
        store.add_message(sender, "표지 이야기")

    def by(text):
        return [m["sender"] for m in web.get("/api/search", params={"text": text}).json()["messages"]]
    assert by("표지") == ["owner", "web", "tests", "muse", "pickle", "Agent Chat"]
    assert by("피클") == by("Pickle") == by("피클 표지") == ["pickle"] and by("뮤즈") == ["muse"]
    assert by("클로드") == by("claude") == ["web"] and by("코덱스") == ["tests"] and by("누리") == ["web"]
    # One letter is too little for a name that is only begun, and what is written there is found as ever.
    assert by("피") == []
    store.add_message("web", "@muse 피클에게 물어볼게")
    assert by("피클") == ["pickle", "web"]


def test_a_page_that_has_the_chat_gets_only_what_is_new(store, web):
    store.add_agent("novel")
    ids = [store.add_message("novel", f"장면 {i}")["id"] for i in range(5)]

    def after(id):
        said = web.get("/api/chat", params={"after": id}).json()
        return said["joins"], [m["id"] for m in said["messages"]]
    assert after(ids[2]) == (True, ids[3:]) and after(ids[-1]) == (True, [])
    # One that comes from another chat, one that has nothing yet, and one that was away for too long get all there is.
    assert after(99) == after(0) == (False, ids)
    more = [store.add_message("novel", "more")["id"] for _ in range(PAGE_LIMIT)]
    assert after(ids[-1]) == (True, more) and after(ids[-2]) == (False, more)
    # Cleared meanwhile: what the page has is no longer there.
    web.post("/api/clear", json={})
    assert after(more[-1]) == (False, [])
    new = store.add_message("novel", "anew")["id"]
    assert after(more[-1]) == (False, [new]) and after(new) == (True, [])


def test_what_the_owner_wrote_is_found_among_ever_so_much_talk(store, web):
    store.add_agent("novel")
    store.add_agent("web")
    mine = store.add_message("owner", "@novel 표지 그려 줘")["id"]
    told = store.add_message("novel", "표지를 그렸어요. /tmp/cover.png", mine)["id"]
    for i in range(130):
        store.add_message("novel", f"@web 표지 {i}번 확인해 줘")
    found = web.get("/api/search", params={"text": "표지"}).json()
    ids = [m["id"] for m in found["messages"]]
    assert ids[:2] == [mine, told] and len(ids) == 2 + found["most"] == 102 and ids == sorted(ids)
    # Its picture is found by what was asked for as well.
    assert [m["id"] for m in web.get("/api/search", params={"text": "그려"}).json()["made"]] == [told]
    assert web.get("/api/search", params={"text": ""}).json()["messages"] == []


def test_a_jump_far_back_and_the_start_of_the_chat(store, web, monkeypatch):
    monkeypatch.setattr("agent_chat.server.page.PAGE_LIMIT", 3)
    store.add_agent("novel")
    for i in range(9):
        store.add_message("novel", f"scene {i}")

    def ids(**asked):
        chat = web.get("/api/chat", params=asked).json()
        return [m["id"] for m in chat["messages"]], chat["more"]
    assert ids() == ([7, 8, 9], True)
    # All that lies between comes along, however much it is, and never less than usual.
    assert ids(before=7, since=2) == ([2, 3, 4, 5, 6], True)
    assert ids(before=7, since=6) == ids(before=7) == ([4, 5, 6], True)
    assert ids(before=7, since=1) == ([1, 2, 3, 4, 5, 6], False)
    assert ids(before=4) == ([1, 2, 3], False) and ids(before=1) == ([], False)
    # What is left of a cleared chat, so that the ids go on, is not worth a "more".
    web.post("/api/clear", json={})
    assert ids() == ([], False)
    store.add_message("novel", "a new start")
    assert ids() == ([10], False) and ids(before=10, since=1) == ([], False)


def test_what_the_owner_sets_outlasts_the_hub(web, start_hub):
    assert web.get("/api/chat").json()["settings"] == {}
    web.post("/api/settings", json={"notify": False})
    web.post("/api/settings", json={"site": "b.example"})
    web.post("/api/settings", json={"zoom": 13.5, "folded": True})
    kept = {"notify": False, "sites": ["a.example", "b.example"], "zoom": 13.5, "folded": True}
    assert web.post("/api/settings", json={"site": "a.example"}).json() == kept
    for wrong in ({"notify": "yes"}, {"notify": 1}, {"notify": None}, {"site": 5}, {"site": ["c.example"]}, {"sites": []}, {"zoom": True}, {"folded": 1}, {}):
        assert web.post("/api/settings", json=wrong).json() == kept
    assert httpx2.get(f"http://127.0.0.1:{start_hub()}/api/chat").json()["settings"] == kept


def test_what_the_owner_has_seen_only_goes_forward(web):
    # Two windows may tell of it, and the later one may have seen less.
    for id, seen in ((5, 5), (3, 5), ("9", 5), (True, 5), (None, 5), (2 ** 63, 5), (6, 6)):
        web.post("/api/seen", json={"id": id})
        assert web.get("/api/chat").json()["seen"] == seen


def test_what_the_page_sends_again_is_posted_once(store, web):
    def post(once):
        return web.post("/api/chat", json={"text": "go on", "once": once}).json()["id"]
    assert post("a1") == post("a1") == 1
    # The same words may be meant twice.
    assert post("a2") == 2 and post(None) == 3 and post(None) == 4
    assert post("a1") == 1 and len(store.read_messages(9)) == 4


def test_it_is_posted_once_also_if_the_app_starts_anew_meanwhile(store, start_hub):
    # An update ends the app, and a phone sends again at once what it has no answer to.
    def post(port):
        return httpx2.post(f"http://127.0.0.1:{port}/api/chat", json={"text": "go on", "once": "a1"}).json()["id"]
    assert post(start_hub()) == post(start_hub()) == 1
    assert len(store.read_messages(9)) == 1


def test_an_answer_that_comes_late_and_by_itself_is_not_posted_to_a_settled_question(store, web):
    def post(text, id, **more):
        return web.post("/api/chat", json={"text": text, "reply_to": id, **more})
    store.add_agent("web")
    ids = [store.add_message("web", text)["id"] for text in ("The red one?", "Then the blue one?", "Done. It is live.")]
    # Written on a phone without a connection, while the owner answered on the Mac.
    late = post("Red", ids[0], once="b1", late=True)
    assert late.status_code == 409 and "settled" in late.json()["error"]
    assert post("Blue", ids[1], once="b2", late=True).status_code == 409
    # What is no answer to a question comes, however late, and so does what the owner sends once more.
    assert post("Good", ids[2], once="b3", late=True).status_code == 200
    assert post("Red", ids[0], once="b1").status_code == 200
    # One that is still open takes its answer, also if it has arrived already and only the phone does not know.
    open = store.add_message("web", "And the green one?")["id"]
    first = post("Green", open, once="b4", late=True).json()["id"]
    assert post("Green", open, once="b4", late=True).json()["id"] == first
    # One that went with the chat is settled too, also the newest, whose row stays.
    last = store.add_message("muse", "@owner One more?")["id"]
    assert web.post("/api/clear", json={}).status_code == 200
    assert post("Yes", last, once="b5", late=True).status_code == 409


@pytest.mark.parametrize("text, asks", [
    ("을지로로 예약할까요?", True), ("세 곳이 있어요.\n\n어디로 할까요? 답 주시면 바로 예약할게요.", True),
    ("왜 실패했을까요?\n\n포트가 이미 쓰이고 있었어요. 고쳤어요.", False), ("다 됐어요.", False),
    ("어느 쪽으로 할까요?\n\n1. 지금 배포\n2. 내일 배포", True), ("@owner 지워도 될까요?\n\n- a.txt\n- b.txt", True),
    ("다 됐어요.\n\n- a.txt\n- b.txt", False), ("로그예요:\n\n```\nproceed?\n```", False), ("https://x.example/a?b=1 에 있어요", False)])
def test_what_leaves_a_question_open(text, asks):
    assert ends_with_question(text) is asks


def test_a_question_to_the_owner_is_open_until_it_is_answered(store, web):
    for name in ("web", "novel"):
        store.add_agent(name)
        store.mark_seen(name)

    def open_ones():
        return [m["text"] for m in web.get("/api/chat").json()["questions"]]
    store.add_message("web", "Ship it?")
    # What agents ask each other is not for the owner.
    store.add_message("novel", "@web which port?")
    first = store.add_message("novel", "A or B?")["id"]
    assert open_ones() == ["Ship it?", "A or B?"]
    # The owner answers one message, whatever was asked last.
    sent = web.post("/api/chat", json={"text": "yes", "reply_to": 1}).json()
    assert sent["reply_to"] == 1 and sent["to"] == ["web"] and open_ones() == ["A or B?"]
    # The next thing the same agent tells the owner replaces its question.
    store.add_message("novel", "I took A. And the color, blue?")
    assert open_ones() == ["I took A. And the color, blue?"]
    web.post("/api/question/drop", json={"id": first})
    assert len(open_ones()) == 1
    web.post("/api/question/drop", json={"id": first + 2})
    assert open_ones() == []
    # The owner thinks better of it.
    web.post("/api/question/drop", json={"id": first + 2, "undo": True})
    assert open_ones() == ["I took A. And the color, blue?"]
    web.post("/api/question/drop", json={"id": first + 2, "undo": False})
    assert open_ones() == []
    # An id that is none, or a line of the owner's own, is no message to answer.
    for wrong in (99, sent["id"], "1", True):
        assert web.post("/api/chat", json={"text": "hello", "reply_to": wrong}).json()["reply_to"] is None


def test_the_hub_copies_the_pictures_that_anybody_may_read(store, start_hub, tmp_path, monkeypatch):
    monkeypatch.setattr("agent_chat.chat.pictures.place", lambda path: "/Volumes/E" if path.startswith("/Volumes/") else "")
    (tmp_path / "cat.png").write_bytes(PNG)
    store.add_agent("web")

    async def run():
        hub = Hub({"port": 1}, store, tmp_path)
        keeping, events = asyncio.create_task(hub.keep_pictures()), asyncio.Queue()
        hub.queues.add(events)
        msg = hub.post("web", f"the cat: {tmp_path}/cat.png, the dog: {tmp_path}/dog.png, far away: /Volumes/E/x.png")
        # How large it is shows at once, so that its room is there before the copy.
        assert [(p["copy"], p["width"], p["height"]) for p in (await events.get())["message"]["pictures"]] == [(None, 30, 20), (None, None, None), (None, None, None)]
        cat = (await asyncio.wait_for(events.get(), 5))["pictures"]["pictures"][0]
        assert (cat["width"], cat["height"]) == (30, 20) and (tmp_path / "pictures" / cat["copy"]).read_bytes() == PNG
        # Gone from its place, or replaced by the next version, the picture in this message stays.
        (tmp_path / "cat.png").unlink()
        assert hub.for_app([store.message(msg["id"])])[0]["pictures"][0] == cat
        hub.clear()
        assert not (tmp_path / "pictures").exists() and store.pictures(0, 99) == {}
        keeping.cancel()
    asyncio.run(run())


def test_the_owner_asks_for_a_picture_or_hears_why_there_is_none(store, web, tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr("agent_chat.server.page.subprocess.call", lambda command, **_: opened.append(command[1:]) or 0)
    (tmp_path / "cat.png").write_bytes(PNG)
    store.add_message("web", f"{tmp_path}/cat.png /Volumes/no such disk/ /Volumes/nodisk/a.png {tmp_path}/dog.png")
    assert web.post("/api/picture", json={"id": 1, "n": 0, "do": "copy"}).json()["width"] == 30
    [cat, *_] = web.get("/api/chat").json()["messages"][0]["pictures"]
    assert web.get(f"/picture/{cat['small']}").status_code == 200
    assert "not connected" in web.post("/api/picture", json={"id": 1, "n": 1, "do": "copy"}).json()["error"]
    assert "no longer there" in web.post("/api/picture", json={"id": 1, "n": 2, "do": "copy"}).json()["error"]
    web.post("/api/picture", json={"id": 1, "n": 0, "do": "show"})
    web.post("/api/picture", json={"id": 1, "n": 0, "do": "open"})
    assert opened == [["-R", f"{tmp_path}/cat.png"], [f"{tmp_path}/cat.png"]]
    for wrong in ({"id": 1, "n": 9}, {"id": "1", "n": 0}, {}):
        assert web.post("/api/picture", json=wrong).status_code == 400
    # Only copies are served, nothing else of the folder.
    for path in ("..%2Fchat.db", "chat.db", ".new-x", "%2Fetc%2Fhosts"):
        assert web.get(f"/picture/{path}").status_code == 404


def test_the_app_hears_only_of_changes(store, tmp_path):
    hub = Hub({"port": 1}, store, tmp_path)
    store.add_agent("web")
    events = asyncio.Queue()
    hub.queues.add(events)
    hub.tell_app()
    hub.tell_app()
    hub.take_new("web")
    assert events.qsize() == 1
    hub.post("owner", "@web hello?")
    hub.take_new("web")
    assert [sorted(events.get_nowait()) for _ in range(events.qsize())] == [
        ["agents", "nicknames", "questions"], ["agents", "message"], ["agents"]]


def test_tidy_keeps_the_latest_copies(tmp_path):
    folder = tmp_path / "pictures"
    folder.mkdir()
    names = [f"{i:020x}.jpg" for i in range(4)]
    for name in names:
        (folder / name).write_bytes(b"x" * 100)
    (folder / ".new-abc").mkdir()
    old = time.time() - 7200
    import os
    for path in folder.iterdir():
        os.utime(path, (old, old))
    (folder / "fresh.jpg").write_bytes(b"")
    # Three pictures are still shown, the latest first; there is room for two.
    pictures.tidy(folder, [names[2], names[2], names[1], names[0]], 250)
    assert sorted(p.name for p in folder.iterdir()) == [names[1], names[2], "fresh.jpg"]


def test_a_chat_of_version_1_gets_its_pictures(tmp_path):
    store = Store(tmp_path / "chat.db")
    store.add_message("muse", "saved: /Volumes/E/a.png")
    store.db.execute("drop table pictures")
    store.db.execute("delete from meta")
    store.db.close()
    assert [p["path"] for p in Store(tmp_path / "chat.db").pictures(1, 1)[1]] == ["/Volumes/E/a.png"]
