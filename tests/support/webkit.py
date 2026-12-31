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
window.offline = { what: "인터넷이 끊겼어요", more: "인터넷이 다시 되면 알아서 연결돼요.", again: "다시 시도" };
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
  canListen: () => !window.isOldAndroid,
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
    if not shutil.which("swiftc"):
        pytest.skip("needs swiftc, which comes with Xcode's command line tools")
    program = tmp_path_factory.mktemp("page") / "page"
    subprocess.run(["swiftc", "-o", program, Path(__file__).with_name("webkit.swift")], check=True)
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
    monkeypatch.setattr("agent_chat.hub.calling.calls.SETTLING", 0)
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
