"""The page in the window on the Mac (webkit.py)."""
import json
import re
from pathlib import Path

import httpx2
import pytest
from helpers import PNG

from agent_chat.agents.sessions import codex
from agent_chat.agents.sessions.claude import ClaudeSessions
from agent_chat.agents.sessions.codex import CodexSessions
from agent_chat.chat.clock import ago
from agent_chat.chat.lines import NO_FOLDER
from agent_chat.hub import Hub

# A hub that has just started takes its time.
SLOW = """
const real = window.fetch;
window.fetch = async (where, how) => {
  await new Promise((done) => setTimeout(done, 300));
  return real(where, how);
};
"""


def test_the_box_says_who_gets_a_message(chat):
    page = chat.open()
    page.shows("#aim", "^모두에게$")
    page.send("시험을 돌려 줘")
    page.shows(".own .meta", "모두에게.*아직 안 읽음")
    assert chat.last() == ("시험을 돌려 줘", [], None)
    chat.ask("web", "read")
    page.shows(".own .meta", "읽음")
    # By a click on its name, and by a name in the text.
    page.click(".row", "novel")
    page.shows("#aim", "^novel에게$")
    page.send("7장은 어때?")
    page.count(".own", 2)
    assert chat.last() == ("@novel 7장은 어때?", ["novel"], None)
    page.press("Escape")
    page.type("@web 배포는?")
    page.shows("#aim", "^web에게$")
    # Pressed twice, the name at the left of the box leaves nothing behind.
    page.js("getSelection().selectAllChildren(text)")
    page.press("Escape")
    page.js("text.value = ''; text.oninput(); at.click('#aim'); at.click('#aim')")
    assert page.js("return [text.value, suggest.hidden]") == ["", True]


def test_what_goes_to_everyone_says_how_many_have_read_it(chat):
    page = chat.open()
    page.send("다들 뭐 하고 있어?")
    page.shows(".own .meta", "아직 안 읽음")
    chat.ask("web", "read")
    page.shows(".own .meta", "2명 중 1명 읽음")
    # With one answer it is not over: the other one still comes.
    chat.says("web", "빌드를 고치고 있어요", chat.get()["messages"][-1]["id"])
    page.shows("#flow", "빌드를 고치고 있어요")
    page.shows(".own .meta", "2명 중 1명 읽음")
    chat.ask("novel", "read")
    page.until("return !document.querySelector('.own .meta').innerText.includes('읽음')")
    # Laughter calls nobody, so it waits for nobody.
    page.send("ㅋㅋㅋㅋ")
    page.count(".own", 2)
    assert "읽음" not in page.js("return [...document.querySelectorAll('.own .meta')].at(-1).innerText")


def test_with_an_answer_to_the_last_line_the_ones_before_it_wait_no_more(chat, store):
    page = chat.open()
    for n, text in enumerate(("로그인이 안 돼", "좀 급해"), 1):
        page.send(text)
        page.count(".own", n)
    for name in ("web", "novel"):
        chat.ask(name, "read")
        store.set_working(name, False)
    store.db.execute("update messages set at = ?", (ago(minutes=5),))
    page.reload()
    waits = "return [...document.querySelectorAll('.own .meta')].filter((m) => m.innerText.includes('답 없음')).length"
    page.until(waits, 2)
    chat.says("web", "고쳤어요", chat.get()["messages"][-1]["id"])
    page.until(waits, 0)


def test_four_kinds_of_ai_stand_on_one_level(chat, store, monkeypatch):
    monkeypatch.setattr(codex, "is_open", lambda agent: True)
    monkeypatch.setattr(CodexSessions, "is_paused", lambda self, agent: True)
    chat.keys["lab"] = store.add_agent("lab", "codex")
    store.set_session("lab", "codex", "01a2a9e0-0000")
    store.mark_seen("lab")
    for guest in ("muse", "pickle"):
        store.add_agent(guest)
        store.set_aliases(guest, [])
    page = chat.open()
    # They only need some order.
    page.until("return [...document.querySelectorAll('#agents .row b')].map((name) => name.innerText)", ["전체 대화", "pickle", "muse", "web", "novel", "lab"])
    page.until("return [...document.querySelectorAll('#agents .face')].map((face) => face.classList[1])", ["all", "pickle", "muse", "claude", "claude", "codex"])
    # One is stuck without the owner as soon as something waits for it, and the folded list shows it too.
    page.count("#agents .you.stuck", 0)
    page.send("@lab 시험을 돌려 줘")
    page.count("#agents .you.stuck", 1)
    page.shows(".own .meta", "lab에게.*그 창에서 멈췄어요")
    page.click("#fold")
    page.until("return Boolean(document.querySelector('.folded #agents .you.stuck')?.getBoundingClientRect().width)")
    # In the view of one the box says whom a nickname calls as well, and they get it.
    page.click(".row", "web")
    page.type("뮤즈야 표지를 그려 줘")
    page.shows("#aim", "^web, muse에게$")
    page.press("Enter")
    page.count(".own", 1)
    assert chat.last() == ("@web @muse 뮤즈야 표지를 그려 줘", ["muse", "web"], None)
    page.press("Escape")
    page.type("@")
    page.until("return [...document.querySelectorAll('#suggest b')].map((name) => name.innerText)", ["pickle", "muse", "web", "novel", "lab", "@claude", "@all"])
    page.press("Escape")
    # The same row for each: in the guide, and behind the settings.
    for button in ("#help", "#open-settings"):
        page.click(button)
        if button == "#open-settings":
            page.click("dialog .set button", "열기")
            page.shows("dialog h2", "AI 연결")
        page.until("return [...document.querySelectorAll('dialog .ais b')].map((name) => name.innerText).slice(0, 4)", ["Pickle", "Muse", "Claude Code", "Codex"])
        assert page.js("return [...document.querySelectorAll('dialog .ais li')].slice(0, 4).every((row) => row.querySelector('.tile') && row.querySelector('small').innerText && row.querySelector('button'))")
        page.shows("dialog .claude small", "지금 있어요: web, novel")
        page.js("document.querySelector('dialog').close()")


def test_a_closed_codex_says_that_it_has_to_be_open(chat, store, monkeypatch):
    monkeypatch.setattr(codex, "is_open", lambda agent: False)
    store.add_agent("lab", "codex")
    store.set_session("lab", "codex", "01a2a9e0-0000")
    store.mark_seen("lab")
    page = chat.open()
    page.shows(".row[title^=lab] small", "^닫혀 있어요. 열어야 답해요$")
    page.click(".row", "lab")
    page.shows("#title .state", "^Codex가 닫혀 있어요")
    page.until("return document.getElementById('text').placeholder", "글을 남기면 다시 열 때 받아요")
    page.send("테스트 돌려 줘")
    page.shows(".own .meta", "닫혀 있어요. Codex에서 이 대화를 다시 열면 받아요")
    page.click("#help")
    page.shows("dialog .codex small", "열어 두세요")
    page.shows("dialog .claude small", "창은 닫아도 돼요")


