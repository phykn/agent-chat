"""The page as the phone's app shows it (webkit.py)."""
import json
import re
import time

import httpx2
from helpers import PNG

from agent_chat.agents.sessions import codex
from agent_chat.agents.sessions.codex import CodexSessions
from agent_chat.chat.clock import ago


def test_the_list_on_the_phone_says_since_when_somebody_is_at_work(chat, store):
    chat.says("web", "다 됐어요.")
    page = chat.phone()
    page.click("#tabs button", "AI")
    page.shows("#agents .when", "^오[전후] ")
    httpx2.post(chat.url + "/api/chat", json={"text": "@web 시험을 돌려 줘"}).raise_for_status()
    chat.ask("web", "read")
    page.shows("#agents .when", "^작업 중$")
    store.db.execute("update agents set working = ?", (ago(minutes=3),))
    page.reload()
    page.click("#tabs button", "AI")
    page.shows("#agents .when", "^3분째$")


def test_the_phone_shows_one_page_at_a_time_and_has_its_menu_at_the_bottom(chat, store, monkeypatch):
    monkeypatch.setattr(codex, "is_open", lambda agent: True)
    store.add_agent("lab", "codex")
    chat.says("web", "@owner 지금 올릴까요?")
    chat.says("novel", "3장을 다 썼어요.")
    page = chat.phone()
    # What is in front, its title, and the part of the menu that is marked.
    front = """
        const { x, y, width, height } = document.querySelector(".pages").getBoundingClientRect();
        const front = document.elementFromPoint(x + width / 2, y + height / 3).closest("#log, .over").id;
        return [front, document.querySelector("#title b")?.innerText ?? "", at.text("#tabs [aria-current]")]"""
    page.until(front, ["log", "전체 대화", "대화"])
    assert page.js("""
        const menu = tabs.getBoundingClientRect(), box = document.getElementById("form").getBoundingClientRect();
        return [menu.bottom === innerHeight, menu.top >= box.bottom, [...tabs.children].every((one) => one.offsetWidth > 48 && one.offsetHeight >= 48)]""") == [True, True, True]
    for tab, id, title in (("AI", "names", "채팅에 있는 AI"), ("그림", "wall", "모든 그림"), ("찾기", "hits", ""), ("설정", "more", "설정"), ("대화", "log", "전체 대화")):
        page.click("#tabs button", tab)
        page.until(front, [id, title, tab])
    # The messages of one AI belong to the list of them, and Back leads out step by step.
    page.click("#tabs button", "AI")
    assert page.js("return [...document.querySelectorAll('#agents .row')].map((row) => row.innerText.split('\\n').slice(0, 2))") == [
        ["web", "내 답을 기다려요"], ["novel", "3장을 다 썼어요."], ["lab", "글을 쓰면 바로 와요"]]
    page.click("#agents .row", "novel")
    page.until(front, ["log", "novel", "AI"])
    page.shows("#aim", "^novel에게$")
    for where in (["names", "채팅에 있는 AI", "AI"], ["log", "전체 대화", "대화"]):
        assert page.js("return agentPhonePage.back()") is True
        page.until(front, where)
    # Now the app itself is left. An answer that somebody has chosen to write goes first.
    assert page.js("return agentPhonePage.back()") is False
    page.click(".item .acts button")
    page.shows("#aim", "^web에게$")
    assert page.js("return [agentPhonePage.back(), agentPhonePage.back()]") == [True, False]
    # The menu says where something waits.
    marks = "return [...tabs.children].map((one) => one.querySelector('.you')?.className ?? '')"
    page.until(marks, ["", "", "", "", ""])
    page.click("#tabs button", "그림")
    page.until(marks, ["you", "", "", "", ""])
    monkeypatch.setattr(CodexSessions, "is_paused", lambda self, agent: True)
    chat.says("web", "@lab 시험을 돌려 줘")
    page.until(marks, ["you", "you stuck", "", "", ""])
    assert page.js("return tabs.children[1].ariaLabel") == "AI, 확인할 AI 있음"


def test_one_is_sent_out_and_brought_back_on_the_phone_too(chat, store):
    page = chat.phone()
    page.click("#tabs button", "AI")
    page.click("#agents .row", "novel")
    page.click("#title .btn", "내보내기")
    page.shows("dialog[open]", "novel: 채팅에서 내보낼까요")
    # A second tap at once is no answer.
    page.click("dialog[open] .btn", "내보내기")
    time.sleep(0.6)
    assert page.js("return at.count('dialog[open]')") == 1 and store.has_agent("novel")
    page.click("dialog[open] .btn", "내보내기")
    page.shows("#title .state", "^방금 내보냈어요$")
    page.click("#title .btn", "다시 부르기")
    page.shows("#title .btn", "내보내기")
    assert store.has_agent("novel")
    page.click("#tabs button", "AI")
    page.until("return [...document.querySelectorAll('#agents .row b')].map((name) => name.innerText)", ["web", "novel"])


def test_the_keyboard_of_the_phone_moves_nothing_out_of_sight(chat):
    for i in range(30):
        chat.says("web", f"{i}번째 결과예요.\n\n두 번째 문단.")
    page = chat.phone()
    page.until("return at.isEnd()")
    def keyboard(is_up):
        page.js(f"agentPhonePage.keyboard({300 if is_up else 0}, 200)")
        # The window gets smaller once the keyboard is there, and larger before it goes.
        time.sleep(0.25 if is_up else 0)
        page.ask(size=[393, 460 if is_up else 760])
        page.until("return [innerHeight, tabs.offsetHeight > 0, document.getAnimations().filter((one) => one.effect.target.matches('#log, #dock')).length]", [460 if is_up else 760, not is_up, 0])
    page.js("text.focus()")
    keyboard(True)
    page.until("return at.isEnd()")
    keyboard(False)
    page.until("return [at.isEnd(), document.activeElement === document.body]", [True, True])
    # Further up it leaves right above the box what stood there.
    page.scroll(-900)
    lowest = """
        const box = document.getElementById("form").getBoundingClientRect().top;
        const last = [...document.querySelectorAll("#flow [data-id]")].findLast((one) => one.getBoundingClientRect().bottom < box);
        return [last.dataset.id, Math.round(box - last.getBoundingClientRect().bottom)]"""
    page.until("return jump.hidden", False)
    before = page.js(lowest)
    page.js("text.focus()")
    keyboard(True)
    page.until(lowest, before)
    keyboard(False)
    page.until(lowest, before)


