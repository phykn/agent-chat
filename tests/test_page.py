"""The page as the owner uses it, in the WebKit of this Mac, which also shows it in the app (page.swift)."""
import json
import re
import select
import shutil
import socket
import subprocess
import time
from pathlib import Path

import httpx2
import pytest
from test_session import PNG

from agent_chat.agents import codex
from agent_chat.agents.claude import ClaudeSessions
from agent_chat.agents.codex import CodexSessions
from agent_chat.core.hub import Hub
from agent_chat.core.lines import NO_FOLDER
from agent_chat.core.store import ago

pytestmark = pytest.mark.skipif(not shutil.which("swiftc"), reason="needs swiftc, which comes with Xcode's command line tools")

# What the tests do in the page. Everything is found by a CSS selector and, if there are several, by the words in it.
HELPERS = """
// As in the oldest macOS that the app runs on, 14.0: without what WebKit has learnt since.
for (const [what, later] of [[Map, "groupBy"], [Object, "groupBy"], [Promise, "try withResolvers"], [URL, "parse"], [RegExp, "escape"],
  [Element.prototype, "checkVisibility moveBefore"], [Document.prototype, "startViewTransition"], [window, "requestIdleCallback"],
  [Object.getPrototypeOf(Object.getPrototypeOf([].values())), "drop every filter find flatMap forEach map reduce some take toArray"]])
  for (const name of later.split(" ")) delete what[name];
window.isWatched = true;
document.hasFocus = () => window.isWatched;
window.errors = [];
addEventListener("error", (e) => errors.push(e.message));
addEventListener("unhandledrejection", (e) => errors.push(String(e.reason?.stack || e.reason)));
const find = (which, words = "") => [...document.querySelectorAll(which)].find((node) => node.innerText.includes(words));
window.at = {
  text: (which) => find(which)?.innerText ?? null,
  count: (which) => document.querySelectorAll(which).length,
  click: (which, words) => find(which, words).click(),
  type: (text) => document.execCommand("insertText", false, text),
  press: (key, more) => document.activeElement.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, ...more })),
  isEnd: () => at.count("#flow .item") > 1 && log.scrollHeight - log.scrollTop - log.clientHeight < 1,
  // The first message in sight, and where it stands.
  reading: () => {
    const node = [...document.querySelectorAll("#flow [data-id]")].find((one) => one.getBoundingClientRect().top > 60);
    return [node.dataset.id, at.top(node.dataset.id)];
  },
  top: (id) => {
    const node = document.querySelector(`#flow [data-id="${id}"]`);
    return node && Math.round(node.getBoundingClientRect().top);
  },
  // Where each message in sight stands.
  tops: () => Object.fromEntries([...document.querySelectorAll("#flow [data-id]")].map((one) => [one.dataset.id, at.top(one.dataset.id)])
    .filter(([, top]) => top > 60 && top < innerHeight)),
};
"""

# A hub that has just started takes its time.
SLOW = """
const real = window.fetch;
window.fetch = async (where, how) => {
  await new Promise((done) => setTimeout(done, 300));
  return real(where, how);
};
"""

# The app of the phone, played: what the page asks goes to the hub, and what the hub tells comes back.
PHONE = """
// As in Android: the page of an app that is closed has the focus still.
document.hasFocus = () => true;
window.isHidden = false;
Object.defineProperty(document, "hidden", { get: () => isHidden });
window.hide = (on) => {
  window.isHidden = on;
  document.dispatchEvent(new Event("visibilitychange"));
};
// The connection, which can be cut; and the app is closed, and opened again.
window.connect = () => {
  window.isCut = false;
  window.events = new EventSource("/api/events");
  events.onopen = () => agentPhonePage.line(true, null);
  events.onmessage = (e) => agentPhonePage.says(e.data);
};
window.offline = { what: "인터넷이 끊겼어요", more: "다시 연결되면 저절로 이어져요.", again: "다시 시도" };
window.cut = (why = offline) => {
  window.isCut = true;
  events.close();
  agentPhonePage.line(false, why);
};
window.leave = () => {
  events.close();
  agentPhonePage.rest();
  hide(true);
};
window.come = () => {
  hide(false);
  connect();
};
window.toldPhone = [];
window.askedPhone = [];
window.agentPhone = {
  ask(id, path, body) {
    askedPhone.push(path);
    // The app waits a while for a connection before it gives up.
    const until = Date.now() + (window.patience || 100);
    const go = () => !window.isCut ? fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body } : {})
      .then(async (res) => {
        const text = await res.text();
        if (window.lag) await new Promise((done) => setTimeout(done, lag));
        agentPhonePage.answered(id, res.status, text);
      }, () => agentPhonePage.answered(id, 0, ""))
      : Date.now() < until ? setTimeout(go, 20) : agentPhonePage.answered(id, 0, "");
    go();
  },
  scale: () => 1.2,
  kept: () => window.keptChat || "",
  keep: (text) => { window.keptChat = text; },
  memory: () => localStorage.getItem("noted") || "",
  remember: (text) => localStorage.setItem("noted", text),
  tell(said) {
    const message = JSON.parse(said);
    toldPhone.push(message);
    if (!message.ready) return;
    agentPhonePage.phone({ notify: true, allowed: true, saves: false, lock: true, canLock: true, own: "0.3.0", newest: "0.3.0", update: "" });
    if (window.isCut) agentPhonePage.line(false, null); else connect();
  },
};
"""


