// The page as a whole: its window, the bar at the top, the keys, what it and the Mac app tell each other, and the start.
import { $, ask, dayOf, el, icon, inApp, KO, memory, ms, named, noteText, onPhone, press, t, tell } from "./shared/base.js";
import { answer, drawBox, letGo, misses, openHere, say, showDraft, size, turnTo } from "./views/box/box.js";
import { hears, loud, stopVoice } from "./views/box/voice.js";
import { agent, chat, here, HUB, isGuest, isOpen, on, saw, setting, setView, start, unseen } from "./shared/chat.js";
import { allState, bringBack, drawList, face, faceState, forget, halt, heardOf, isQuiet, sendOut, stateOf } from "./views/list.js";
import { inView, isForOwner, markNew, newOnes, newSince } from "./views/log/blocks.js";
import { arrived, draw, goTo, onward, reset, resized, sent, whenLooked } from "./views/log/log.js";
import { isBegun, isInView, sight } from "./views/log/sight.js";
import { drawTabs, goBack, isLeft, isSaid } from "./views/phone.js";
import { hide, isLarge, step } from "./views/pictures/viewer.js";
import { drawWall, hang } from "./views/pictures/wall.js";
import { closeOver, isOver, openFind, openPictures, page, turnPage } from "./views/search.js";
import { drawNothing, openGuide } from "./views/sheets/guide.js";
import { drawSheets, openSettings, setBlocked, setLogin, setUpdates } from "./views/sheets/settings.js";
import { inShort, plain } from "./shared/text.js";

document.documentElement.lang = KO ? "ko" : "en";
// On a phone the page has the focus also while its app is closed, and may lack it while it is read.
const isWatched = () => (onPhone ? !document.hidden && !isLeft : document.hasFocus());

/* The bar: what is shown, and the way to what is new */
let up = true, lineSeen = false;
let problem = "";
const TITLES = { wall: t("All Pictures", "모든 그림"), names: t("AIs in the Chat", "채팅에 있는 AI"), more: t("Settings", "설정") };
function drawBar() {
  const now = sight(), a = chat.view && agent(chat.view), title = $("title");
  if (now.news === "here" && isWatched()) lineSeen = true;
  // Most are named after their folder; only another one says more.
  const folder = a?.folder?.split("/").findLast(Boolean), place = folder !== a?.name && folder;
  const news = lineSeen || isOver() || now.news !== "above" ? [] : newOnes();
  // Without a line nobody knows what they are doing now. On the phone it says above why there is none.
  const says = !up ? isSaid ? "" : t("Connecting again…", "다시 연결하고 있어요…") : a ? problem || stateOf(a) : onPhone && (now.atEnd || now.atTop) ? allState() : !now.atTop && now.at && dayOf(now.at);
  // The phone shows neither the list nor the menu bar beside it.
  const kids = isOver() ? [TITLES[page()] && el("b", "", TITLES[page()])]
    : a ? [onPhone && press("round back", t("Back", "뒤로"), goBack, icon("left")), face(a.name, faceState(a)), el("b", "", a.name), says !== "" && el("span", "state", says), place && !onPhone && el("span", "folder", place)]
    : [onPhone ? el("b", "", t("All Messages", "전체 대화")) : el("span", "slot"), says !== "" && el("span", "state", says)];
  // What the bar offers for it. Only one that is not in the chat any more goes from the list, and not on the phone: that cannot be undone.
  const acts = !a || isOver() ? [] : [a.out && [bringBack, t("Bring Back", "다시 부르기"), "enter"], a.unseen && [halt, t("Stop", "멈추기"), "x"],
    !a.out && !a.left && [sendOut, t("Remove from Chat", "내보내기"), "leave"],
    (a.out || a.left) && !isGuest(a.name) && !onPhone && [forget, t("Remove from the List", "목록에서 지우기"), "x"]].filter(Boolean);
  for (const [act, word, mark] of acts) {
    kids.push(press("btn remove", word, async () => {
      problem = await act(a.name);
      drawBar();
    }, el("span", "", word), icon(mark)));
  }
  if (news.length) kids.push(press("btn new-ones", "", () => goTo(news[0].id), icon("up"), t(`${news.length} new`, `새 글 ${news.length}개`)));
  $("bar").classList.toggle("over", isOver() ? $(page()).scrollTop > 0 : !now.atTop);
  $("bar").classList.toggle("wide", !$("wall").hidden);
  const look = JSON.stringify([page(), chat.view, a && [faceState(a), a.state, place, acts.map(([, word]) => word)], says, news[0]?.id, news.length, innerWidth, document.documentElement.style.fontSize]);
  if (title.dataset.look !== look) {
    title.dataset.look = look;
    title.replaceChildren(...kids.filter(Boolean));
    // Names without what they do say nothing, so without room for both it says how many. Of one, the first sentence is enough.
    const state = title.querySelector(".state");
    if (state?.scrollHeight > state?.clientHeight + 2 && (a || onPhone)) state.textContent = a ? says.split(". ")[0] : allState(true);
    tellHoles();
  }
  // The way back down, with what came meanwhile.
  const more = String(unseen().filter(inView).length);
  // Not where it would lie on the bar.
  $("jump").hidden = now.atEnd || onPhone && $("dock").getBoundingClientRect().top - $("bar").getBoundingClientRect().bottom < 56;
  if ($("jump").dataset.count !== more) {
    $("jump").dataset.count = more;
    $("jump").replaceChildren(icon("down"), more > 0 ? el("span", "", t(`${more} new`, `새 글 ${more}개`)) : "");
  }
  drawTabs();
}