def test_the_chat_goes_up_and_down_with_the_keyboard(chat):
    page = chat.phone()

    def where():
        return page.js("""
            const last = nothing.hidden ? flow.lastElementChild : nothing.firstElementChild;
            return [form, last].map((node) => Math.round(node.getBoundingClientRect().top))""")

    def comes_and_goes():
        """So slowly that each moment can be looked at: nowhere does anything jump."""
        def is_near(had):
            assert all(abs(one - other) <= 1 for one, other in zip(where(), had, strict=True)), (where(), had)

        def finish():
            page.js("document.getAnimations().forEach((one) => one.effect.target.matches('#log, #dock') && one.finish())")
        first, menu = None, page.js("return tabs.offsetHeight")
        while first != (first := where()):
            time.sleep(0.1)
        page.js("text.focus(); agentPhonePage.keyboard(300, 1e6)")
        is_near(first)
        finish()
        there = where()
        assert there[0] == first[0] - 300 + menu
        page.ask(size=[393, 460])
        page.until("return [innerHeight, tabs.offsetHeight]", [460, 0])
        is_near(there)
        page.js("agentPhonePage.keyboard(0, 1e6)")
        page.ask(size=[393, 760])
        page.until("return [innerHeight, tabs.offsetHeight]", [760, menu])
        is_near(there)
        finish()
        is_near(first)
        return first[1] - there[1]
    # The guide begins at its top. A line in the middle stays there.
    page.until("return !nothing.hidden")
    assert comes_and_goes() == 0
    page.click("#tabs button", "AI")
    page.click("#agents .row", "novel")
    page.shows("#nothing .none", "novel")
    assert comes_and_goes() > 100
    page.click("#title .back")
    page.click("#tabs button", "대화")
    chat.says("web", "@owner 표지를 이대로 올릴까요?")
    page.count("#flow .news", 1)
    assert comes_and_goes() > 200
    for i in range(30):
        chat.says("novel", f"{i}번째 결과예요.\n\n두 번째 문단.")
    page.until("return at.count('#asks .quick') && at.isEnd()")
    assert comes_and_goes() > 100
    # Right above the end, and far from it.
    for by in (-100, -900):
        page.scroll(by)
        page.until("return !jump.hidden && !document.getAnimations().length")
        assert comes_and_goes() > 200


def test_what_stands_above_the_box_comes_once_while_the_chat_glides_to_its_end(chat):
    first = chat.says("novel", "제목도 새로 썼어요.\n\n두 번째 문단.")
    for i in range(6):
        chat.says("web", f"{i}번째로 또 봤어요.\n\n두 번째 문단.")
    page = chat.phone()
    page.until("return at.isEnd()")
    page.js("window.drawn = []; new MutationObserver(() => drawn.push(asks.childElementCount)).observe(asks, { childList: true })")
    for high in (644, 770):
        page.ask(size=[393, high])
        page.until("return innerHeight", high)
        page.js(f"agentChat.showNews({first})")
        page.count(f'.flash[data-id="{first}"]', 1)
        page.shows("#jump", "")
        page.count("#jump:not([hidden])", 1)
        time.sleep(0.2)
        page.js("drawn.length = 0")
        page.click("#jump")
        page.shows("#asks", "novel의 글에 답하기")
        page.until("return at.isEnd()")
        time.sleep(0.6)
        assert page.js("return drawn") == [1], high


def test_another_text_size_on_the_phone_leaves_what_is_read_in_its_place(chat):
    for i in range(30):
        chat.says("web", f"{i}번째 결과예요.\n\n두 번째 문단.")
    page = chat.phone()
    page.until("return at.isEnd()")
    page.js("agentChat.zoom(1)")
    page.scroll(-900)
    page.until("return jump.hidden", False)
    where = """
        const one = [...document.querySelectorAll("#flow [data-id]")].find((one) => one.getBoundingClientRect().bottom > bar.getBoundingClientRect().bottom);
        return [one.dataset.id, Math.round(one.getBoundingClientRect().top)]"""
    sizes = "return [Math.round(parseFloat(document.documentElement.style.fontSize)), document.documentElement.dataset.zoom]"
    assert page.js(sizes) == [13, "11"]
    for scale, size in ((0.9, 10), (1.6, 18), (1.2, 13)):
        first, top = page.js(where)
        page.js(f"agentPhone.scale = () => {scale}; agentChat.zoom()")
        time.sleep(0.2)
        # The step that the owner has chosen here stays as well.
        assert page.js(sizes) == [size, "11"]
        now = page.js(f"""return document.querySelector('#flow [data-id="{first}"]').getBoundingClientRect().top""")
        assert abs(now - top) <= 1, (scale, first, top, now)


def test_what_comes_while_the_phone_is_locked_or_its_app_closed_is_not_read(chat):
    page = chat.phone()
    page.js("hide(true)")
    new = chat.says("web", "다 됐어요.")
    page.shows("#flow", "다 됐어요")
    time.sleep(0.4)
    assert chat.get()["seen"] < new
    page.js("hide(false)")
    chat.until(lambda: chat.get()["seen"] == new)
    # Android says that the owner has left a moment before the page is hidden.
    page.js("agentPhonePage.left(true)")
    new = chat.says("web", "그림도 넣었어요.")
    page.shows("#flow", "그림도 넣었어요")
    time.sleep(0.4)
    assert chat.get()["seen"] < new
    page.js("agentPhonePage.left(false)")
    chat.until(lambda: chat.get()["seen"] == new)
    page.js("leave()")
    new = chat.says("web", "하나 더 됐어요.")
    time.sleep(0.4)
    assert chat.get()["seen"] < new and "하나 더" not in page.js("return at.text('#flow')")
    page.js("askedPhone.length = 0")
    page.js("come()")
    page.shows("#flow", "하나 더 됐어요")
    chat.until(lambda: chat.get()["seen"] == new)
    # Only what is new was fetched, and without a word about the connection.
    assert page.js("return askedPhone") == [f"/api/chat?after={new - 1}", "/api/seen"]


