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

from agent_chat import codex
from agent_chat.codex import CodexSessions
from agent_chat.store import ago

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


@pytest.fixture
def chat(program, store, start_hub, tmp_path, monkeypatch):
    # The hub says at once who has left, not only after its first seconds.
    monkeypatch.setattr("agent_chat.hub.SETTLING", 0)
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
    page.count(".own", 1)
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
    # The same row for each: in the guide, and in the settings.
    for button in ("#help", "#open-settings"):
        page.click(button)
        page.until("return [...document.querySelectorAll('dialog .ais b')].map((name) => name.innerText).slice(0, 4)", ["Pickle", "Muse", "Claude Code", "Codex"])
        assert page.js("return [...document.querySelectorAll('dialog .ais li')].slice(0, 4).every((row) => row.querySelector('.tile') && row.querySelector('small').innerText && row.querySelector('button'))")
        page.shows("dialog .claude small", "지금 있어요: web, novel")
        page.js("document.querySelector('dialog').close()")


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
    assert chat.get()["questions"] == []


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
    page.js("window.draw = (await import('/page/log.js')).draw")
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