def test_what_works_with_its_window_closed_can_be_stopped(chat, store, monkeypatch):
    unseen, halted = set(), []
    monkeypatch.setattr(Hub, "opens", lambda self, row, msg=None: row["name"] == "novel" and (not msg or self.calls_closed(row, msg)))
    monkeypatch.setattr(ClaudeSessions, "is_running", lambda self, name: name in unseen)
    monkeypatch.setattr(Hub, "halt", lambda self, name: (halted.append(name), unseen.discard(name), self.tell_app()))
    store.db.execute("update agents set seen = ? where name = 'novel'", (ago(minutes=10),))
    page = chat.open()
    page.click(".row", "novel")
    page.shows("#title .state", "창이 닫혀 있어요. 이름으로 부르면 와요")
    buttons = "return [...document.querySelectorAll('#title .btn')].map((one) => one.innerText)"
    assert page.js(buttons) == ["내보내기"]
    page.send("7장을 고쳐 줘")
    page.shows("#agents .row[aria-pressed=true]", "부르는 중")
    # It has begun, and nobody sees it.
    unseen.add("novel")
    chat.ask("novel", "read")
    page.shows("#agents .row[aria-pressed=true]", "창 없이 일하는 중")
    page.shows("#title .state", "끝날 때까지 그 창을 열지 마세요")
    page.count("#agents .you.stuck", 0)
    page.until(buttons, ["멈추기", "내보내기"])
    # In a small window the two leave room for what it is doing.
    page.ask(size=[800, 600])
    is_cut = "const state = document.querySelector('#title .state'); return state.scrollHeight > state.clientHeight + 2"
    page.until(is_cut, False)
    page.ask(size=[1200, 600])
    page.click("#title .btn", "멈추기")
    page.shows("dialog[open]", "novel: 멈출까요\\?.*지금 하던 일은 그만둬요")
    page.click("dialog[open] .btn", "멈추기")
    page.until(buttons, ["내보내기"])
    assert halted == ["novel"]


def test_a_closed_session_is_sent_out_and_taken_off_the_list(chat, store, monkeypatch):
    monkeypatch.setattr(Hub, "is_closed", lambda self, row: row["name"] == "novel")
    monkeypatch.setattr(Hub, "obstacle", lambda self, row: NO_FOLDER)
    store.db.execute("update agents set seen = ? where name = 'novel'", (ago(minutes=10),))
    page = chat.open()
    page.click(".row", "novel")
    page.shows("#title .state", "창이 닫혀 있고, 일하던 폴더나 대화가 없어져서 열지 못해요")
    page.click("#title .btn", "내보내기")
    page.click("dialog[open] .btn", "내보내기")
    page.until("return [...document.querySelectorAll('#title .btn')].map((one) => one.innerText)", ["다시 부르기", "목록에서 지우기"])
    page.click("#title .btn", "목록에서 지우기")
    page.shows("dialog[open]", "novel: 목록에서 지울까요\\?.*나눈 글은 남아요. 그 창에 “채팅 들어가”라고 쓰면 다시 들어와요")
    page.click("dialog[open] .btn", "지우기")
    page.until("return at.text('#agents').includes('novel')", False)
    page.shows("#agents .row[aria-pressed=true]", "전체 대화")


def test_one_that_has_left_by_itself_only_leaves_the_list(chat, store):
    store.leave("novel")
    page = chat.open()
    page.click(".row", "novel")
    page.shows("#title .state", "방금 나갔어요")
    assert page.js("return [...document.querySelectorAll('#title .btn')].map((one) => one.innerText)") == ["목록에서 지우기"]
    page.click("#title .btn", "목록에서 지우기")
    page.click("dialog[open] .btn", "지우기")
    page.until("return at.text('#agents').includes('novel')", False)
    assert not store.has_agent("novel")


def test_one_is_sent_out_of_the_chat_and_brought_back(chat, store):
    names = "return [...document.querySelectorAll('#agents .row b')].map((name) => name.innerText)"
    page = chat.open()
    page.click(".row", "novel")
    page.click("#title .btn", "내보내기")
    page.shows("dialog[open]", "novel: 채팅에서 내보낼까요\\?.*보거나 쓰지 못해요.*여기서 다시 부를 수 있어요\\.\n")
    page.click("dialog[open] .btn", "취소")
    page.count("dialog[open]", 0)
    assert [a["name"] for a in store.list_agents()] == ["web", "novel"]
    # At work, its answer would be lost, and the owner should know.
    page.send("7장을 고쳐 줘")
    page.shows("#agents", "부르는 중")
    chat.ask("novel", "read")
    page.shows("#title .state", "작업 중")
    page.click("#title .btn", "내보내기")
    page.shows("dialog[open]", "하던 일의 결과도 올라오지 않으니, 필요하면 다른 AI에게 부탁하세요")
    page.click("dialog[open] .btn", "내보내기")
    page.shows("#title .state", "^방금 내보냈어요$")
    page.until(names, ["전체 대화", "web", "채팅에 없는 AI 1명", "novel"])
    page.shows(".own .meta", "내보내서 답이 오지 않아요")
    # What is written to it waits for the owner to bring it back.
    page.until("return document.querySelector('#text').placeholder", "글을 남기면 다시 부를 때 받아요")
    page.send("8장도 봐 줘")
    page.until("return [...document.querySelectorAll('.own .meta')].at(-1).innerText.includes('내보낸 AI예요. 다시 부르면 받아요')")
    # For everyone it does not count, and nobody is offered it.
    page.click(".row", "전체 대화")
    page.until(names, ["전체 대화", "web", "채팅에 없는 AI 1명"])
    page.send("@all 다들 어때?")
    page.shows("#agents", "부르는 중")
    chat.ask("web", "read")
    page.until("return [...document.querySelectorAll('.own .meta')].at(-1).innerText.replace(/\\s+/g, ' ').replace(/오[전후] \\d+:\\d+/, '-')", "모두에게 - 읽음")
    page.type("@")
    page.until("return [...document.querySelectorAll('#suggest b')].map((name) => name.innerText)", ["web", "@all"])
    page.press("Escape")
    page.press("Escape")
    page.click(".row", "채팅에 없는")
    page.click(".row", "novel")
    page.click("#title .btn", "다시 부르기")
    page.until(names, ["전체 대화", "web", "novel"])
    page.shows("#title .btn", "내보내기")
    # It gets what calls it by name, and the page says how far it is with that.
    state = "return [...document.querySelectorAll('.own')].find((one) => one.innerText.includes('8장도')).querySelector('.meta').innerText"
    page.until(state + ".includes('아직 안 읽음')")
    assert [m["text"] for m in chat.ask("novel", "read")["messages"]] == ["@novel 8장도 봐 줘"]
    page.until(state + ".includes('읽음') && !document.querySelector('.own .meta').innerText.includes('아직')")


def test_what_is_out_of_date_in_the_page_says_so(chat, store):
    page = chat.open()
    page.click(".row", "novel")
    page.click("#title .btn", "내보내기")
    page.shows("dialog[open]", "내보낼까요")
    # It leaves by itself while the owner still thinks about it.
    store.leave("novel")
    page.click("dialog[open] .btn", "내보내기")
    page.shows("#title .state", "이미 채팅에서 나갔어요")


def test_a_pickle_that_is_out_says_so_where_its_connection_is(chat, store):
    store.add_agent("pickle")
    store.set_aliases("pickle", [])
    page = chat.open()
    page.click(".row", "pickle")
    page.click("#title .btn", "내보내기")
    page.shows("dialog[open]", "나눈 글과 연결은 그대로 남고, 여기서 다시 부를 수 있어요\\.\n")
    page.click("dialog[open] .btn", "내보내기")
    page.shows("#title .state", "방금 내보냈어요")
    page.click("#help")
    page.shows("dialog .pickle small", "채팅에서 내보냈어요. 다시 부르려면 목록 맨 아래에서 “채팅에 없는 AI”를 누르세요")


def test_all_says_whom_it_does_not_call(chat, store, monkeypatch):
    monkeypatch.setattr(Hub, "opens", lambda self, row, msg=None: row["name"] == "novel" and (not msg or self.calls_closed(row, msg)))
    store.db.execute("update agents set seen = ? where name = 'novel'", (ago(days=3),))
    page = chat.open()
    page.shows("#agents", "며칠째 안 온 AI 1명")
    page.send("@all 다들 어때?")
    page.shows(".own .meta", "novel: 며칠째 안 와서 @all로는 안 불렀어요. 이름으로 부르면 와요")
    page.send("@novel 너는 어때?")
    page.until("return [...document.querySelectorAll('.own .meta')].at(-1).innerText.includes('며칠째')", False)