def test_what_is_written_without_a_connection_goes_by_itself_as_soon_as_there_is_one(chat):
    asked = chat.says("web", "@owner 어느 색으로 할까요?\n\n1. 빨강\n2. 파랑")
    page = chat.phone()
    page.count(".quick .btn", 4)
    waits = "아직 못 보냈어요. 다시 이어지면 저절로 보내요."
    page.js("cut()")
    page.shows("#strip.on", "인터넷이 끊겼어요\\s+다시 연결되면 저절로 이어져요")
    # That there is no line is known by now, so nobody has to wait to hear that this waits as well. The list of who does what is
    # out of date, and says nothing.
    page.js("window.patience = 5000")
    page.click(".quick .btn", "파랑")
    page.shows("#asks .bad", waits)
    assert page.js("return [text.value, at.text('#title')]") == ["파랑", "전체 대화"]
    assert chat.last() is None
    page.js("connect()")
    chat.until(lambda: chat.last())
    assert chat.last() == ("파랑", ["web"], asked)
    page.until("return [text.value, at.count('#asks .bad'), at.count('#strip.on')]", ["", 0, 0])
    # What is written after it stays.
    page.js("window.patience = 100; cut()")
    page.js("text.focus()")
    page.type("시험을 돌려 줘")
    page.click("#send")
    page.shows("#asks .bad", waits)
    page.type("그림도")
    page.shows("#asks .bad", waits)
    page.js("connect()")
    chat.until(lambda: chat.last()[0] == "시험을 돌려 줘")
    page.until("return text.value", "그림도")
    # What is changed or put away while it waits does not go.
    page.js("cut()")
    page.click("#send")
    page.shows("#asks .bad", waits)
    page.js("text.select()")
    page.press("Backspace")
    page.type("그림")
    page.count("#asks .bad", 0)
    page.js("connect()")
    page.count("#strip.on", 0)
    page.shows("#title .state", "AI 2명")
    time.sleep(0.3)
    assert chat.last()[0] == "시험을 돌려 줘" and page.js("return text.value") == "그림"
    # Sent in one view and read in another, it goes as well.
    page.js("cut()")
    page.click("#send")
    page.count("#asks .bad", 1)
    page.click("#tabs button", "AI")
    page.click("#agents .row", "novel")
    page.count("#asks .bad", 0)
    page.js("connect()")
    chat.until(lambda: chat.last()[0] == "그림")
    assert len([m for m in chat.get()["messages"] if m["sender"] == "owner"]) == 3


def test_without_a_connection_the_last_answer_counts(chat):
    asked = chat.says("web", "@owner 언제 올릴까요?\n- 지금\n- 내일 아침")
    page = chat.phone()
    page.count(".quick .btn", 4)
    page.js("cut()")
    page.shows("#strip.on", "인터넷이 끊겼어요")
    page.click(".quick .btn", "지금")
    page.shows("#asks .bad", "아직 못 보냈어요")
    page.count("#form.sending", 0)
    page.click("#flow .quick .btn", "내일 아침")
    page.until("return text.value", "내일 아침")
    page.count("#form.sending", 0)
    page.js("connect()")
    chat.until(lambda: chat.last() == ("내일 아침", ["web"], asked))
    page.count("#asks .bad", 0)
    assert len([m for m in chat.get()["messages"] if m["sender"] == "owner"]) == 1
    # "Cancel" keeps the text and stops it.
    page.js("cut()")
    page.shows("#strip.on", "인터넷이 끊겼어요")
    page.js("text.focus()")
    page.type("우유도 사 줘")
    page.click("#send")
    page.click("#asks .btn", "취소")
    page.js("connect()")
    page.count("#strip.on", 0)
    time.sleep(0.3)
    assert chat.last()[0] == "내일 아침" and page.js("return text.value") == "우유도 사 줘"


def test_an_answer_from_a_notification_goes_to_who_asked(chat):
    """Its question came while this page was closed, so the page does not know it yet."""
    chat.says("novel", "다 했어요.")
    page = chat.phone()
    page.shows("#flow", "다 했어요")
    page.js("cut()")
    page.shows("#strip.on", "인터넷이 끊겼어요")
    asked = chat.says("web", "@owner 언제 바꿀까요?")
    page.js(f"agentPhonePage.takeOver([{{ text: '오늘 저녁', reply_to: {asked}, once: 'once-9' }}], []); agentChat.showNews({asked})")
    page.until("return text.value", "오늘 저녁")
    assert page.js("return at.text('#aim')") == "알림 보낸 AI에게"
    page.click("#send")
    page.click("#asks .btn", "취소")
    # What the notification led to is not here yet.
    page.shows("#asks .bad", "이 글은 다시 이어지면 보여요")
    page.js(f"agentPhonePage.takeOver([{{ text: '오늘 저녁', reply_to: {asked}, once: 'once-10' }}], [])")
    page.js("connect()")
    chat.until(lambda: chat.last() == ("오늘 저녁", ["web"], asked))
    page.count("#asks .bad", 0)


def test_an_answer_that_is_pressed_shows_that_it_is_on_its_way_and_goes_once(chat):
    chat.says("web", "@owner 지금 올릴까요?")
    page = chat.phone()
    page.count(".quick .btn", 3)
    # The connection is slow, and nobody knows it yet. The buttons can be pressed no more meanwhile.
    page.js("window.isCut = true; window.patience = 600")
    page.click(".quick .btn", "그렇게 해 줘")
    page.count(".quick[inert] .chosen", 1)
    page.shows("#asks .bad", "아직 못 보냈어요")
    page.count("#flow .quick[inert]", 0)
    page.js("window.isCut = false")
    page.click("#asks .btn", "다시 시도")
    chat.until(lambda: chat.last())
    page.count("#asks .bad", 0)
    assert [m["text"] for m in chat.get()["messages"] if m["sender"] == "owner"] == ["그렇게 해 줘"]


def test_while_the_app_is_closed_it_sees_to_what_was_not_sent(chat):
    asked = chat.says("web", "@owner 지금 올릴까요?")
    page = chat.phone()
    page.shows("#flow", "지금 올릴까요")
    page.js("cut()")
    page.click(".quick .btn", "그렇게 해 줘")
    page.shows("#asks .bad", "아직 못 보냈어요")
    page.js("leave()")
    waits = page.js("return toldPhone.at(-1).waits")
    assert [(one["text"], one["reply_to"]) for one in waits] == [("그렇게 해 줘", asked)]
    # It went out meanwhile, so nothing of it stands there any more.
    httpx2.post(chat.url + "/api/chat", json=waits[0] | {"late": True})
    page.js(f"window.isCut = false; agentPhonePage.takeOver([], [{json.dumps(waits[0]['once'])}])")
    assert page.js("return text.value") == ""
    page.js("come()")
    page.shows(".own", "그렇게 해 줘")
    page.count("#asks .bad", 0)
    # An answer in a notification that did not arrive: the page has it now, and sends it.
    chat.ask("web", "read")
    second = chat.says("web", "@owner 끝나면 알려 줄까요?")
    page.shows("#flow", "끝나면 알려 줄까요")
    page.js("cut()")
    left = f"{{ text: '응, 알려 줘', reply_to: {second}, once: 'once-2' }}"
    page.js(f"agentPhonePage.takeOver([{left}], []); agentPhonePage.takeOver([{left}], [])")
    page.shows("#asks .bad", "아직 못 보냈어요. 다시")
    page.js("connect()")
    chat.until(lambda: chat.last() == ("응, 알려 줘", ["web"], second))
    page.until("return [text.value, at.count('#asks .bad')]", ["", 0])
    # What is begun in the box stays there, and what waits stands above it, also after the page has started anew.
    chat.ask("web", "read")
    third = chat.says("web", "@owner 언제 올릴까요?")
    page.shows("#flow", "언제 올릴까요")
    page.js("cut(); text.focus()")
    page.type("다른 얘기")
    page.js(f"agentPhonePage.takeOver([{{ text: '밤에 올려 줘', reply_to: {third}, once: 'once-3' }}], [])")
    page.shows("#asks .bad", "아직 못 보냈어요: “밤에 올려 줘”")
    page.reload()
    chat.until(lambda: chat.last() == ("밤에 올려 줘", ["web"], third))
    page.count("#asks .bad", 0)
    assert page.js("return text.value") == "다른 얘기"