// Whoever looks at the end has seen all that this view shows; further up what begins in the window counts as seen.
function looked() {
  if (isWatched() && !isOver() && !isLarge() && !isLeading()) {
    const { atEnd } = sight(), news = unseen().filter((m) => inView(m) && (atEnd || isBegun(m.id)));
    if (news.length) {
      saw(news);
      drawList();
    }
  }
  drawBar();
  drawBox();
  makeRoom();
  tellApp();
}
whenLooked(() => chat.loaded && looked());
// The chat ends above the box. What stands above the box of a phone gets smaller while the owner reads further up; its room at the
// end stays then, or the chat would jump there.
let room = 0;
function makeRoom() {
  const high = $("dock").offsetHeight;
  if (!high || high === room || high < room && !sight().atEnd && ($("asks").firstChild || openHere().length)) return;
  room = high;
  resized(() => $("app").style.setProperty("--dock", high + "px"));
}

/* What the app around the page has to know */
const told = {};
function tellOnce(what, facts) {
  const now = JSON.stringify(facts);
  if (told[what] === now) return;
  told[what] = now;
  tell(facts);
}
function tellApp() {
  tellOnce("unread", { unread: unseen().length });
  tellOnce("state", { state: {
    questions: chat.questions.map((m) => ({ id: m.id, title: `${m.sender}: ${inShort(m, 40).slice(0, 80)}` })),
    working: chat.agents.filter((a) => a.state === "working").map((a) => a.name) } });
}
// Where the strip at the top that moves the window lets clicks through.
function tellHoles() {
  const holes = [...document.querySelectorAll("#fold, #tools, #title button")].map((node) => node.getBoundingClientRect())
    .filter((box) => box.width && box.top < 52).map((box) => [box.x, box.y, box.width, box.height].map(Math.round));
  tellOnce("holes", { holes });
}
const smallOf = (m) => m.pictures?.find((p) => p.small)?.small;
const copied = new Map(); // what waits for a message's picture
// answer: whether the owner can answer it in the notification.
async function notify(m, title, text, answer = m.sender !== HUB) {
  if (isWatched() || chat.settings.notify === false) return;
  // A picture is copied just after its message has come.
  if (m.pictures?.length && !smallOf(m)) await new Promise((done) => (copied.set(m.id, done), setTimeout(done, 1500)));
  copied.delete(m.id);
  if (!isWatched()) tell({ unread: unseen().length, news: { id: m.id, sender: m.sender, title, text: text.slice(0, 300), answer, picture: smallOf(m) || null } });
}
// A session that has gone quiet at its work may wait for a yes that only its own window shows. Said once for each silence.
const saidQuiet = new Set();
function tellQuiet() {
  for (const a of chat.agents.filter(isQuiet)) {
    const key = a.name + heardOf(a);
    if (saidQuiet.has(key)) continue;
    saidQuiet.add(key);
    notify({ id: a.task?.id || chat.messages.at(-1)?.id, sender: a.name }, a.name, stateOf(a) + ".", false);
  }
}