def test_a_name_that_nobody_has_goes_only_when_it_is_sent_again(chat):
    page = chat.open()
    page.send("@novl 배포는?")
    page.shows("#asks", "혹시 @novel인가요")
    assert chat.last() is None
    page.press("Enter")
    page.shows(".own .said", "^@novl 배포는\\?$")
    assert chat.last() == ("@novl 배포는?", [], None)


def test_enter_does_not_send_while_a_syllable_is_written(chat):
    page = chat.open()
    page.type("한 줄")
    page.press("Enter", shiftKey=True)
    page.type("\n두 줄")
    page.press("Enter", keyCode=229)
    # What is half written outlasts the page.
    page.reload()
    page.until("return text.value", "한 줄\n두 줄")
    assert chat.last() is None


def test_a_question_waits_until_it_is_answered_or_put_away(chat):
    page = chat.open()
    first = chat.says("web", "@owner 결제 화면을 고쳤어요. 지금 올릴까요?")
    # What the owner writes still goes to everyone, and the question stays.
    page.count("#flow .quick", 1)
    page.shows("#aim", "^모두에게$")
    page.send("다들 점심 먹었어?")
    page.count(".own", 1)
    assert chat.last() == ("다들 점심 먹었어?", [], None)
    page.click(f'[data-id="{first}"] .acts button')
    page.shows("#aim", "^web에게$")
    page.count("#agents .asks", 1)
    # How the AIs call the owner is not the owner's business.
    page.shows(".news .body", "^결제 화면을 고쳤어요. 지금 올릴까요\\?$")
    page.click(".news .acts button:last-child")
    assert page.told("copy") == "결제 화면을 고쳤어요. 지금 올릴까요?"
    # Something else comes first; the question stays, and can still be answered.
    page.press("Escape")
    page.shows("#aim", "^모두에게$")
    page.click(".quick button", "답하기")
    page.shows("#aim", "^web에게$")
    page.send("그렇게 해 줘")
    page.count("#agents .asks", 0)
    assert chat.last() == ("그렇게 해 줘", ["web"], first)
    chat.ask("web", "read")
    for i in range(30):
        chat.says("web", f"{i}번째 결과예요.\n\n두 번째 문단.")
    chat.ask("novel", "read")
    second = chat.says("novel", "제목은 무엇으로 할까요?")
    page.count("#agents .asks", 1)
    # Out of sight it stands above the box.
    page.scroll(-2000)
    page.shows("#asks .line-to", "novel의 질문.*제목은 무엇으로 할까요")
    page.click(f'[data-id="{second}"] .acts button')
    page.shows("#aim", "^novel에게$")
    page.shows("#asks", "novel의 질문.*제목은 무엇으로 할까요")
    page.send("봄 강가")
    page.count("#agents .asks", 0)
    assert chat.last() == ("봄 강가", ["novel"], second)
    chat.ask("novel", "read")
    third = chat.says("novel", "제목을 넣었어요. @owner 표지도 바꿀까요?")
    page.count("#agents .asks", 1)
    page.click(f'[data-id="{third}"] .acts button')
    page.shows("#aim", "^novel에게$")
    page.scroll(-2000)
    page.shows("#asks .q", "^표지도 바꿀까요\\?$")
    page.click("#asks button", "답 안 하기")
    page.count("#agents .asks", 0)
    chat.until(lambda: chat.get()["questions"] == [])
    # For a while this can be taken back.
    page.shows("#asks", "novel의 질문을 치웠어요")
    page.click("#asks button", "되돌리기")
    page.shows("#asks .q", "^표지도 바꿀까요\\?$")
    page.count("#agents .asks", 1)
    chat.until(lambda: len(chat.get()["questions"]) == 1)
    page.click("#asks button", "답 안 하기")
    page.type("다음 일은")
    page.shows("#asks", "^$")


def test_the_next_question_shows_at_once_after_one_is_put_away(chat, store):
    chat.keys["lab"] = store.add_agent("lab")
    chat.ask("lab", "read")
    page = chat.open()
    chat.says("web", "@owner 지금 올릴까요?")
    chat.says("novel", "@owner 표지도 바꿀까요?")
    page.count("#flow .quick", 2)
    for i in range(20):
        chat.says("lab", f"{i}번째 결과예요.\n\n두 번째 문단.")
    page.until("return at.isEnd()")
    page.shows("#asks", "web의 질문.*지금 올릴까요")
    page.click("#asks button", "답 안 하기")
    page.shows("#asks", "web의 질문을 치웠어요.*novel의 질문.*표지도 바꿀까요")
    page.click("#asks button", "되돌리기")
    page.shows("#asks", "^web의 질문.*지금 올릴까요")
    page.click("#asks button", "답 안 하기")
    page.shows("#asks", "novel의 질문.*표지도 바꿀까요")
    page.click("#asks button", "답 안 하기")
    page.shows("#asks", "^novel의 질문을 치웠어요")
    # It brings back the one that it names.
    page.click("#asks button", "되돌리기")
    page.shows("#asks", "^novel의 질문.*표지도 바꿀까요")
    chat.until(lambda: [q["sender"] for q in chat.get()["questions"]] == ["novel"])


def test_a_question_stands_there_as_it_was_written(chat):
    page = chat.open()
    chat.says("web", "준비됐어요. 언제 올릴까요?\n\n- 지금 바로\n- **밤 11시**에\n- 내일")
    page.shows("#flow .item:last-child .body", "준비됐어요. 언제 올릴까요\\?.*지금 바로.*밤 11시에.*내일")
    # What it says makes no buttons: there are always the same two.
    offered = "return [...document.querySelectorAll('#flow .quick button')].map((one) => one.innerText)"
    page.until(offered, ["답하기", "답 안 하기"])


def test_the_phone_finds_the_same_question_for_its_notifications(chat):
    """The same cases as in WordsTest.kt."""
    page = chat.open()
    for case in json.loads((Path(__file__).parents[1] / "support/questions.json").read_text()):
        asked = page.js(f"""
            const {{ question, shown }} = await import("/page/shared/text.js");
            return question(shown({{ text: {json.dumps(case["text"])}, to: [] }}))[1]""")
        assert asked == case["asked"], case["text"]


def test_an_answer_goes_to_whom_it_was_begun_for(chat):
    page = chat.open()
    first = chat.says("web", "지금 올릴까요?")
    page.count("#flow .quick", 1)
    page.click(f'[data-id="{first}"] .acts button')
    page.shows("#aim", "^web에게$")
    page.type("아니, 내일")
    # Meanwhile that question is over, and another one asks.
    chat.says("web", "@owner 먼저 시험을 돌릴게요.", first)
    second = chat.says("novel", "제목은 무엇으로 할까요?")
    page.count(".news", 3)
    page.shows("#aim", "^web에게$")
    page.type(" 올려 줘")
    page.press("Enter")
    page.count(".own", 1)
    assert chat.last() == ("아니, 내일 올려 줘", ["web"], first)
    # The next one waits until the owner chooses to answer it.
    page.shows("#aim", "^모두에게$")
    page.click(f'[data-id="{second}"] .acts button')
    page.shows("#aim", "^novel에게$")
    # Of two that ask, the one that the box answers is marked.
    chat.ask("web", "read")
    third = chat.says("web", "이제 올릴까요?")
    page.count("#flow .quick", 2)
    page.shows(".aimed", "제목은 무엇으로")
    page.click("#flow .item:not(.aimed) .to-answer")
    page.shows(".aimed", "이제 올릴까요")
    page.shows("#aim", "^web에게$")
    # What is in sight is not said once more above the box, and no button goes from under the pointer.
    page.count("#asks .ask", 0)
    page.count("#flow .to-answer", 2)
    # One in sight can be put away too, and a double click takes only that one.
    page.js("""
        const button = [...document.querySelectorAll("#flow .quick")].at(-1).lastChild;
        for (const detail of [1, 2]) button.dispatchEvent(new MouseEvent("click", { bubbles: true, detail }));""")
    page.count("#flow .quick", 1)
    chat.until(lambda: [m["id"] for m in chat.get()["questions"]] == [second])
    assert third > second