def test_the_app_has_what_is_half_written_at_once(chat):
    asked = chat.says("web", "@owner 지금 올릴까요?")
    page = chat.phone()
    page.count("#flow .quick", 1)
    page.click(f'[data-id="{asked}"] .acts button')
    page.shows("#aim", "^web에게$")
    page.js("text.focus()")
    page.type("밤에 올")
    noted = page.js("return localStorage.getItem('noted')")
    page.type("려 줘")
    page.click("#send")
    chat.until(lambda: chat.last() == ("밤에 올려 줘", ["web"], asked))
    page.until("return text.value", "")
    # Whatever ends the app now, that is not written there again.
    page.reload()
    page.shows("#flow", "밤에 올려 줘")
    assert page.js("return text.value") == ""
    # And what was half written is there, with whom it is for.
    chat.ask("web", "read")
    chat.says("web", "@owner 하나 더 올릴까요?")
    page = chat.phone(before=f"localStorage.setItem('noted', {json.dumps(noted)});")
    page.shows("#aim", "^web에게$")
    assert page.js("return text.value") == "밤에 올"


def test_an_answer_that_comes_too_late_goes_only_if_the_owner_wants_it(chat):
    asked = chat.says("web", "@owner 지금 올릴까요?")
    page = chat.phone()
    page.shows("#flow", "지금 올릴까요")
    page.click(f'[data-id="{asked}"] .acts button')
    page.shows("#aim", "^web에게$")
    page.js("cut(); text.focus()")
    page.type("밤에 올려 줘")
    page.click("#send")
    page.shows("#asks .bad", "아직 못 보냈어요")
    # Meanwhile the owner answers on the Mac.
    httpx2.post(chat.url + "/api/chat", json={"text": "응", "reply_to": asked})
    page.js("connect()")
    page.shows("#asks .bad", "보내지 못했어요. 그사이 끝난 질문이에요")
    assert chat.last()[0] == "응" and page.js("return text.value") == "밤에 올려 줘"
    page.click("#asks .btn", "그래도 보내기")
    chat.until(lambda: chat.last() == ("밤에 올려 줘", ["web"], asked))
    page.count("#asks .bad", 0)
    # The same if the app of the phone has heard it while the page was closed.
    page.js(f"""agentPhonePage.takeOver([{{ text: '아니다, 지금', reply_to: {asked}, once: 'once-4',
      refused: "This question is settled by now." }}], [])""")
    page.shows("#asks .bad", "보내지 못했어요. 그사이 끝난 질문이에요")
    page.until("return text.value", "아니다, 지금")
    # A question that was put away without a connection stays away.
    chat.ask("web", "read")
    third = chat.says("web", "@owner 하나 더 물어도 될까요?")
    page.js("text.select()")
    page.press("Backspace")
    page.js("text.value = ''; text.oninput()")
    page.shows("#flow", "하나 더 물어도")
    page.js("cut()")
    page.click(".quick .btn", "답 안 하기")
    page.count(".quick", 0)
    page.js("connect()")
    chat.until(lambda: third not in [q["id"] for q in chat.get()["questions"]])


def test_only_a_break_that_lasts_says_so_on_the_phone(chat):
    chat.says("web", "결과예요.")
    page = chat.phone()
    page.shows("#title .state", "AI 2명")
    page.js("cut()")
    time.sleep(1)
    page.js("connect()")
    time.sleep(1.3)
    page.count("#strip.on", 0)
    # Another phone has taken the line: that is no break, and it shows at once.
    page.js("cut({ what: '다른 핸드폰에서 쓰고 있어요', more: '채팅은 한 번에 한 핸드폰에서만 쓸 수 있어요.', again: '여기서 쓰기', now: true })")
    assert page.js("return [at.count('#strip.on'), at.text('#strip')?.includes('다른 핸드폰')]") == [1, True]
    # What was pressed shows, also if it fails at once.
    page.js("window.pressed = document.querySelector('#strip .btn'); pressed.focus()")
    page.click("#strip .btn", "여기서 쓰기")
    assert page.js("return toldPhone.at(-1)") == {"again": True}
    page.js("agentPhonePage.line(false, null); agentPhonePage.line(false, offline)")
    page.shows("#strip", "연결하고 있어요…")
    # It is the same button all the time: Chrome moves the chat when one that has the focus goes.
    assert page.js("return pressed.disabled && pressed.isConnected")
    page.shows("#strip", "인터넷이 끊겼어요.*다시 시도")
    assert page.js("return !pressed.disabled && pressed.isConnected")
    page.js("connect()")
    page.count("#strip.on", 0)
    # What stood in sight when the strip came and went is where it was.
    page.shows("#title .state", "AI 2명")


def test_pictures_and_the_search_say_what_they_wait_for(chat):
    (chat.home / "one.png").write_bytes(PNG)
    chat.says("web", f"첫 그림이에요. {chat.home}/one.png")
    page = chat.phone()
    page.count("#flow .pic img", 1)
    page.js("cut()")
    page.count("#strip.on", 1)
    # What is here already shows without the Mac.
    page.click("#tabs button", "그림")
    page.count("#wall-in img", 1)
    page.click("#tabs button", "찾기")
    page.js("query.value = '그림이에요'; query.oninput()")
    page.shows("#hits-in", "다시 이어지면 찾을게요")
    page.js("connect()")
    page.shows("#hits-in", "첫 그림이에요")
    # It stays as it is when the Mac has told of it as well, or it would flicker.
    page.js("askedPhone.length = 0")
    page.click("#tabs button", "그림")
    page.count("#wall-in img", 1)
    page.js("window.tile = document.querySelector('#wall-in img')")
    page.until("return askedPhone.includes('/api/pictures')")
    time.sleep(0.3)
    assert page.js("return document.querySelector('#wall-in img') === window.tile")
    # Of a chat that was cleared none is left, and the wall says what comes there.
    httpx2.post(chat.url + "/api/clear", json={})
    page.shows("#wall-in", "AI가 보낸 그림이 여기에 모여요")