/* What comes from the hub */
let isNew = true; // until the chat is drawn for the first time
on("message", (m, count, from, isLate) => {
  if (m.sender === "owner") {
    // Answered in a notification, or in the middle of the chat with a click: whoever reads there stays there.
    if (!isWatched() || m.reply_to && !sight().atEnd && isInView(m.reply_to)) return;
    markNew(null);
    return sent(m.id);
  }
  if (!m.news) return;
  arrived(m.id);
  const { atEnd } = sight();
  // The line stands before the first one that came while nobody looked, until that one has been seen.
  if (!(isWatched() && atEnd && !isLate) && (newSince() === null || atEnd && (lineSeen || chat.seen >= newSince()))) {
    markNew(from.id);
    lineSeen = false;
  }
  const asks = isOpen(m.id), text = m.sender === HUB ? noteText(m.text) : asks ? inShort(m, 120) : plain(m);
  notify(m, count > 1 ? t(`${count} new messages`, `새 글 ${count}개`) : asks ? t(`${m.sender} asks`, `${m.sender}의 질문`) : m.sender, count > 1 ? `${m.sender}: ${text}` : text);
  $("say").textContent = `${m.sender}: ${text.slice(0, 300)}`;
});
on("change", () => {
  if (isNew && chat.loaded) {
    isNew = false;
    // The switch of version 1.
    if (localStorage.getItem("notify") === "off") setting({ notify: false }).then(() => localStorage.removeItem("notify"), () => {});
    // What the page kept itself is gone when the chat gets another port; the hub has it.
    // The phone keeps its own.
    if (!onPhone) for (const what of ["zoom", "folded"]) if (what in chat.settings) localStorage.setItem(what, chat.settings[what]);
    resize();
    layout();
    const [first] = chat.seen ? unseen() : [];
    if (first) markNew(first.id);
    // An agent that left meanwhile has no view any more.
    if (chat.view && !agent(chat.view)) chat.view = null;
    showDraft();
    reset();
    // Until now the app on the phone has its own cover over this page.
    if (onPhone) $("log").focus();
    tell({ loaded: true });
  } else draw();
  if (wanted) showNews(wanted);
  drawList();
  drawSheets();
  looked();
  tellQuiet();
});
on("view", () => {
  memory.setItem("view", chat.view || "");
  problem = "";
  closeOver();
  reset();
  showDraft();
  drawList();
  drawNothing();
  looked();
  if (!onPhone) $("text").focus();
});
on("picture", (m) => {
  draw();
  hang(m);
  if (smallOf(m)) copied.get(m.id)?.();
});
on("clear", () => {
  reset(true);
  if (isLarge()) hide();
});
let broken; // a short break is not worth a word
on("line", (isUp) => {
  clearTimeout(broken);
  const show = () => {
    up = isUp;
    drawBar();
    if (onPhone) drawList();
  };
  if (isUp) show(); else if (up) broken = setTimeout(show, 1500);
});