def test_it_shows_where_one_message_ends_and_the_next_begins(chat):
    page = chat.open()
    chat.says("web", "첫 글이에요.\n\n둘째 문단.")
    chat.says("web", "다음 글이에요.")
    page.count("#flow .news.on", 1)
    apart = page.js("""
        const [one, two] = document.querySelectorAll("#flow .body > p"), next = document.querySelector("#flow .news.on .body > p");
        const top = (node) => node.getBoundingClientRect().top, low = (node) => node.getBoundingClientRect().bottom;
        return [top(two) - low(one), top(next) - low(two)]""")
    assert apart[1] >= 2 * apart[0]


def test_what_is_open_is_there_however_long_ago_it_came(chat, store):
    asked = chat.says("web", "표지는 어느 쪽으로 할까요?")
    chat.says("novel", "오래된 결과예요.")
    for i in range(540):
        store.add_message("novel", f"{i}번째 글이에요.")
    page = chat.open()
    page.shows("#asks", "web의 질문.*표지는 어느 쪽으로")
    page.click("#asks .to-answer")
    page.shows("#aim", "^web에게$")
    page.send("왼쪽으로")
    page.count("#asks .ask", 0)
    assert chat.last() == ("왼쪽으로", ["web"], asked)


def test_what_is_read_never_moves(chat):
    for i in range(60):
        chat.says("web", f"{i}번째 결과예요.\n\n" + "조금 긴 글이에요. " * (i % 9))
    page = chat.open()
    page.until("return at.isEnd()")
    page.js("window.isWatched = false")
    page.scroll(-1500)
    page.until("return !jump.hidden")
    before = page.js("return at.reading()")
    for i in range(3):
        chat.says("novel", f"새 소식 {i}이에요.")
    page.shows("#jump", "새 글 3개")
    assert page.js("return at.reading()") == before
    page.js("window.isWatched = true")
    page.click("#jump")
    page.until("return at.isEnd()")
    page.until("return fetch('/api/chat').then((r) => r.json()).then((chat) => chat.seen === chat.messages.at(-1).id)")


def test_what_came_meanwhile_is_read_from_its_first_message_on(chat):
    for i in range(20):
        chat.says("web", f"{i}번째 결과예요.\n\n두 번째 문단.")
    page = chat.open()
    page.until("return at.isEnd()")
    page.js("window.isWatched = false")
    asked = chat.says("web", "다음 장으로 넘어갈까요?")
    for i in range(20):
        chat.says("novel", f"{i}번째 소식이에요.\n\n두 번째 문단.")
    page.until("return document.getElementById('flow').lastChild.innerText", re.compile("19번째 소식"))
    page.js("window.isWatched = true; dispatchEvent(new Event('focus'))")
    page.click("#title .new-ones", "새 글 21개")
    page.count(f'.flash[data-id="{asked}"]', 1)
    # Whoever reads there stays there: when more comes, and also when the owner answers without the box.
    before = page.js("return at.reading()")
    line = "return document.querySelector('.new').nextSibling.dataset.id"
    assert page.js(line) == str(asked)
    chat.says("web", "@novel 표지를 부탁해")
    late = chat.says("novel", "@owner 늦은 소식이에요.")
    page.shows("#jump", "새 글 1개")
    page.js(f"window.agentChat.reply({asked}, '그렇게 해 줘')")
    page.count(".quick", 0)
    assert chat.last() == ("그렇게 해 줘", ["web"], asked)
    assert page.js("return at.reading()") == before
    assert page.js(line) == str(asked)
    page.click("#jump")
    page.until("return at.isEnd()")
    chat.until(lambda: chat.get()["seen"] > late)