def test_a_late_answer_does_not_undo_what_the_line_has_told(chat):
    page = chat.phone()
    page.js("window.lag = 600; text.focus()")
    page.type("@web 표지를 그려 줘")
    page.click("#send")
    chat.until(lambda: chat.last())
    # It has read the message before the page hears that this has arrived.
    chat.ask("web", "read")
    page.count("#agents .ring.turn", 1)
    page.until("return text.value", "")
    page.shows(".own .meta", "읽음")
    page.count("#agents .ring.turn", 1)


def test_a_notification_leads_to_its_message_without_the_keyboard(chat):
    result = chat.says("web", "다 됐어요.")
    page = chat.phone()
    page.shows("#flow", "다 됐어요")
    question = chat.says("novel", "@owner 표지도 바꿀까요?")
    for i in range(20):
        chat.says("web", f"{i}번째 결과예요.")
    page.js(f"window.agentChat.showNews({result})")
    page.count(f'.flash[data-id="{result}"]', 1)
    # It is read first: neither the keyboard nor the question that waits comes over it.
    page.shows("#aim", "^web에게$")
    page.shows("#asks", "^$")
    assert page.js("return document.activeElement === text") is False
    page.js(f"window.agentChat.showNews({question})")
    page.count(f'.flash[data-id="{question}"]', 1)
    page.shows("#aim", "^novel에게$")
    assert page.js("return document.activeElement === text") is False


def test_what_comes_after_the_message_of_a_notification_does_not_push_it_away(chat):
    for i in range(12):
        chat.says("web", f"{i}번째 결과예요.\n\n두 번째 문단.")
    page = chat.phone()
    page.until("return at.isEnd()")
    # It came while the app was about to close, so the page has it. The others came while it was closed.
    page.js("agentPhonePage.left(true)")
    first = chat.says("novel", "표지를 새로 그렸어요.\n\n두 번째 문단.")
    page.shows("#flow", "표지를 새로 그렸어요")
    page.js("leave()")
    for i in range(6):
        chat.says("web", f"{i}번째로 다시 봤어요.\n\n두 번째 문단.")
    page.js(f"agentPhonePage.left(false); come(); agentChat.showNews({first})")
    page.shows("#flow", "5번째로 다시")
    time.sleep(0.4)
    assert page.js(f"""
        const [top, low] = [bar, dock].map((one) => one.getBoundingClientRect()), here = document.querySelector('[data-id="{first}"]').getBoundingClientRect();
        return here.top >= top.bottom && here.bottom <= low.top""")
    page.shows("#jump", "새 글")
    # What stands further down has not been seen, also if the page gets all of it at once.
    page.js("log.scrollTop = 1e6")
    page.shows("#jump", "^$")
    page.js("leave()")
    first = chat.says("novel", "제목도 새로 썼어요.\n\n두 번째 문단.")
    for i in range(6):
        last = chat.says("web", f"{i}번째로 또 봤어요.\n\n두 번째 문단.")
    page.js(f"come(); agentChat.showNews({first})")
    page.count(f'.flash[data-id="{first}"]', 1)
    page.shows("#jump", "새 글")
    time.sleep(0.3)
    assert chat.get()["seen"] < last
    # Whoever goes on to the end before the rest is there stays at the end.
    page.js("leave()")
    chat.says("web", "마지막으로 봤어요.\n\n두 번째 문단.")
    page.js(f"window.lag = 500; come(); agentChat.showNews({first})")
    page.count(f'.flash[data-id="{first}"]', 1)
    page.click("#jump")
    page.until("return at.isEnd()")
    page.shows("#flow", "마지막으로 봤어요")
    page.until("return at.isEnd()")
    chat.until(lambda: chat.get()["seen"] > last)


def test_all_that_can_be_marked_at_once_on_the_phone_is_one_message(chat):
    first, second = chat.says("web", "첫 결과예요.\n\n두 번째 문단."), chat.says("novel", "다른 이야기예요.")
    page = chat.phone()
    page.shows("#flow", "다른 이야기예요")
    page.js(f"""getSelection().selectAllChildren(document.querySelector('[data-id="{first}"] .body p'))""")
    page.until("return document.body.className", "marking")
    page.js("document.execCommand('selectAll')")
    page.until("return getSelection().toString()", "첫 결과예요.\n두 번째 문단.")
    assert "다른 이야기" not in page.js("return getSelection().toString()")
    page.js("getSelection().removeAllRanges()")
    page.until("return document.body.className", "")
    page.js(f"""getSelection().selectAllChildren(document.querySelector('[data-id="{second}"] .body p'))""")
    page.until("return getSelection().toString()", "다른 이야기예요.")


def test_the_box_is_as_high_as_its_text_however_wide_it_is(chat):
    page = chat.phone()
    page.js("text.focus(); document.body.classList.add('typing')")
    page.type("창이 좁아지면 이 글은 여러 줄로 나뉘어요.")
    fits = "return Math.abs(text.scrollHeight - text.clientHeight) < 2"
    page.until(fits)
    page.ask(size=[260, 760])
    page.until("return innerWidth", 260)
    page.until(fits)
    # Its place alone gets narrower.
    page.js("window.was = text.clientHeight; form.style.width = '180px'")
    page.until("return text.clientHeight > was")
    page.until(fits)
    page.js("form.style.width = ''")
    page.until("return text.clientHeight", page.js("return was"))


def test_the_guide_lets_an_open_question_be(chat):
    asked = chat.says("web", "@owner 지금 올릴까요?")
    page = chat.phone()
    page.count("#flow .quick", 1)
    page.click(f'[data-id="{asked}"] .acts button')
    page.shows("#aim", "^web에게$")
    page.click("#tabs button", "AI")
    page.click("#help")
    page.click("dialog .btn", "써 보기")
    page.shows("#aim", "^모두에게$")
    page.click("#send")
    chat.until(lambda: chat.last() == ("안녕하세요! 지금 무슨 일을 하고 있나요?", [], None))


def test_the_phone_shows_the_chat_that_it_kept_and_gets_the_rest(chat):
    for text in ("첫 결과예요.", "둘째 결과예요."):
        last = chat.says("web", text)
    page = chat.phone()
    page.shows("#flow", "둘째 결과예요")
    page.js("leave()")
    kept = f"window.keptChat = {json.dumps(page.js('return keptChat'))}; window.isCut = true;"
    new = chat.says("web", "셋째 결과예요.")
    # Without a connection it stands there at once, and says after a moment that it connects.
    page = chat.phone(before=kept)
    page.shows("#flow", "첫 결과예요.*둘째 결과예요")
    page.until("return toldPhone.some((said) => said.loaded)")
    page.shows("#title .state", "다시 연결하고 있어요")
    # A notification leads to a message that is still on its way.
    page.js(f"window.agentChat.showNews({new})")
    page.js("connect()")
    page.count(f'.flash[data-id="{new}"]', 1)
    page.shows("#title .state", "AI 2명")
    chat.until(lambda: chat.get()["seen"] == new)
    assert page.js("return askedPhone.filter((path) => path.startsWith('/api/chat'))") == [f"/api/chat?after={last}"]
    # Of a chat that was cleared meanwhile nothing stays.
    httpx2.post(chat.url + "/api/clear", json={})
    chat.says("novel", "새로 시작해요.")
    page = chat.phone(before=kept + "window.isCut = false;")
    page.shows("#flow", "^(?!.*둘째).*새로 시작해요")