/* The window */
const isFolded = () => ["true", "yes"].includes(localStorage.getItem("folded")); // "yes": as version 1 kept it
function layout() {
  const folded = isFolded();
  // Not matchMedia: while the window changes, WebKit still says there what was.
  document.body.classList.toggle("folded", !onPhone && (folded || innerWidth <= 640));
  $("fold").title = $("fold").ariaLabel = folded ? t("Show Names", "목록 펼치기") : t("Hide Names", "목록 접기");
  tellOnce("folded", { folded });
  tellHoles();
}
$("fold").onclick = () => {
  const folded = !isFolded();
  localStorage.setItem("folded", folded);
  resized(layout);
  setting({ folded }).catch(() => {});
};
let width = 0;
addEventListener("resize", () => {
  layout();
  if (width !== innerWidth) drawWall();
  width = innerWidth;
});
new ResizeObserver(makeRoom).observe($("dock"));
new ResizeObserver(tellHoles).observe($("tools"));

// Only the size of the text; everything else stays as it is.
const SIZES = [8.5, 9, 10, 11, 12, 13.5, 15];
const zoomed = () => SIZES.find((size) => size === +memory.getItem("zoom")) || 10;
// The owner of a phone has set there already how large the text of all its apps is.
const resize = () => {
  document.documentElement.dataset.zoom = zoomed();
  document.documentElement.style.fontSize = zoomed() * (window.agentPhone?.scale() || 1) + "px";
};
// by: so many steps larger or smaller, or as it was at first (0). Without it the owner has changed the size of all texts of the phone.
function zoom(by) {
  const next = by ? SIZES[SIZES.indexOf(zoomed()) + by] || zoomed() : by === 0 ? 10 : zoomed();
  memory.setItem("zoom", next);
  resized(resize);
  size();
  drawSheets();
  drawBar();
  drawBox();
  tellHoles();
  if (!onPhone) setting({ zoom: next }).catch(() => {});
}

/* What a click and a key do */
$("jump").onclick = onward;
$("open-find").onclick = openFind;
$("open-pictures").onclick = openPictures;
$("open-settings").onclick = openSettings;
$("help").onclick = openGuide;
// The cursor stays in the message box while the page around it is clicked.
document.addEventListener("mousedown", (e) => {
  if (document.activeElement === $("text") && e.target.closest("#app, #fold") && !e.target.closest("textarea, input") && (e.target.closest("button") || !e.target.closest("#log"))) e.preventDefault();
});
$("log").addEventListener("click", (e) => {
  // On the phone that would bring up its keyboard.
  if (!onPhone && getSelection().isCollapsed && !e.target.closest("a, button")) $("text").focus();
});

// In the app the menu of a right click has something only for a link, for marked text and where text is written. On the phone it is
// a long press, which marks a word.
document.addEventListener("contextmenu", (e) => {
  if (onPhone) return;
  const marks = getSelection().isCollapsed ? [] : [...getSelection().getRangeAt(0).getClientRects()];
  const isMarked = marks.some((box) => e.clientX >= box.left && e.clientX <= box.right && e.clientY >= box.top && e.clientY <= box.bottom);
  if (inApp && !isMarked && !e.target.closest("a, textarea, input")) e.preventDefault();
});

const views = () => [null, ...here().map((a) => a.name)];
document.addEventListener("keydown", (e) => {
  if (e.isComposing || e.keyCode === 229) return;
  // Not with Ctrl: there macOS has keys of its own for the cursor.
  const cmd = e.metaKey, act = (work) => (e.preventDefault(), work());
  // In a browser these are its own.
  if (cmd && inApp && /^[-+=0]$/.test(e.key)) return act(() => zoom({ "-": -1, 0: 0 }[e.key] ?? 1));
  if (isLarge()) {
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") act(() => step(e.key === "ArrowLeft" ? -1 : 1));
    if (e.key === "Escape" || e.key === " " && !e.target.closest("button")) act(hide);
    return;
  }
  if (document.querySelector("dialog[open]")) return;
  if (cmd && e.key === "f") act(openFind);
  else if (cmd && e.key === ",") act(openSettings);
  else if (cmd && inApp && e.key === "r" && !e.shiftKey) {
    // The question that waits, or else the last result.
    const m = chat.questions.find((q) => !chat.view || q.sender === chat.view) || chat.messages.findLast((m) => isForOwner(m) && m.sender !== HUB && (!chat.view || m.sender === chat.view));
    act(() => m && answer(m));
  } else if (cmd && inApp && /^[1-9]$/.test(e.key)) act(() => views()[e.key - 1] !== undefined && setView(views()[e.key - 1]));
  else if (e.key === "Escape") back();
});
// One step back at a time; whether there was one.
const back = () => stopVoice() || closeOver() || letGo() || Boolean(chat.view) && (setView(null), true);
addEventListener("focus", looked);
if (onPhone) document.addEventListener("visibilitychange", looked);