def test_a_long_chat_can_be_read_to_its_beginning_without_a_jump(chat, store):
    for i in range(700):
        store.add_message(("web", "novel")[i // 3 % 2], f"{i}번째 글이에요.\n\n" + "조금 긴 글이에요. " * (i % 13) + "\n\n- 하나\n- 둘" * (i % 4 == 0))
    page = chat.open()
    page.until("return at.isEnd()")
    moved = page.js("""
        const pause = () => new Promise((done) => setTimeout(done, 16)), moved = [];
        for (let round = 0; round < 1500; round++) {
          log.scrollTop -= 700;
          const [id, top] = at.reading();
          await pause();
          if (!(Math.abs(at.top(id) - top) < 2)) moved.push([id, top, at.top(id)]);
          if (!log.scrollTop && document.querySelector('[data-id="1"]')) break;
        }
        return moved""")
    assert moved == []
    page.shows('[data-id="1"]', "web.*0번째 글이에요")
    # Only what is near the window is drawn.
    assert page.js("return at.count('*')") < 6000


def test_whoever_is_faster_than_the_page_stays_there_too(chat, store):
    for i in range(540):
        store.add_message("web", f"{i}번째 글이에요.")
    page = chat.open(before=SLOW)
    page.until("return at.isEnd()")
    # At the beginning of what is drawn, and once of what is loaded, more comes above.
    moved = page.js("""
        const first = () => Number(document.querySelector("#flow [data-id]").dataset.id), moved = [];
        while (first() > 1) {
          const was = first();
          log.scrollTop = 0;
          const before = at.tops();
          while (first() === was) await new Promise((done) => setTimeout(done, 5));
          const after = at.tops();
          for (const id in before) if (after[id] !== before[id]) moved.push([was, id, before[id], after[id]]);
        }
        return moved""")
    assert moved == []


def test_scrolling_up_in_the_moment_that_older_messages_come(chat, store):
    for i in range(540):
        store.add_message("web" if i % 35 and i > 40 else "novel", f"{i}번째 글이에요.")
    page = chat.open(before="""
        const real = window.fetch;
        window.fetch = async (where, how) => {
          const answer = await real(where, how), said = answer.ok && where.includes("before=") && await answer.json();
          // The owner scrolls and somebody writes, before the page hears of either.
          if (said) answer.json = async () => (log.scrollTop -= 300, window.before = at.tops(), setTimeout(window.draw), said);
          return answer;
        };""")
    page.js("window.draw = (await import('/page/views/log/log.js')).draw")
    page.click("#agents .row", "novel")
    page.until("return Boolean(window.before && document.querySelector('[data-id=\"2\"]'))")
    assert page.js("""
        await new Promise((done) => setTimeout(done, 100));
        const after = at.tops();
        return Object.keys(before).length > 5 && Object.keys(before).filter((id) => after[id] !== before[id])""") == []


def test_what_agents_tell_each_other_is_one_line_that_opens(chat, store):
    asked = chat.says("novel", "@web 7장 표지를 올려 줘")
    chat.says("web", "올렸어요", asked)
    page = chat.open()
    page.shows(".talk .line", "novel, web.*7장 표지를 올려 줘.*글 2개")
    page.click(".talk .line")
    page.count(".script [data-id]", 2)
    page.click(".talk .line")
    page.count(".script", 0)
    # A long one opens with its latest messages, and stays where it is read while more come.
    for i in range(70):
        store.add_message(("web", "novel")[i % 2], f"@{('novel', 'web')[i % 2]} {i}번째 글이에요.")
    page.reload()
    page.click(".talk .line")
    page.count(".script [data-id]", 40)
    page.until("return document.querySelector('.script').getAnimations().length", 0)
    page.scroll(-600)
    before = page.js("return at.tops()")
    last = chat.says("web", "@novel 늦은 글이에요.")
    page.until(f"return Boolean(document.querySelector('[data-id=\"{last}\"]'))")
    assert page.js("return at.tops()") == before


def test_what_is_new_is_marked_until_it_was_seen(chat, store):
    chat.keys["lab"] = store.add_agent("lab")
    chat.ask("lab", "read")
    page = chat.open()
    page.click(".row", "web")
    page.shows("#aim", "^web에게$")
    chat.says("novel", "첫 결과예요.")
    chat.says("lab", "다른 결과예요.")
    marked = "return [...document.querySelectorAll('#agents .row')].filter((row) => row.querySelector('.you')).map((row) => row.innerText.split('\\n')[0])"
    page.until(marked, ["novel", "lab"])
    # Seen in one view, it stays seen in every other.
    page.click(".row", "novel")
    page.until(marked, ["lab"])
    page.click(".row", "web")
    page.shows("#aim", "^web에게$")
    page.until(marked, ["lab"])
    page.click(".row", "전체 대화")
    page.until(marked, [])
    chat.until(lambda: chat.get()["seen"] == 2)


def test_each_view_says_when_the_connection_is_gone(chat):
    chat.says("web", "첫 결과예요.")
    page = chat.open(before="""
        const Real = window.EventSource;
        window.EventSource = class extends Real { constructor(where) { super(where); window.line = this; } };""")
    page.click(".row", "web")
    page.shows("#title .state", "바로 와요")
    page.js("window.line.onerror()")
    page.shows("#title .state", "다시 연결하고 있어요")
    page.js("window.line.onopen()")
    page.shows("#title .state", "바로 와요")


def test_the_text_of_a_message_is_only_ever_text(chat):
    page = chat.open()
    chat.says("web", '<img src=x onerror="window.hit = 1"><script>window.hit = 2</script> **굵게** [x](javascript:alert(1)) `<b>`\n\n| a |\n|---|\n| <i>1</i> |')
    page.shows(".news", "<img src=x onerror=.*<script>.*굵게.*<b>.*<i>1</i>")
    page.count(".news :is(img, script, a, i)", 0)
    assert page.js("return window.hit ?? 'never'") == "never"


def test_pictures_stand_in_the_chat_and_open_large(chat):
    for name in ("one.png", "two.png"):
        (chat.home / name).write_bytes(PNG + name.encode())
    page = chat.open()
    chat.says("web", f"그래프예요. {chat.home}/one.png {chat.home}/two.png")
    page.count(".news img", 2)
    page.click(".news button:has(img), .news a:has(img)")
    page.shows("#viewer", "one.png")
    page.press("ArrowRight")
    page.shows("#viewer", "two.png")
    page.press("Escape")
    page.until("return viewer.hidden")
    page.click("#open-pictures")
    page.count("#wall-in img", 2)
    # The open wall gets what comes meanwhile.
    (chat.home / "three.png").write_bytes(PNG + b"three")
    chat.says("novel", f"다른 그림이에요. {chat.home}/three.png")
    page.count("#wall-in img", 3)
    page.press("Escape")
    # The owner's own message has its picture as well, and the name of the file instead of its path.
    page.send(f"이 그림처럼 해 줘 {chat.home}/one.png 부탁해")
    page.count(".own img", 1)
    page.shows(".own .said", "^이 그림처럼 해 줘 one.png 부탁해$")
    # Whose copies were removed to save room says so, and is made anew by a click.
    for copy in (chat.home / "pictures").iterdir():
        copy.unlink()
    page.reload()
    page.js("document.querySelector('.own .pic').scrollIntoView()")
    page.count(".own .pic.closed", 1)
    page.click(".own .pic.closed")
    page.count(".own img", 1)


def test_a_search_leads_to_the_message(chat):
    found = chat.says("web", "바다 건너 온 편지예요.")
    for i in range(40):
        chat.says("web", f"{i}번째 결과예요.\n\n두 번째 문단.")
    page = chat.open()
    page.until("return at.isEnd()")
    page.press("f", metaKey=True)
    page.type("편지")
    page.count(".hit", 1)
    page.press("Enter")
    page.count(f'.flash[data-id="{found}"]', 1)
    # Deep in a long one, what hides the word unfolds.
    chat.says("novel", "검수 결과예요.\n\n" + "\n".join(f"- {i}번 장면은 그대로 두면 돼요." for i in range(40)) + "\n- 마지막은 나침반이에요.")
    page.press("f", metaKey=True)
    page.type("나침반")
    page.shows(".hit", "나침반")
    page.press("Enter")
    page.until("return String(getSelection())", "나침반")
    assert page.js("const { top, bottom } = getSelection().getRangeAt(0).getBoundingClientRect(); return top > 52 && bottom < document.getElementById('form').getBoundingClientRect().top")


# The hub gets a message, but its answer is lost on the way.
LOST = """
const real = window.fetch;
window.lost = 1;
window.fetch = async (where, how) => {
  const answer = await real(where, how);
  if (how?.method === "POST" && where === "/api/chat" && window.lost-- > 0) throw new TypeError("lost");
  return answer;
};
"""


def test_what_could_not_be_sent_waits_in_the_box_and_is_never_sent_twice(chat):
    page = chat.open(before=LOST)
    page.send("한 번만 보낼 글")
    page.shows("#asks", "다시 시도")
    page.until("return document.getElementById('text').value", "한 번만 보낼 글")
    page.click("#asks button", "다시 시도")
    page.until("return document.getElementById('text').value", "")
    page.count(".own", 1)
    assert [m["text"] for m in chat.get()["messages"]] == ["한 번만 보낼 글"]


def test_trying_again_sends_what_was_not_sent_and_nothing_else(chat):
    page = chat.open(before=LOST)
    page.send("모두 읽을 글")
    page.shows("#asks", "다시 시도")
    # What is half written in another view stays there, and there nothing failed.
    page.click(".row", "novel")
    page.shows("#aim", "^novel에게$")
    page.count("#asks .bad", 0)
    page.type("쓰다 만 글")
    page.click(".row", "전체 대화")
    page.click("#asks button", "다시 시도")
    page.until("return text.value", "")
    page.click(".row", "novel")
    page.until("return text.value", "쓰다 만 글")
    # The same for an answer in a notification while something is half written.
    chat.ask("novel", "read")
    asked = chat.says("novel", "제목은 무엇으로 할까요?")
    page.count(".quick", 1)
    page.js(f"window.lost = 1; window.agentChat.reply({asked}, '봄 강가')")
    page.shows("#asks", "봄 강가.*다시 시도")
    page.click("#asks button", "다시 시도")
    page.count("#asks .bad", 0)
    page.until("return text.value", "쓰다 만 글")
    assert [m["text"] for m in chat.get()["messages"] if m["sender"] == "owner"] == ["모두 읽을 글", "봄 강가"]


def test_a_key_stays_while_the_page_asks_how_the_connection_stands(chat):
    page = chat.open(before="""
        const real = window.fetch;
        window.asked = 0;
        window.fetch = (where, how) => where !== "/api/muse" ? real(where, how)
          : Promise.resolve(new Response(JSON.stringify({ available: true, key: false, paired: false, connected: false, step: window.asked++ % 2 ? "x" : null, name: "" })));""")
    page.click("#help")
    page.click("dialog .muse button")
    page.count(".key input", 1)
    page.js("document.querySelector('.key input').focus()")
    page.type("mgst_")
    asked = page.js("return window.asked")
    page.until(f"return window.asked > {asked + 2}")
    page.type("abc")
    page.until("return document.querySelector('.key input').value", "mgst_abc")


def test_the_app_hears_what_it_needs_and_can_answer(chat, store):
    (chat.home / "one.png").write_bytes(PNG)
    page = chat.open()
    assert len(page.told("holes")) == 2
    page.js("window.isWatched = false")
    first = chat.says("web", "@owner **결제** 화면이에요. 지금 올릴까요?")
    page.count("#agents .asks", 1)
    chat.until(lambda: page.told("news"))
    assert page.told("news") == {"id": first, "sender": "web", "title": "web의 질문", "text": "결제 화면이에요. 지금 올릴까요?", "answer": True, "picture": None}
    assert page.told("unread") == 1
    assert page.told("state")["questions"] == [{"id": first, "title": "web: 결제 화면이에요. 지금 올릴까요?"}]
    assert page.js(f"return window.agentChat.reply({first}, '응')") is True
    assert chat.last() == ("응", ["web"], first)
    # Its picture is copied only after the message has come.
    second = chat.says("novel", f"표지예요. {chat.home}/one.png")
    chat.until(lambda: page.told("news")["id"] == second)
    assert re.fullmatch(r"[0-9a-f]{20}-small\.\w+", page.told("news")["picture"])
    # Of a long report the question comes first, and a table is read as text.
    chat.ask("web", "read")
    third = chat.says("web", "오늘 보고서예요.\n\n| 항목 | 오늘 |\n|---|---:|\n| 방문 | 1,391 |\n\n" + "주문이 늘었어요. " * 20 + "\n\n내일도 보낼까요?")
    chat.until(lambda: page.told("news")["id"] == third)
    assert page.told("news")["text"].startswith("내일도 보낼까요?") and "---" not in page.told("news")["text"]
    chat.until(lambda: page.told("state")["questions"])
    assert page.told("state")["questions"][0]["title"].startswith("web: 내일도 보낼까요?")
    # What the chat itself says needs no answer.
    page.js(f"return await window.agentChat.reply({second}, '좋아요. 7장에도 넣어 줄래?')")
    store.db.execute("update agents set seen = ? where name = 'novel'", (ago(minutes=5),))
    chat.until(lambda: page.told("news")["sender"] == "Agent Chat")
    assert page.told("news")["answer"] is False
    page.js("window.isWatched = true; dispatchEvent(new Event('focus'))")
    chat.until(lambda: page.told("unread") == 0)


def test_a_question_that_was_clicked_in_a_notification_is_answered(chat):
    for name in ("web", "novel"):
        chat.says(name, "이대로 할까요?")
    page = chat.open()
    page.shows("#aim", "^모두에게$")
    page.js("window.agentChat.showNews(2)")
    page.shows("#aim", "^novel에게$")
    page.send("응")
    page.count(".own", 1)
    assert chat.last() == ("응", ["novel"], 2)


def test_what_nobody_can_get_says_so(chat, store):
    chat.says("web", "Done.")
    for name in chat.keys:
        store.leave(name)
    page = chat.open()
    page.shows("#nobody", "지금 AI가 없어요")
    assert "다음에 들어온 AI가 받아요" in page.js("return text.placeholder")
    page.type("이거 봐 줘")
    page.press("Enter")
    page.shows(".own .meta", "지금 AI가 없어요. 들어오면 받아요")


def test_the_look_outlasts_a_change_of_the_port(chat):
    # The page's own memory belongs to its address, and a new page here starts without any.
    page = chat.open()
    page.press("=", metaKey=True)
    page.click("#fold")
    chat.until(lambda: chat.get()["settings"] == {"zoom": 11, "folded": True})
    page = chat.open()
    page.until("return [document.documentElement.style.fontSize, document.body.classList.contains('folded')]", ["11px", True])


def test_a_click_on_a_notification_may_start_the_app(chat):
    first = chat.says("web", "오늘의 첫 결과예요.")
    for i in range(40):
        chat.says("web", f"{i}번째 결과예요.\n\n두 번째 문단.")
    page = chat.open(before=SLOW, loaded=False)
    page.js(f"window.agentChat.showNews({first})")
    page.count(f'.flash[data-id="{first}"]', 1)


def test_what_is_sent_before_the_chat_is_there_goes_out(chat):
    page = chat.open(before=SLOW, loaded=False)
    page.send("@web 배포는?")
    page.count(".own", 1)
    assert chat.last() == ("@web 배포는?", ["web"], None)


def test_it_fits_every_window_and_size_of_text(chat, store):
    chat.says("web", f"| 항목 | 값 |\n|---|---|\n| {'가' * 80} | 1 |\n\n{'a' * 400}")
    # It has two buttons.
    store.send_out("web")
    page = chat.open()
    page.count(".news", 1)
    page.click(".row", "채팅에 없는")
    page.click(".row", "web")
    page.count("#title .remove", 2)
    for width, folded in ((600, True), (1200, False), (480, True), (760, False)):
        page.ask(size=[width, 420])
        page.until(f"return innerWidth === {width} && document.body.classList.contains('folded')", folded)
        for key in "====0":
            page.press(key, metaKey=True)
            page.until("return [document.documentElement, log].every((node) => node.scrollWidth <= node.clientWidth)")
            assert page.js("return title.lastChild.getBoundingClientRect().right <= tools.getBoundingClientRect().left")


def test_the_app_leaves_room_for_the_list_where_the_page_has_it(chat):
    # The app draws its paper around the list, and its first screen looks like the page.
    app = "".join(file.read_text() for file in sorted((Path(__file__).parents[2] / "mac" / "app").glob("*.swift")))
    page = chat.open()
    list_is = "const list = document.querySelector('aside').getBoundingClientRect(); return [list.width, document.querySelector('main').getBoundingClientRect().left]"
    wide, beside = page.js(list_is)
    page.js("document.body.classList.add('folded')")
    folded, beside_folded = page.js(list_is)
    assert re.findall(r"width: narrow \? (\d+) : (\d+)", app) == [(f"{folded:.0f}", f"{wide:.0f}")]
    assert re.findall(r"aside \{[^}]*width: (\d+)px", app) == [f"{wide:.0f}", f"{folded:.0f}", f"{folded:.0f}"]
    assert re.findall(r"main \{ left: (\d+)px", app) == [f"{beside_folded:.0f}"] * 2 and f"inset: 0 0 0 {beside:.0f}px" in app


def test_each_language_stands_alone(chat, tmp_path):
    (tmp_path / "cover.png").write_bytes(PNG)
    chat.says("web", "@novel Please draw a cover.")
    chat.says("novel", f"@web Here it is: {tmp_path}/cover.png")
    chat.says("web", "Done. All tests pass.")
    chat.says("novel", "Shall I go on?")
    page = chat.open(lang="en")
    page.count("#flow .quick", 1)
    page.click("#flow .to-answer")
    page.shows("#aim", "^to novel$")
    page.shows("#flow .line", "messages, 1 picture(?!s)")
    for button in ("#help", "#open-settings", "#open-pictures"):
        page.click(button)
        assert not re.search("[가-힣]", page.js("return document.body.innerText"))
        page.press("Escape")


def test_right_click_only_where_its_menu_has_something(chat):
    chat.says("web", "바다 건너 온 편지예요. https://example.com/plan")
    page = chat.open()
    page.count(".news a", 1)
    kept = """
        const kept = (node, x = 5, y = 5) => {
          const box = node.getBoundingClientRect(), click = new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: box.left + x, clientY: box.top + y });
          node.dispatchEvent(click);
          return !click.defaultPrevented;
        };
        const body = document.querySelector(".news .body p");
        const before = [kept(log), kept(agents), kept(body), kept(document.querySelector(".news a")), kept(text)];
        getSelection().selectAllChildren(body);
        return [...before, kept(body), kept(log)]"""
    assert page.js(kept) == [False, False, False, True, True, True, False]


def test_the_button_for_larger_text_stays_under_the_pointer(chat):
    page = chat.open()
    page.click("#open-settings")
    page.until("return document.querySelector('dialog').getAnimations().length", 0)
    page.js("""
        const { left, top, width, height } = [...document.querySelectorAll("dialog .sizes button")].at(-1).getBoundingClientRect();
        window.pressThere = () => document.elementFromPoint(left + width / 2, top + height / 2).closest("button").click();""")
    sizes = [page.js("pressThere(); return at.text('.percent')") for _ in range(4)]
    assert sizes == ["110%", "120%", "135%", "150%"]


def test_a_new_version_can_be_had_in_the_settings(chat):
    page = chat.open()
    page.click("#open-settings")
    names = "return [...document.querySelectorAll('dialog .set:not(.ais) b')].filter((one) => one.offsetWidth).map((one) => one.innerText)"
    # What the app has not told does not show.
    usual = ["알림", "글자 크기", "로그인할 때 열기", "AI 연결", "핸드폰에서 쓰기", "대화 기록 지우기"]
    page.until(names, usual)
    page.js("agentChat.setUpdates({ own: '0.3.0', newest: '', busy: false, failed: false })")
    page.shows("dialog .version", "Agent Chat 0.3.0")
    assert page.js(names) == usual
    page.js("agentChat.setUpdates({ own: '0.3.0', newest: '0.3.1', busy: false, failed: false })")
    page.until(names, ["새 버전 0.3.1", *usual])
    page.shows("dialog", "새 버전 0.3.1\\s+앱이 잠깐 닫혔다가 다시 열려요")
    page.click("dialog .btn", "업데이트")
    chat.until(lambda: page.told("update") is True)
    page.js("agentChat.setUpdates({ own: '0.3.0', newest: '0.3.1', busy: true, failed: false })")
    page.until("return [...document.querySelectorAll('dialog .btn.go')].map((one) => [one.innerText, one.disabled])[0]", ["받는 중…", True])
    page.js("agentChat.setUpdates({ own: '0.3.0', newest: '0.3.1', busy: false, failed: true })")
    page.shows("dialog", "지난번에는 채팅이 켜지지 않아서 지금 버전으로 돌아왔어요")


def test_the_app_changes_its_version_only_while_nobody_would_notice(chat, store):
    page = chat.open(before="""
        const real = window.fetch;
        window.reads = false;
        window.fetch = async (where, how) => where === "/api/phone" ? new Response(JSON.stringify({ reads: window.reads })) : real(where, how);""")
    calm = "return await agentChat.isCalm()"
    page.until(calm, True)
    # Something was just said.
    chat.says("web", "다 됐어요.")
    page.shows("#flow", "다 됐어요")
    assert page.js(calm) is False
    store.db.execute("update messages set at = ?", (ago(minutes=3),))
    page.reload()
    page.until(calm, True)
    page.js("window.reads = true")
    assert page.js(calm) is False
    page.js("window.reads = false")
    # An open sheet comes back as it was, but not a key that is half typed there.
    page.click("#open-settings")
    page.until(calm, True)
    page.js("document.querySelector('dialog').append(document.createElement('input'))")
    assert page.js(calm) is False
    page.press("Escape")
    page.until(calm, True)
    # One of the AIs begins to work.
    httpx2.post(chat.url + "/api/chat", json={"text": "@web 시험을 돌려 줘"}).raise_for_status()
    chat.ask("web", "read")
    store.db.execute("update messages set at = ?", (ago(minutes=3),))
    page.reload()
    page.count("#agents .working", 1)
    assert page.js(calm) is False


# The hub, played for the connections: answers holds what each path says, and posted what the page wrote there.
LINKS = """
const real = window.fetch;
window.posted = [];
window.answers = {};
window.fetch = async (where, how) => {
  if (!(where in answers)) return real(where, how);
  const asked = how?.body && JSON.parse(how.body);
  if (asked) posted.push(asked);
  return new Response(JSON.stringify(answers[where](asked)));
};
"""


def test_the_phone_is_connected_in_three_steps(chat):
    page = chat.open(before=LINKS + """
        window.link = { ready: true, set_up: false, connected: false, here: false, came: false, problem: null };
        answers["/api/phone"] = (asked) => {
          if (asked?.connect) Object.assign(link, { set_up: true, connected: true });
          if (asked?.renew) Object.assign(link, { came: false, here: false });
          return asked?.code ? { code: "agentchat:1:x", squares: ["10", "01"], app: ["111", "101", "111"] } : link;
        };""")
    page.click("#open-settings")
    page.js("[...document.querySelectorAll('dialog .set li')].find((one) => one.innerText.startsWith('핸드폰에서 쓰기')).querySelector('button').click()")
    # Cloudflare is there already, so the first step is done by itself; the code for the app comes first, alone.
    page.shows("dialog[open]", "핸드폰에 앱 설치하기")
    page.until("return document.querySelector('.qr svg')?.getAttribute('viewBox')", "0 0 3 3")
    assert page.js("return posted.map((one) => Object.keys(one)[0])") == ["connect", "code"]
    page.count(".qr", 1)
    page.click("dialog .btn", "설치했어요")
    page.until("return document.querySelector('.qr svg')?.getAttribute('viewBox')", "0 0 2 2")
    page.count(".qr", 1)
    # Whoever pressed too early finds the way back.
    page.click("dialog button", "앱 받는 코드 보기")
    page.until("return document.querySelector('.qr svg')?.getAttribute('viewBox')", "0 0 3 3")
    page.click("dialog .btn", "설치했어요")
    page.js("Object.assign(link, { came: true, here: true })")
    page.shows("dialog[open]", "핸드폰이 연결돼 있어요")
    page.count(".qr", 0)
    # A lost phone is cut off, and the next one begins with the app.
    page.click("dialog button", "새 코드")
    page.shows("dialog.sure", "지금 연결된 핸드폰은 바로 끊겨요")
    page.click("dialog.sure .btn", "새 코드")
    page.until("return document.querySelector('.qr svg')?.getAttribute('viewBox')", "0 0 3 3")
    # One that its owner has disconnected there has the app already.
    page.click("dialog .btn", "설치했어요")
    page.js("Object.assign(link, { came: true, here: true })")
    page.shows("dialog[open]", "핸드폰이 연결돼 있어요")
    page.js("Object.assign(link, { came: false, here: false, left: true })")
    page.until("return document.querySelector('.qr svg')?.getAttribute('viewBox')", "0 0 2 2")
    # If the Mac heard nothing of that, it says what helps.
    page.js("Object.assign(link, { came: true })")
    page.shows("dialog[open]", "앱을 열면 다시 이어져요. 핸드폰에서 끊었거나 앱을 새로 깔았으면 ‘새\\s코드’를 누르세요")


def test_a_pickle_of_version_02_can_be_connected_anew(chat, store):
    store.add_agent("pickle")
    page = chat.open(before=LINKS + """
        window.link = { ready: true, set_up: true, connected: true, came: true, invites: true, old: "agent-chat-1a2b" };
        answers["/api/pickle"] = (asked) => (asked?.connect && Object.assign(link, { came: false, old: "" }), link);""")
    page.click("#help")
    page.click("dialog .pickle button")
    page.shows("dialog[open]", "새로 연결하기")
    page.click("dialog button", "새로 연결하기")
    page.shows("dialog.sure", "부를 때 바로 와요.*Cloudflare에서 ‘agent-chat-1a2b’를 지워도 돼요")
    page.click("dialog.sure .btn", "취소")
    page.count("dialog.sure", 0)
    assert page.js("return posted") == []
    page.click("dialog button", "새로 연결하기")
    page.click("dialog.sure .btn", "새로 연결")
    page.shows("dialog[open]", "복사해서 Pickle 앱에서 Pickle에게 보내세요")
    assert page.js("return posted.map((one) => one.connect)") == [True]
    page.shows("dialog[open]", "초대장 복사")


def test_a_long_report_is_read_from_its_beginning(chat):
    for i in range(12):
        chat.says("web", f"{i}번째 결과예요.\n\n두 번째 문단.")
    page = chat.open()
    page.until("return at.isEnd()")
    table = "\n".join(["| 화면 | 시간 |", "|---|---|", *(f"| {i}번 | {i} ms |" for i in range(60))])
    report = chat.says("web", "첫 화면이 두 배 빨라졌어요.\n\n" + table)
    page.until(f"const top = at.top({report}); return top > 50 && top < 80")
    # It is being read, so it counts as seen, and what comes next does not take it away.
    chat.until(lambda: chat.get()["seen"] == report)
    chat.says("novel", "짧은 소식이에요.")
    page.shows("#jump", "새 글 1개")
    assert 50 < page.js(f"return at.top({report})") < 80
    # Who writes a long text knows how it begins.
    page.send("이 표를 고쳐 줘.\n" * 60)
    page.count(".own", 1)
    page.until("return at.isEnd()")


def test_a_long_text_unfolds_below_what_is_read(chat):
    for i in range(3):
        chat.says("novel", f"{i}번째 인사예요.")
    long = chat.says("web", "\n\n".join(f"{i}번째 문단이에요. 무엇이 어떻게 바뀌었는지 적었어요." for i in range(40)))
    for i in range(20):
        chat.says("novel", f"{i}번째 소식이에요.\n\n두 번째 문단.")
    page = chat.open()
    page.until("return at.isEnd()")
    page.js(f"document.querySelector('[data-id=\"{long}\"]').scrollIntoView()")
    before = page.js(f"return at.top({long})")
    page.click(".more", "더 보기")
    assert page.js(f"return at.top({long})") == before
    # What folds keeps its button under the finger.
    page.js("document.querySelector('.more').scrollIntoView({ block: 'center' })")
    button = "return Math.round(document.querySelector('.more').getBoundingClientRect().top)"
    before = page.js(button)
    page.click(".more", "접기")
    assert page.js(button) == before


def test_the_way_down_leads_to_the_first_new_message(chat):
    for i in range(30):
        chat.says("web", f"{i}번째 결과예요.\n\n두 번째 문단.")
    page = chat.open()
    page.until("return at.isEnd()")
    page.scroll(-1500)
    page.until("return !jump.hidden")
    new = [chat.says("novel", f"새 소식 {i}이에요.\n\n두 번째 문단.\n\n세 번째 문단.") for i in range(12)]
    page.shows("#jump", "새 글 12개")
    page.click("#jump")
    page.until(f"const top = at.top({new[0]}); return top > 60 && top < 140")
    # What begins in the window counts as seen, the rest does not.
    page.shows("#jump", "새 글 [1-9]개")
    page.click("#jump")
    page.until("return at.isEnd()")
    chat.until(lambda: chat.get()["seen"] == new[-1])


CHOOSE = """
window.choose = (words) => [...document.querySelectorAll("#suggest li")].find((li) => li.innerText.includes(words))
  .dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true }));
"""


def test_the_button_at_the_box_changes_whom_it_goes_to(chat):
    page = chat.open(before=CHOOSE)
    page.type("오늘 한 일을 정리해 줘")
    for name, text, to in (("novel", "@novel 오늘 한 일을 정리해 줘", "novel에게"), ("web", "@web 오늘 한 일을 정리해 줘", "web에게"), ("다 같이 답하고", "오늘 한 일을 정리해 줘", "모두에게")):
        page.click("#aim")
        page.js(f"choose({json.dumps(name)})")
        assert page.js("return [text.value, suggest.hidden]") == [text, True]
        page.shows("#aim", f"^{to}$")
    # With an @ in the text it calls one more, as before.
    page.type(" @we")
    page.js("choose('web')")
    page.shows("#aim", "^web에게$")
    page.js("getSelection().selectAllChildren(text); text.value = ''; text.oninput()")
    # What goes to somebody else leaves a question open.
    asked = chat.says("web", "@owner 지금 올릴까요?")
    page.count("#flow .quick", 1)
    page.shows("#aim", "^모두에게$")
    page.type("먼저 이 장부터 끝내 줘")
    page.click("#aim")
    page.js("choose('novel')")
    page.press("Enter")
    page.count(".own", 1)
    assert chat.last() == ("@novel 먼저 이 장부터 끝내 줘", ["novel"], None)
    assert [q["id"] for q in chat.get()["questions"]] == [asked]
    # Nor if the owner has begun it as one.
    page.click(f'[data-id="{asked}"] .acts button')
    page.shows("#aim", "^web에게$")
    page.type("표지를 먼저 보여 줘")
    page.click("#aim")
    page.js("choose('novel')")
    page.press("Enter")
    page.count(".own", 2)
    assert chat.last() == ("@novel 표지를 먼저 보여 줘", ["novel"], None)


@pytest.mark.parametrize("where", ["open", "phone"])
def test_what_follows_a_message_is_no_answer_to_somebody_else(chat, where):
    asked = chat.says("novel", "@owner 4장 제목은 어느 쪽이 좋아요?\n\n- 안개\n- 편지")
    page = getattr(chat, where)()
    page.count("#flow .quick", 1)
    page.js("text.focus()")
    page.type("@web 버튼은 둥글게")
    page.click("#send")
    page.count(".own", 1)
    page.shows("#aim", "^모두에게$")
    page.type("글꼴도 조금 키워 줘")
    page.click("#send")
    page.count(".own", 2)
    assert chat.last() == ("글꼴도 조금 키워 줘", [], None)
    assert [q["id"] for q in chat.get()["questions"]] == [asked]


def test_a_search_for_a_phrase_leads_to_the_phrase(chat):
    chat.says("web", "모두 1,150 ms가 걸려요.\n\n바꿀 곳은 두 군데예요.")
    chat.says("novel", "군데군데 두 줄씩 비웠어요.")
    page = chat.open()
    page.press("f", metaKey=True)
    page.type("두 군데")
    page.count(".hit", 2)
    assert page.js("return [...document.querySelectorAll('.hit')].map((hit) => [...hit.querySelectorAll('mark')].map((mark) => mark.innerText))") == [["군데", "군데", "두"], ["두 군데"]]
    page.click(".hit", "모두 1,150")
    page.until("return String(getSelection())", "두 군데")


def test_a_picture_has_its_room_before_it_is_there(chat):
    page = chat.open()
    # Where the app may not look itself, the session knows how large it is.
    chat.ask("web", "send", text="표지예요. /Volumes/E/one.png", reply_to=0, sizes={"/Volumes/E/one.png": [300, 100], "/Volumes/E/two.png": ["a", 0]})
    page.count(".pic.closed.soon", 1)
    page.until("const { offsetWidth, offsetHeight } = document.querySelector('.pic'); return Math.round(offsetWidth / offsetHeight * 10)", 30)