def test_what_came_while_the_app_was_closed_begins_with_a_line(chat):
    for i in range(6):
        last = chat.says("novel", f"@owner {i}번째 장을 다듬었어요.\n\n두 번째 문단.")
    page = chat.phone()
    page.until("return at.isEnd()")
    chat.until(lambda: chat.get()["seen"] == last)
    page.js("leave()")
    news = [chat.says("web", f"@owner {i}번째 결과예요.\n\n두 번째 문단.") for i in range(9)]
    page.js("come()")
    # It opens at the end, and the bar says how much there is above.
    page.shows("#title .new-ones", "새 글 9개")
    page.until("return at.isEnd()")
    line = "return [...flow.children].find((one) => one.innerText === '새로 온 글')"
    assert page.js(line + ".nextSibling.dataset.id") == str(news[0])
    page.click("#title .new-ones")
    page.count(f'.flash[data-id="{news[0]}"]', 1)
    page.until("return !document.querySelector('#title .new-ones')")
    assert 50 < page.js(line + ".getBoundingClientRect().top") < 120


def test_a_chat_from_a_backup_has_new_messages_again(chat):
    chat.says("web", "첫 결과예요.")
    page = chat.phone()
    page.shows("#flow", "첫 결과예요")
    page.js("leave()")
    # What the phone kept is from a longer chat.
    kept = json.loads(page.js("return keptChat"))
    kept["messages"] = [kept["messages"][0] | {"id": id} for id in range(1, 41)]
    page = chat.phone(before=f"window.keptChat = {json.dumps(json.dumps(kept | {'seen': 40}))};")
    page.shows("#title .state", "AI 2명")
    page.count("#flow .news", 1)
    page.js("hide(true)")
    chat.says("web", "둘째 결과예요.")
    page.count("#flow .news", 2)
    assert chat.get()["seen"] == 1
    page.until("const { unseen } = await import('/page/shared/chat.js'); return unseen().length", 1)


def test_nothing_turns_all_the_time_on_a_phone(chat):
    page = chat.phone()
    page.js("text.focus()")
    page.type("@web 표지를 그려 줘")
    page.click("#send")
    chat.until(lambda: chat.last())
    chat.ask("web", "read")
    page.click("#tabs button", "AI")
    page.count("#agents .ring.turn", 1)
    # An animation that never ends has a phone draw sixty pictures a second.
    assert page.js("return document.getAnimations().filter((one) => one.effect.getTiming().iterations === Infinity).length") == 0
    turning = "return document.getAnimations().some((one) => one.animationName === 'turn')"
    page.until(turning, True)
    page.until(turning, False)
    page.until(turning, True)


def test_the_phone_has_settings_of_its_own(chat):
    page = chat.phone()
    page.click("#tabs button", "설정")
    switches = "return [...document.querySelectorAll('#more input')].map((box) => [box.ariaLabel, box.checked, box.disabled])"
    names = "return [...document.querySelectorAll('#more b')].filter((one) => one.offsetWidth).map((one) => one.innerText)"
    page.until(switches, [["새 글 알림", True, False], ["열 때 잠금 확인", True, False]])
    assert page.js(names) == ["새 글 알림", "열 때 잠금 확인", "Mac과의 연결"]
    asked = "return toldPhone.findLast((said) => said.set || said.allow || said.disconnect)"
    page.click("#more input")
    assert page.js(asked) == {"set": {"notify": False}}
    # What Android does not allow, and what this phone lacks, stands there.
    page.js("agentPhonePage.phone({ notify: true, allowed: false, saves: true, lock: true, canLock: false, own: '0.3.0', newest: '0.3.0', update: '' })")
    page.until(switches, [["새 글 알림", False, False], ["열 때 잠금 확인", False, True]])
    page.shows("#more", "안드로이드가 막고 있어요.*이 핸드폰에는 화면 잠금이 없어요")
    page.js("agentPhonePage.phone({ notify: true, allowed: true, saves: true, lock: false, canLock: true, own: '0.3.0', newest: '0.3.0', update: '' })")
    page.until(names, ["새 글 알림", "늦지 않게 받기", "열 때 잠금 확인", "Mac과의 연결"])
    page.click("#more .btn", "허용")
    assert page.js(asked) == {"allow": "battery"}
    # The text is as large as the owner has made that of the whole phone.
    assert page.js("return document.documentElement.style.fontSize") == "12px"
    # Nothing goes without a second word.
    page.click("#more .btn", "끊기")
    page.click("dialog .btn", "취소")
    page.count("dialog", 0)
    assert page.js(asked) == {"allow": "battery"}
    page.click("#more .btn", "끊기")
    # The second tap of two is no answer.
    page.click("dialog .btn.bad", "연결 끊기")
    assert page.js(asked) == {"allow": "battery"}
    time.sleep(0.6)
    page.click("dialog .btn.bad", "연결 끊기")
    page.until(asked, {"disconnect": True})


def test_the_phone_says_that_there_is_a_new_version(chat):
    page = chat.phone()
    says = "agentPhonePage.phone({ notify: true, allowed: true, saves: false, lock: true, canLock: true, own: '0.3.0', newest: '0.3.1', update: '%s' })"
    label = "return [...document.querySelectorAll('#tabs button')].at(-1).ariaLabel"
    # What comes by itself needs no mark.
    page.js(says % "soon")
    page.count("#tabs .you", 0)
    page.js(says % "new")
    page.until(label, "설정, 새 버전 있음")
    page.click("#tabs button", "설정")
    page.until(label, "설정")
    page.shows("#more", "새 버전 0.3.1\\s+앱이 닫히고 새 버전으로 바뀌어요")
    page.shows("#more", "Agent Chat 0.3.0")
    page.click("#more .btn", "업데이트")
    page.until("return toldPhone.at(-1)", {"update": True})
    page.js(says % "busy")
    page.until("return [...document.querySelectorAll('#more .btn.go')].map((one) => [one.innerText, one.disabled])[0]", ["받는 중…", True])
    page.js(says % "failed")
    page.shows("#more", "바꾸지 못했어요. 다시 해 보고")