/* What the Mac app calls */
let wanted; // a click on a notification may start the app, long before the chat is there, or that message
let leads = false;
// On the way to it, what stands elsewhere has not been seen.
const isLeading = () => leads || Boolean(wanted) && wanted <= chat.messages.at(-1)?.id;
async function showNews(id) {
  wanted = chat.loaded && id <= chat.messages.at(-1)?.id ? null : id;
  misses(Boolean(wanted) && chat.loaded);
  if (wanted) return;
  leads = true;
  document.querySelectorAll("dialog[open]").forEach((node) => node.close());
  await hide();
  turnPage("log");
  await goTo(id);
  leads = false;
  turnTo(id);
  looked();
}
window.agentChat = {
  openSettings, setLogin, setBlocked, setUpdates, zoom,
  // Whether the app may close and open again now, for a new version, without anybody noticing.
  // An open sheet is in the way only while a key is being entered there.
  isCalm: async () => !document.querySelector("dialog[open] input:not([type=checkbox])") && !chat.agents.some((a) => a.state === "working")
    && !(Date.now() - ms(chat.messages.at(-1)?.at) < 12e4) && !(await ask("/api/phone")).reads,
  setFullScreen: (on) => document.body.classList.toggle("full", on),
  find: openFind, showNews,
  reply: (id, text) => say(id, text),
  hears, loud,
};

/* The start */
for (const [id, name, label] of [["open-find", "find", t("Search (⌘F)", "찾기 (⌘F)")], ["open-pictures", "photo", t("All Pictures", "모든 그림")], ["open-settings", "gear", t("Settings (⌘,)", "설정 (⌘,)")],
  ["find-close", "x", t("Close (Esc)", "닫기 (Esc)")], ["send", "up", t("Send (Enter)", "보내기 (Enter)")], ["let-go", "x", t("Write something else (Esc)", "답 말고 다른 글 쓰기 (Esc)")], ["jump", "down", t("To the latest", "맨 아래로")]]) {
  $(id).append(icon(name));
  $(id).title = $(id).ariaLabel = named(label);
}
$("fold").append(icon("side"));
$("help").append(icon("help"), el("span", "label", el("b", "", t("How to Use", "사용법"))));
$("help").title = t("How to Use", "사용법");
$("nobody").textContent = t("No AI is here now. “How to Use” shows how to bring one in.", "지금 AI가 없어요. 부르는 방법은 아래 사용법에 있어요.");
$("query").placeholder = t("Words, names, pictures", "글, 이름, 그림 찾기");
$("query").ariaLabel = t("Search", "찾기");
$("agents").ariaLabel = t("Who is in the chat", "채팅에 있는 AI");
$("log").ariaLabel = t("Chat", "대화");
$("text").ariaLabel = t("Message", "메시지");
resize();
chat.view = onPhone && Date.now() - memory.getItem("left") > 6e5 ? null : memory.getItem("view") || null;
// Who comes back to the phone after a while starts with the whole chat.
if (onPhone) document.addEventListener("visibilitychange", () => memory.setItem("left", Date.now()));
layout();
showDraft();
tell({ sheet: false });
if (!onPhone) $("text").focus();
start();
tell({ ready: true });