@pytest.fixture(scope="session")
def program(tmp_path_factory):
    program = tmp_path_factory.mktemp("page") / "page"
    subprocess.run(["swiftc", "-o", program, Path(__file__).with_name("page.swift")], check=True)
    return program


class Page:
    def __init__(self, program, url, lang, before, app, loaded):
        self.process = subprocess.Popen([program, url, HELPERS + before, *(["app"] if app else []), "-AppleLanguages", f"({lang})"],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.until("return Boolean(window.agentChat)" + " && at.count('#agents .row') > 1" * loaded)

    def ask(self, **what):
        self.process.stdin.write(json.dumps(what) + "\n")
        self.process.stdin.flush()
        if not select.select([self.process.stdout], [], [], 60)[0]:
            self.process.kill()
            pytest.fail(f"the page hangs at {what}")
        answer = json.loads(self.process.stdout.readline())
        assert "error" not in answer, f"{answer['error']} in {what}"
        return answer.get("is")

    def js(self, code):
        return self.ask(js=code)

    def until(self, code, want=True):
        """Waits until this is so: a value, or words that a text has."""
        end = time.monotonic() + 5
        while True:
            is_so = (had := self.js(code)) == want or isinstance(want, re.Pattern) and bool(want.search(had or ""))
            if is_so:
                return
            assert time.monotonic() < end, f"{code}: {had!r} instead of {want!r}"
            time.sleep(0.02)

    def reload(self):
        self.js("window.isOld = true")
        self.ask(reload=True)
        self.until("return Boolean(window.agentChat) && !window.isOld && at.count('#agents .row') > 1")

    def shows(self, which, words):
        self.until(f"return at.text({json.dumps(which)})", re.compile(words, re.S))

    def count(self, which, number):
        self.until(f"return at.count({json.dumps(which)})", number)

    def click(self, which, words=""):
        self.js(f"at.click({json.dumps(which)}, {json.dumps(words)})")

    def type(self, text):
        self.js(f"at.type({json.dumps(text)})")

    def press(self, key, **more):
        self.js(f"at.press({json.dumps(key)}, {json.dumps(more)})")

    def send(self, text):
        self.type(text)
        self.press("Enter")

    def scroll(self, by):
        self.js(f"document.getElementById('log').scrollTop += {by}")

    def told(self, key):
        """What the page last told the app of this."""
        return next((said[key] for said in reversed(self.ask(told=True)) if key in said), None)


class Chat:
    """The hub with two sessions, web and novel, and the pages that are open."""
    def __init__(self, program, url, home, keys):
        self.program, self.url, self.home, self.keys = program, url, home, keys
        self.pages = []

    def ask(self, name, command, **more):
        """What a session does, by its own way in."""
        with socket.socket(socket.AF_UNIX) as line:
            line.connect(str(self.home / "hub.sock"))
            line.sendall(json.dumps({"command": command, "key": self.keys[name], "folder": str(self.home)} | more).encode() + b"\n")
            with line.makefile("rb") as answers:
                return json.loads(answers.readline())

    def says(self, name, text, reply_to=0):
        return self.ask(name, "send", text=text, reply_to=reply_to)["id"]

    def get(self):
        return httpx2.get(self.url + "/api/chat").json()

    def until(self, done):
        end = time.monotonic() + 5
        while not done():
            assert time.monotonic() < end, "it did not happen"
            time.sleep(0.02)

    def last(self):
        """What the owner wrote last: text, whom it is for and what it answers."""
        for m in reversed(self.get()["messages"]):
            if m["sender"] == "owner":
                return m["text"], m["to"], m["reply_to"]

    def open(self, lang="ko", before="", app=True, loaded=True):
        self.pages.append(Page(self.program, self.url, lang, before, app, loaded))
        return self.pages[-1]

    def phone(self, before="", **more):
        page = self.open(before=PHONE + before, app=False, **more)
        page.ask(size=[393, 760])
        page.until("return innerWidth", 393)
        return page


@pytest.fixture
def chat(program, store, start_hub, tmp_path, monkeypatch):
    # The hub says at once who has left, not only after its first seconds.
    monkeypatch.setattr("agent_chat.core.hub.SETTLING", 0)
    chat = Chat(program, f"http://127.0.0.1:{start_hub()}", tmp_path, {name: store.add_agent(name) for name in ("web", "novel")})
    for name in chat.keys:
        chat.ask(name, "read")
    yield chat
    try:
        for page in chat.pages:
            assert page.js("return window.errors") == []
            assert not re.search(r"\b(undefined|null|NaN)\b|\[object", page.js("return document.body.innerText"))
    finally:
        for page in chat.pages:
            page.process.kill()
            page.process.wait()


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


def test_what_works_with_its_window_closed_can_be_stopped(chat, store, monkeypatch):
    unseen, halted = set(), []
    monkeypatch.setattr(Hub, "opens", lambda self, row, msg=None: row["name"] == "novel" and (not msg or self.calls_closed(row, msg)))
    monkeypatch.setattr(ClaudeSessions, "is_running", lambda self, name: name in unseen)
    monkeypatch.setattr(Hub, "halt", lambda self, name: (halted.append(name), unseen.discard(name), self.tell_app()))
    store.db.execute("update agents set seen = ? where name = 'novel'", (ago(minutes=10),))
    page = chat.open()
    page.click(".row", "novel")
    page.shows("#title .state", "창이 닫혀 있어요. 이름으로 부르면 와요")
    page.shows("#title .btn", "목록에서 지우기")
    page.send("7장을 고쳐 줘")
    page.shows("#agents .row[aria-pressed=true]", "부르는 중")
    # It has begun, and nobody sees it.
    unseen.add("novel")
    chat.ask("novel", "read")
    page.shows("#agents .row[aria-pressed=true]", "창 없이 일하는 중")
    page.shows("#title .state", "끝날 때까지 그 창을 열지 마세요")
    page.count("#agents .you.stuck", 0)
    page.click("#title .btn", "멈추기")
    page.shows("dialog[open]", "novel: 멈출까요\\?.*지금 하던 일은 그만둬요")
    page.click("dialog[open] .btn", "멈추기")
    page.until("return document.querySelector('#title .btn')?.innerText !== '멈추기'")
    assert halted == ["novel"]


def test_a_closed_session_that_cannot_be_opened_can_leave_the_list(chat, store, monkeypatch):
    monkeypatch.setattr(Hub, "is_closed", lambda self, row: row["name"] == "novel")
    monkeypatch.setattr(Hub, "obstacle", lambda self, row: NO_FOLDER)
    store.db.execute("update agents set seen = ? where name = 'novel'", (ago(minutes=10),))
    page = chat.open()
    page.click(".row", "novel")
    page.shows("#title .state", "창이 닫혀 있고, 일하던 폴더나 대화가 없어져서 열지 못해요")
    page.click("#title .btn", "목록에서 지우기")
    page.shows("dialog[open]", "novel: 목록에서 지울까요\\?.*나눈 글은 남아요")
    page.click("dialog[open] .btn", "지우기")
    page.until("return at.text('#agents').includes('novel')", False)
    page.shows("#agents .row[aria-pressed=true]", "전체 대화")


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
    page.shows("#aim", "^web에게$")
    page.count("#agents .asks", 1)
    # How the AIs call the owner is not the owner's business.
    page.shows(".news .lead", "^결제 화면을 고쳤어요.$")
    page.click(".news .acts button:last-child")
    assert page.told("copy") == "결제 화면을 고쳤어요. 지금 올릴까요?"
    # Something else comes first; the question stays, and one click answers it.
    page.press("Escape")
    page.shows("#aim", "^모두에게$")
    page.click(".quick button")
    page.count("#agents .asks", 0)
    assert chat.last() == ("그렇게 해 줘", ["web"], first)
    chat.ask("web", "read")
    for i in range(30):
        chat.says("web", f"{i}번째 결과예요.\n\n두 번째 문단.")
    second = chat.says("novel", "제목은 무엇으로 할까요?")
    page.shows("#aim", "^novel에게$")
    # Out of sight it stands above the box.
    page.scroll(-2000)
    page.shows("#asks", "novel의 질문.*제목은 무엇으로 할까요")
    page.send("봄 강가")
    page.count("#agents .asks", 0)
    assert chat.last() == ("봄 강가", ["novel"], second)
    chat.ask("novel", "read")
    chat.says("novel", "제목을 넣었어요. @owner 표지도 바꿀까요?")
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


def test_the_next_question_shows_at_once_after_one_is_put_away(chat):
    page = chat.open()
    for i in range(30):
        chat.says("web", f"{i}번째 결과예요.\n\n두 번째 문단.")
    chat.says("web", "@owner 지금 올릴까요?")
    chat.says("novel", "@owner 표지도 바꿀까요?")
    page.shows("#aim", "^web에게$")
    page.scroll(-2000)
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


def test_what_there_is_to_choose_from_can_be_pressed(chat):
    page = chat.open()
    offered = "return [...document.querySelectorAll('#flow .item:last-child .quick button')].filter((one) => one.offsetWidth).map((one) => one.innerText)"
    asked = chat.says("web", "준비됐어요. 언제 올릴까요?\n\n- 지금 바로\n- **밤 11시**에\n- 내일")
    page.until(offered, ["지금 바로", "밤 11시에", "내일", "답 안 하기"])
    page.click(".quick button", "밤 11시에")
    page.count(".quick", 0)
    assert chat.last() == ("밤 11시에", ["web"], asked)
    # The list may come first, and something else can still be written.
    page.type("잠깐")
    chat.says("novel", "1. 겨울\n2. 여름\n\n어느 쪽으로 할까요?")
    page.until(offered, ["겨울", "여름", "직접 쓰기", "답 안 하기"])
    # What stands under a question that wants a yes are facts.
    chat.says("novel", "지금 올릴까요?\n\n- 바뀐 파일: 3개\n- 걸리는 시간: 2분")
    page.until(offered, ["그렇게 해 줘", "답하기", "답 안 하기"])


def test_the_phone_offers_the_same_in_its_notifications(chat):
    """The same cases as in WordsTest.kt."""
    page = chat.open()
    for case in json.loads(Path(__file__).with_name("questions.json").read_text()):
        said = page.js(f"""
            const {{ isYesNo, picks, question, shown }} = await import("/page/shared/text.js"), text = shown({{ text: {json.dumps(case["text"])}, to: [] }}), [, asked] = question(text);
            return {{ yes: Boolean(asked) && isYesNo(asked), picks: picks(text) }}""")
        assert said == {"yes": case["yes"], "picks": case["picks"]}, case["text"]


def test_an_answer_goes_to_whom_it_was_begun_for(chat):
    page = chat.open()
    first = chat.says("web", "지금 올릴까요?")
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
    page.shows("#aim", "^novel에게$")
    # Of two that ask, the one that the box answers is marked.
    chat.ask("web", "read")
    third = chat.says("web", "이제 올릴까요?")
    page.count("#flow .quick", 2)
    page.shows(".aimed", "제목은 무엇으로")
    page.click("#flow .item:not(.aimed) .to-answer")
    page.shows(".aimed", "이제 올릴까요")
    page.shows("#aim", "^web에게$")
    # One in sight can be put away too, and a double click takes only that one.
    page.js("""
        const button = [...document.querySelectorAll("#flow .quick")].at(-1).lastChild;
        for (const detail of [1, 2]) button.dispatchEvent(new MouseEvent("click", { bubbles: true, detail }));""")
    page.count("#flow .quick", 1)
    chat.until(lambda: [m["id"] for m in chat.get()["questions"]] == [second])
    assert third > second


def test_what_is_open_is_there_however_long_ago_it_came(chat, store):
    asked = chat.says("web", "표지는 어느 쪽으로 할까요?")
    chat.says("novel", "오래된 결과예요.")
    for i in range(540):
        store.add_message("novel", f"{i}번째 글이에요.")
    page = chat.open()
    page.shows("#asks", "web의 질문.*표지는 어느 쪽으로")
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
    # Whoever reads there stays there: when more comes, and also when the owner answers there with a click.
    before = page.js("return at.reading()")
    line = "return document.querySelector('.new').nextSibling.dataset.id"
    assert page.js(line) == str(asked)
    chat.says("web", "@novel 표지를 부탁해")
    late = chat.says("novel", "@owner 늦은 소식이에요.")
    page.shows("#jump", "새 글 1개")
    page.click(".quick button", "그렇게 해 줘")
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
        store.add_message("web" if i % 25 and i > 40 else "novel", f"{i}번째 글이에요.")
    page = chat.open(before="""
        const real = window.fetch;
        window.fetch = async (where, how) => {
          const answer = await real(where, how), said = answer.ok && where.includes("before=") && await answer.json();
          // The owner scrolls and somebody writes, before the page hears of either.
          if (said) answer.json = async () => (log.scrollTop -= 300, window.before = at.tops(), setTimeout(window.draw), said);
          return answer;
        };""")
    page.js("window.draw = (await import('/page/views/log.js')).draw")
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
    page.shows("#aim", "^web에게$")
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
    store.leave("web")
    page = chat.open()
    page.count(".news", 1)
    page.click(".row", "web")
    page.count("#title .remove", 1)
    for width, folded in ((600, True), (1200, False), (480, True), (760, False)):
        page.ask(size=[width, 420])
        page.until(f"return innerWidth === {width} && document.body.classList.contains('folded')", folded)
        for key in "====0":
            page.press(key, metaKey=True)
            page.until("return [document.documentElement, log].every((node) => node.scrollWidth <= node.clientWidth)")
            assert page.js("return document.querySelector('#title .remove').getBoundingClientRect().right <= tools.getBoundingClientRect().left")


def test_the_app_leaves_room_for_the_list_where_the_page_has_it(chat):
    # The app draws its paper around the list, and its first screen looks like the page.
    app = (Path(__file__).parents[1] / "mac" / "AgentChat.swift").read_text()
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


def test_the_button_for_larger_text_stays_under_the_pointer(chat):
    page = chat.open()
    page.click("#open-settings")
    page.until("return document.querySelector('dialog').getAnimations().length", 0)
    page.js("""
        const { left, top, width, height } = [...document.querySelectorAll("dialog .sizes button")].at(-1).getBoundingClientRect();
        window.pressThere = () => document.elementFromPoint(left + width / 2, top + height / 2).closest("button").click();""")
    sizes = [page.js("pressThere(); return at.text('.percent')") for _ in range(4)]
    assert sizes == ["110%", "120%", "135%", "150%"]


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
    chat.says("web", "@owner 지금 올릴까요?")
    page = chat.phone()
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


CHOOSE = """
window.choose = (words) => [...document.querySelectorAll("#suggest li")].find((li) => li.innerText.includes(words))
  .dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true }));
"""


def test_the_button_at_the_box_changes_whom_it_goes_to(chat):
    page = chat.open(before=CHOOSE)
    page.type("오늘 한 일을 정리해 줘")
    for name, text, to in (("novel", "@novel 오늘 한 일을 정리해 줘", "novel에게"), ("web", "@web 오늘 한 일을 정리해 줘", "web에게"), ("한 명이 답하면", "오늘 한 일을 정리해 줘", "모두에게")):
        page.click("#aim")
        page.js(f"choose({json.dumps(name)})")
        assert page.js("return [text.value, suggest.hidden]") == [text, True]
        page.shows("#aim", f"^{to}$")
    # With an @ in the text it calls one more, as before.
    page.type(" @we")
    page.js("choose('web')")
    page.shows("#aim", "^web에게$")
    page.js("getSelection().selectAllChildren(text); text.value = ''; text.oninput()")
    # An answer that goes to somebody else is none.
    asked = chat.says("web", "@owner 지금 올릴까요?")
    page.shows("#aim", "^web에게$")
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


def test_several_names_fit_beside_the_box(chat, store):
    chat.keys["diffusion-gan3d-long-run"] = store.add_agent("diffusion-gan3d-long-run")
    chat.ask("diffusion-gan3d-long-run", "read")
    page = chat.phone()
    page.js("text.focus()")
    page.type("@diffusion-gan3d-long-run @novel @web 오늘 뭐 했어?")
    page.shows("#aim", "^(web, novel 외 1|web 외 2)명에게$")
    assert page.js("return aim.title") == "diffusion-gan3d-long-run, novel, web에게"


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


def test_a_picture_has_its_room_before_it_is_there(chat):
    page = chat.open()
    # Where the app may not look itself, the session knows how large it is.
    chat.ask("web", "send", text="표지예요. /Volumes/E/one.png", reply_to=0, sizes={"/Volumes/E/one.png": [300, 100], "/Volumes/E/two.png": ["a", 0]})
    page.count(".pic.closed.soon", 1)
    page.until("const { offsetWidth, offsetHeight } = document.querySelector('.pic'); return Math.round(offsetWidth / offsetHeight * 10)", 30)