def test_the_end_is_the_end_though_the_box_grows_on_the_way(chat):
    chat.says("web", "@owner 표를 지우고 새로 만들어야 해요. 지금 있는 기록은 없어져요. 그렇게 할까요?")
    for i in range(20):
        chat.says("novel", f"{i}번째 소식이에요.\n\n두 번째 문단.")
    page = chat.phone()
    page.shows("#asks", "그렇게 할까요")
    page.until("return at.isEnd()")
    page.js("text.focus()")
    page.type("아직")
    page.js("text.blur()")
    page.click("#tabs button", "AI")
    page.click(".row", "web")
    page.shows("#title b", "web")
    page.click("#tabs button", "대화")
    page.shows("#title b", "전체 대화")
    page.until("return at.isEnd()")
    time.sleep(0.2)
    assert page.js("return at.isEnd() && jump.hidden")
    # Further up the question is only a line. As the end comes near, all of it shows and takes its room from the chat.
    page.js("text.value = ''; text.oninput()")
    page.scroll(-700)
    page.count("#asks .line-to", 1)
    page.click("#jump")
    page.count("#asks .quick", 1)
    page.until("return at.isEnd()")
    time.sleep(0.4)
    assert page.js("return at.isEnd() && jump.hidden")
    # So may a message that comes on the way there.
    page.scroll(-1500)
    page.until("return !jump.hidden")
    assert page.js("const was = log.scrollTop; jump.click(); await new Promise((done) => setTimeout(done, 60)); return log.scrollTop > was && !at.isEnd()")
    last = chat.says("novel", "그사이 온 글이에요.\n\n두 번째 문단.\n\n세 번째 문단.\n\n네 번째 문단.")
    page.until(f"return at.top({last}) > 0")
    page.until("return at.isEnd()")


def test_an_answer_further_up_shows_there_and_back_leads_there_again(chat):
    asked = chat.says("web", "@owner 토요일 예약을 옮길까요?")
    for i in range(20):
        chat.says("novel", f"{i}번째 소식이에요.\n\n두 번째 문단.")
    page = chat.phone()
    page.shows("#asks", "예약을 옮길까요")
    page.until("return at.isEnd()")
    # The card above the box leads to the question, and Back to where the owner was.
    page.click("#asks .words")
    page.count(f'.flash[data-id="{asked}"]', 1)
    assert page.js("return agentPhonePage.back()")
    page.until("return at.isEnd()")
    page.click("#asks .words")
    page.click(f'[data-id="{asked}"] .quick button', "그렇게 해 줘")
    page.shows(f'[data-id="{asked}"] .quoted', "^내 답: 그렇게 해 줘$")
    before = page.js("return at.tops()")
    page.click(f'[data-id="{asked}"] .quoted')
    page.until("return at.isEnd()")
    assert page.js("return agentPhonePage.back()")
    assert page.js("return at.tops()") == before
    # There is no step before that, so the next one leaves the app.
    assert not page.js("return agentPhonePage.back()")
    # Nor is there one after a line whose message is in view: nothing has moved.
    page.click("#jump")
    page.until("return at.isEnd()")
    chat.says("novel", "@owner 저장했어요.", chat.get()["messages"][-1]["id"])
    page.count(".news .quoted", 1)
    before = page.js("return at.tops()")
    page.click(".news .quoted")
    page.count(".own.flash", 1)
    assert page.js("return at.tops()") == before and not page.js("return agentPhonePage.back()")
    # One Back is one step, also if the message can still be seen from there.
    page.js("log.scrollTop += document.querySelector('.own').getBoundingClientRect().top - dock.getBoundingClientRect().top + 30")
    before = page.js("return at.tops()")
    page.click(".news .quoted")
    page.until("return JSON.stringify(at.tops())", re.compile(f"^(?!{re.escape(json.dumps(before, separators=(',', ':')))}$)"))
    assert page.js("return agentPhonePage.back()") and page.js("return at.tops()") == before
    assert not page.js("return agentPhonePage.back()")


def test_back_leads_from_a_message_to_what_was_found(chat):
    for i in range(30):
        chat.says("novel", f"@owner {i}번째 장을 다듬었어요.\n\n두 번째 문단.")
    page = chat.phone()
    page.until("return at.isEnd()")
    page.click("#tabs button", "찾기")
    page.js("query.focus()")
    page.type("장을 다듬었어요")
    page.count(".hit", 12)
    page.click("#hits .more", "더 보기")
    page.count(".hit", 30)
    page.js("hits.scrollTop = 600")
    at = page.js("return hits.scrollTop")
    page.click(".hit", "9번째")
    page.count(".flash", 1)
    assert at and page.js("return hits.hidden")
    # All of it is as it was: the words, what was found, and the place in it. That the words are marked in the chat takes no step.
    assert page.js("return String(getSelection())") == "장을 다듬었어요"
    assert page.js("return agentPhonePage.back()")
    assert page.js("return [hits.hidden, query.value, at.count('.hit'), hits.scrollTop]") == [False, "장을 다듬었어요", 30, at]
    # From there it goes on as from any page: to the chat, and out of the app.
    assert page.js("return agentPhonePage.back()") and page.js("return hits.hidden")
    assert not page.js("return agentPhonePage.back()")


def test_the_card_of_a_question_makes_room_for_what_is_done(chat):
    for i in range(20):
        chat.says("novel", f"{i}번째 소식이에요.\n\n두 번째 문단.")
    asked = chat.says("web", "@owner 첫 화면이 다 됐어요. 진짜 사이트에 올릴까요?")
    for i in range(12):
        chat.says("novel", f"{i + 20}번째 소식이에요.\n\n두 번째 문단.")
    page = chat.phone()
    page.until("return at.isEnd()")
    # At the end of the chat all of it stands above the box.
    page.shows("#asks .ask", "web의 질문.*첫 화면이 다 됐어요.*올릴까요\\?.*그렇게 해 줘.*답 안 하기")
    # Whoever reads further up sees a line, which leads to it.
    page.scroll(-500)
    page.shows("#asks .line-to", "web의 질문 진짜 사이트에 올릴까요\\?")
    assert "그렇게 해 줘" not in page.js("return at.text('#asks')")
    page.click("#jump")
    page.shows("#asks .ask", "그렇게 해 줘")
    page.count("#asks .line-to", 0)
    # Whoever writes the answer sees the question, and the buttons are gone.
    page.click("#asks .to-answer")
    page.js("agentPhonePage.keyboard(300, 0); text.focus()")
    page.count("#asks .short", 1)
    page.shows("#asks .short", "올릴까요\\?")
    page.until("return document.querySelector('#asks .quick').offsetHeight", 0)
    # What is half written still belongs to it when the keyboard goes.
    page.type("밤에 올려 줘")
    page.js("agentPhonePage.keyboard(0, 0); text.blur()")
    page.count("#asks .short", 1)
    page.click("#send")
    chat.until(lambda: chat.last() == ("밤에 올려 줘", ["web"], asked))
    page.count("#asks .ask", 0)


def test_a_cleared_chat_begins_anew_at_its_end(chat):
    for i in range(30):
        chat.says("novel", f"{i}번째 소식이에요.\n\n두 번째 문단.")
    page = chat.phone()
    page.until("return at.isEnd()")
    page.scroll(-900)
    page.count("#jump:not([hidden])", 1)
    httpx2.post(chat.url + "/api/clear", json={})
    page.until("return at.text('#flow')", "")
    for i in range(30):
        chat.says("novel", f"{i}번째 새 소식이에요.\n\n두 번째 문단.")
    page.shows("#flow", "29번째 새 소식")
    page.until("return at.isEnd()")
    # An answer whose question went with the chat goes only if the owner still wants it.
    asked = chat.says("web", "@owner 토요일 예약을 옮길까요?")
    page.shows("#flow", "예약을 옮길까요")
    page.js(f"cut(); agentChat.reply({asked}, '응, 옮겨 줘')")
    page.shows("#asks .bad", "아직 못 보냈어요")
    httpx2.post(chat.url + "/api/clear", json={})
    page.js("connect()")
    page.shows("#asks .bad", "보내지 못했어요. 그사이 끝난 질문이에요")
    page.click("#asks .btn", "그래도 보내기")
    chat.until(lambda: chat.last() == ("응, 옮겨 줘", [], None))
    page.count("#asks .bad", 0)


def test_several_names_fit_beside_the_box(chat, store):
    chat.keys["diffusion-gan3d-long-run"] = store.add_agent("diffusion-gan3d-long-run")
    chat.ask("diffusion-gan3d-long-run", "read")
    page = chat.phone()
    page.js("text.focus()")
    page.type("@diffusion-gan3d-long-run @novel @web 오늘 뭐 했어?")
    page.shows("#aim", "^(web, novel 외 1|web 외 2)명에게$")
    assert page.js("return aim.title") == "diffusion-gan3d-long-run, novel, web에게"


def test_a_card_shows_all_that_a_yes_is_about(chat, store):
    chat.keys["lab"] = store.add_agent("lab")
    chat.says("web", "@owner 로그인 표를 새로 만들려면 지금 표를 지워야 해요. 회원 3만 명의 마지막 로그인 시각이 없어져요. 그렇게 할까요?")
    long = chat.says("novel", "@owner " + "이 장을 지우면 앞의 복선도 같이 없어져요. " * 12 + "그렇게 할까요?")
    for i in range(20):
        chat.says("lab", f"{i}번째 소식이에요.\n\n두 번째 문단.")
    page = chat.phone()
    page.shows("#asks", "web의 질문.*로그인 시각이 없어져요")
    isCut = "const p = document.querySelector('#asks .words > p'); return p.scrollHeight > p.clientHeight + 1"
    assert not page.js(isCut)
    page.count("#asks .more", 0)
    page.click("#asks button", "답 안 하기")
    page.shows("#asks .ask:not(.done)", "novel의 질문.*전체 보기")
    assert page.js(isCut)
    page.click("#asks .more", "전체 보기")
    page.count(f'.flash[data-id="{long}"]', 1)


def test_the_phone_names_the_mac(chat):
    says = "return (await import('/page/shared/base.js')).noteText('Stopped in its window. Write anything there, and it goes on')"
    assert "Mac의 그 창에" in chat.phone().js(says)
    assert "그 창에서 멈췄어요" in chat.open().js(says)


# Fingers, which the WebKit of a Mac does not know: where each of them is.
FINGERS = """
window.touch = (type, ...at) => {
  const list = at.map(([x, y]) => ({ clientX: x, clientY: y })), node = document.querySelector("#viewer .now");
  node.dispatchEvent(Object.assign(new Event(type, { bubbles: true }), { touches: type === "touchend" ? [] : list, changedTouches: list }));
};
window.large = () => {
  const { x, width, y } = document.querySelector("#viewer .now").getBoundingClientRect();
  return [document.getElementById("viewer").ariaLabel, Math.round(x + width / 2 - innerWidth / 2), Math.round(y)];
};
"""


def test_a_large_picture_follows_the_finger(chat):
    for name in ("one.png", "two.png"):
        (chat.home / name).write_bytes(PNG + name.encode())
    chat.says("web", f"그래프예요. {chat.home}/one.png {chat.home}/two.png")
    # Once more the same: in the row of all pictures it stands once.
    chat.says("novel", f"나도 봤어요. {chat.home}/one.png")
    page = chat.phone(before=FINGERS)
    page.count(".news img", 3)
    page.click(".news button:has(img)")
    page.until("return large()[0]", "one.png")
    page.count("#viewer .film button", 2)
    page.until("return viewer.getAnimations({ subtree: true }).length", 0)
    _, middle, top = page.js("return large()")
    assert middle == 0
    # To the side it comes along, and the next one after it.
    page.js("touch('touchstart', [300, 300]); touch('touchmove', [280, 302]); touch('touchmove', [180, 304])")
    assert page.js("return large()") == ["one.png", -120, top]
    page.js("touch('touchend', [180, 304])")
    page.until("return large()", ["two.png", 0, top])
    # There is none after the last one, so it gives way a little and comes back.
    page.js("touch('touchstart', [300, 300]); touch('touchmove', [180, 300])")
    assert page.js("return large()") == ["two.png", -40, top]
    page.js("touch('touchend', [180, 300])")
    page.until("return large()", ["two.png", 0, top])
    # Two quick taps make it larger, and then nothing but the way out stands over it.
    around = "return ['.top', '.foot', '.film'].map((which) => getComputedStyle(document.querySelector('#viewer ' + which)).opacity)"
    page.js("for (let i = 0; i < 2; i++) touch('touchstart', [200, 300]), touch('touchend', [200, 300])")
    page.until(around, ["1", "0", "0"])
    page.js("for (let i = 0; i < 2; i++) touch('touchstart', [200, 300]), touch('touchend', [200, 300])")
    page.until(around, ["1", "1", "1"])
    page.click("#viewer button", "저장")
    assert page.js("const { name, type, save } = toldPhone.at(-1); return [name, type, save]") == ["two", "image/png", True]
    # Down it goes back to the chat.
    page.js("touch('touchstart', [200, 300]); touch('touchmove', [204, 420])")
    assert page.js("return large()") == ["two.png", 4, top + 120]
    page.js("touch('touchend', [204, 420])")
    page.until("return viewer.hidden")
    page.js("[...document.querySelectorAll('.news button')].filter((button) => button.querySelector('img'))[1].click()")
    page.until("return large()[0]", "two.png")
    page.count("#viewer .film button", 2)
