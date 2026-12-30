// What only the phone has: the menu at the bottom, its settings, and what its app and this page tell each other. The Mac shows the
// list, the chat and the tools side by side; a phone has room for one of them at a time.
import { $, answered, calm, el, icon, keepChat, onPhone, phoneEvents, press, t, tell, words } from "../shared/base.js";
import { isAimed, letGo, takeOver, waiting } from "./box/box.js";
import { stopVoice } from "./box/voice.js";
import { chat, on, setView, toKeep, unseen } from "../shared/chat.js";
import { isStuck } from "./list.js";
import { areFound } from "./log/found.js";
import { lookAgain, onward, whenSized } from "./log/log.js";
import { hide, isLarge } from "./pictures/viewer.js";
import { backTo, closeOver, openFind, openPictures, page, turnPage } from "./search.js";
import { drawSheets, toggle } from "./sheets/settings.js";
import { sure } from "./sheets/sheet.js";

// As the app said last: notify, allowed (by Android), saves (the battery, so that notifications come late), lock, canLock, own (its
// version), newest (the one that the Mac has for it) and update: how far that is, or nothing.
let mine = {}, drawMore = null, talked;

/* The menu. Each part of it is a page of the window; the messages of one AI belong to the list of the AIs. */
const place = () => (page() === "log" && chat.view ? "names" : page());
const showNames = () => {
  if (chat.view) setView(null);
  turnPage("names");
};
const GO = { log: () => (chat.view ? setView(null) : closeOver()), names: showNames, wall: openPictures, hits: openFind, more: () => openMore() };
const NAMES = { log: ["chat", t("Chat", "대화")], names: ["bot", t("AIs", "AI")], wall: ["photo", t("Pictures", "그림")], hits: ["find", t("Search", "찾기")], more: ["gear", t("Settings", "설정")] };
const tabs = new Map(Object.entries(NAMES).map(([id, [mark, name]]) => [id, press("", "", () => {
  if (id !== place()) return GO[id]();
  // Pressed again it leads back to its beginning; in the chat that is the end.
  if (id === "log") onward();
  else if (id === "hits") openFind();
  else if (chat.view) showNames();
  else $(id).scrollTo({ top: 0, behavior: calm.matches ? "auto" : "smooth" });
}, el("span", "pill", icon(mark)), el("span", "", name))]));
export function drawTabs() {
  if (!onPhone) return;
  const at = place();
  // What waits elsewhere: messages in the chat, an AI that is stuck without the owner, and a version that does not come by itself.
  const marks = { log: unseen().length || chat.questions.length ? "you" : "", names: chat.agents.some(isStuck) ? "you stuck" : "",
    more: ["new", "failed"].includes(mine.update) ? "you" : "" };
  for (const [id, node] of tabs) {
    const mark = id === at ? "" : marks[id] || "";
    if (id === at) node.setAttribute("aria-current", "page"); else node.removeAttribute("aria-current");
    if (node.dataset.mark === mark) continue;
    node.dataset.mark = mark;
    node.querySelector(".you")?.remove();
    if (mark) node.firstChild.append(el("i", mark, id === "names" && icon("bang")));
    node.ariaLabel = NAMES[id][1] + (mark && { log: t(", new messages", ", 새 글 있음"), names: t(", an AI needs you", ", 확인할 AI 있음"), more: t(", new version", ", 새 버전 있음") }[id]);
  }
}
// One step back at a time; whether there was one. The last one leaves the app.
export function goBack() {
  if (!getSelection().isCollapsed) {
    const isOwn = !areFound();
    getSelection().removeAllRanges();
    if (isOwn) return true;
  }
  if (isLarge()) return hide(), true;
  const sheet = [...document.querySelectorAll("dialog[open]")].at(-1);
  if (sheet) return sheet.close(), true;
  if (stopVoice() || closeOver() || backTo()) return true;
  if (chat.view) return showNames(), true;
  return isAimed() && letGo();
}

/* The settings: those of this phone. What concerns the Mac is set there. */
function openMore() {
  if (!drawMore) buildMore();
  drawSheets();
  drawMore();
  turnPage("more");
}
function buildMore() {
  const row = (name, text, button) => el("li", "", el("span", "", el("b", "", name), el("small", "", ...words(text))), button);
  const notify = toggle(t("New Messages", "새 글 알림"), (on) => tell({ set: { notify: on } }));
  const lock = toggle(t("Lock", "열 때 잠금 확인"), (on) => tell({ set: { lock: on } }));
  const take = press("btn go", "", () => tell({ update: true })), update = row("", "", take), own = el("p", "version");
  const awake = row(t("Without Delay", "늦지 않게 받기"), t("While the phone is not used, Android may hold notifications back to save the battery. Allow it, and they come at once.", "핸드폰을 한동안 안 쓰면 배터리를 아끼느라 알림이 늦게 와요. 허용하면 바로 와요."),
    press("btn", "", () => tell({ allow: "battery" }), t("Allow", "허용")));
  const line = row(t("Connection to Your Mac", "Mac과의 연결"), "", press("btn bad", "", async () => {
    if (await sure(t("Disconnect this phone?", "이 핸드폰의 연결을 끊을까요?"), t("This removes the chat from this phone. To use it here again, scan the code on your Mac.", "이 핸드폰에서 채팅이 사라져요. 다시 쓰려면 Mac에 나오는 코드를 찍으세요."), t("Disconnect", "연결 끊기"))) tell({ disconnect: true });
  }, t("Disconnect", "끊기")));
  // The text is as large as everywhere on the phone, and how to use the chat stands under the AIs.
  $("more-in").replaceChildren(el("ul", "set", update, notify.li, awake, lock.li, line), own);
  drawMore = () => {
    own.textContent = `Agent Chat ${mine.own || ""}`;
    update.hidden = !mine.update;
    update.querySelector("b").textContent = t(`New Version ${mine.newest}`, `새 버전 ${mine.newest}`);
    update.querySelector("small").textContent = {
      soon: t("It comes by itself while you do not use the phone. You can also take it now.", "핸드폰을 안 쓸 때 저절로 바뀌어요. 지금 바꿔도 돼요."),
      failed: t("It did not work. Try again. If that does not help, remove the app and install it anew with the code on your Mac.", "바꾸지 못했어요. 다시 해 보고, 또 안 되면 앱을 지우고 Mac에 나오는 코드로 새로 설치하세요."),
    }[mine.update] || t("The app closes and changes. Then open it again.", "앱이 닫히고 새 버전으로 바뀌어요. 그다음 다시 여세요.");
    take.disabled = mine.update === "busy";
    take.textContent = take.disabled ? t("Getting It…", "받는 중…") : t("Update", "업데이트");
    notify.box.checked = Boolean(mine.notify && mine.allowed);
    notify.say.textContent = mine.notify && !mine.allowed ? t("Android blocks them. Press the switch and allow them.", "안드로이드가 막고 있어요. 스위치를 눌러 허용해 주세요.")
      : t("When something comes for you while you are not looking here.", "채팅을 보고 있지 않을 때 나에게 온 글을 알려 줘요.");
    awake.hidden = !(notify.box.checked && mine.saves);
    lock.box.checked = Boolean(mine.lock && mine.canLock);
    lock.box.disabled = !mine.canLock;
    lock.say.textContent = mine.canLock ? t("Your fingerprint or screen lock opens the chat. While this is on, screenshots stay black.", "지문이나 화면 잠금을 풀어야 채팅이 보여요. 켜 두면 화면 캡처도 안 돼요.")
      : t("This phone has no screen lock. Set one up in its settings first.", "이 핸드폰에는 화면 잠금이 없어요. 핸드폰 설정에서 먼저 만드세요.");
    line.querySelector("small").textContent = phoneEvents.readyState ? t("Connected.", "연결돼 있어요.") : t("Not connected right now.", "지금은 연결이 끊겨 있어요.");
  };
}

/* Why there is no line, above everything else. Most breaks are over after a moment, and nothing jumps for those. */
const reason = el("p", ""), again = press("btn", "", () => {
  trying = Date.now();
  drawWhy();
  tell({ again: true });
}), strip = el("div", "", el("div", "", el("div", "says", reason, again)));
export let isSaid = false; // whether it stands there
let why = null; // what the app said last: { what, more, again: the word on the button, now }
let soon = 0, trying = 0; // a timer, and since when the owner has wanted it to try again
function sayWhy(isUp, now) {
  // While it only tries anew, what it said before stays.
  why = isUp ? null : now || why;
  // What was pressed shows for a moment, also if it fails at once.
  if (isUp) trying = 0;
  else if (now && trying) setTimeout(() => (trying = 0, drawWhy()), trying + 1500 - Date.now());
  if (why && !why.now && !isSaid) return soon ||= setTimeout(drawWhy, 2000);
  clearTimeout(soon);
  soon = 0;
  drawWhy();
}
function drawWhy() {
  const said = Boolean(why), look = said ? JSON.stringify([why, Boolean(trying)]) : "";
  strip.inert = !said;
  strip.classList.toggle("on", said);
  // It folds up with its words. The button is always the same one: if one that was just pressed went, the chat would jump in Chrome.
  if (said && strip.dataset.look !== look) {
    reason.replaceChildren(el("b", "", trying ? t("Connecting…", "연결하고 있어요…") : why.what), " ", ...words(why.more));
    again.textContent = why.again;
    again.disabled = Boolean(trying);
  }
  strip.dataset.look = look;
  if (isSaid === said) return;
  isSaid = said;
  lookAgain();
}

/* The keyboard takes half of the screen, so the menu makes room. The window gets smaller only once the keyboard stands, and larger
   before it goes. Meanwhile the chat and the box go along with it: all of it drawn anew at each step would come too late. */
let keys = 0; // how high the keyboard is
let comes = null, goes = null, moves = [], late = 0; // what is on its way
const lastOf = () => ($("nothing").hidden ? $("flow").lastElementChild : $("nothing").firstElementChild)?.getBoundingClientRect().top || 0;
const lowOf = () => $("dock").getBoundingClientRect().bottom;
function move(node, from, to, ms) {
  // As fast as Android moves its keyboard.
  const one = node.animate([from, to].map((y) => ({ transform: `translateY(${y}px)` })), { duration: ms, easing: "cubic-bezier(.2,0,0,1)", fill: to ? "forwards" : "none" });
  node.parentNode.classList.add("moving");
  one.onfinish = () => to || node.parentNode.classList.remove("moving");
  moves.push(one);
}
// ms: how long the keyboard needs.
function keyboard(high, ms) {
  arrive();
  whenSized(follow);
  const more = high - keys, isMoved = ms && page() === "log" && !calm.matches;
  keys = high;
  comes = { isUp: high > 0, isMore: more > 0, ms: isMoved ? ms : 0, was: [lastOf(), lowOf()] };
  goes = null;
  if (!ms) return arrive();
  late = setTimeout(arrive, ms + 200); // the window keeps its size after all
  if (more <= 0) return;
  // What stands above the box gets smaller at once. The menu is covered, and nothing else moves for that.
  document.body.classList.add("typing");
  lookAgain();
  if (!isMoved) return;
  const isBelow = $("tabs").getBoundingClientRect().top >= lowOf() - 1, by = more - (isBelow ? $("tabs").offsetHeight : 0);
  // What an empty chat says stands in the middle.
  const nothing = $("nothing"), up = nothing.hidden ? by : Math.min(by / 2, nothing.firstElementChild.offsetTop - nothing.offsetTop);
  move($("log"), comes.was[0] - lastOf(), -up, ms);
  move($("dock"), 0, -by, ms);
}
// The window has its new size, or needs none.
function arrive() {
  if (!comes) return;
  const { isUp, isMore, ms, was } = comes;
  comes = null;
  clearTimeout(late);
  for (const one of moves.splice(0)) one.cancel();
  $("log").parentNode.classList.remove("moving");
  for (const mark of ["typing", "keyed"]) document.body.classList.toggle(mark, isUp);
  // Put away, it does not come back by itself.
  if (!isUp) document.activeElement?.blur();
  goes = !isMore && ms ? { ms, was } : null;
  lookAgain();
}
// All of it stands where it will be, and comes there from where it was.
function follow() {
  if (!goes) return;
  const { ms, was: [last, low] } = goes;
  goes = null;
  move($("log"), last - lastOf(), 0, ms);
  move($("dock"), low - lowOf(), 0, ms);
}

/* A finger on what stands above the box moves the chat as well, if there is nothing to scroll there. */
function followFinger({ target, touches: [{ clientY }] }) {
  const log = $("log");
  let y = clientY, at = Date.now(), speed = 0;
  for (let node = target; node !== $("dock"); node = node.parentElement) if (node.scrollHeight > node.clientHeight + 1 && getComputedStyle(node).overflowY === "auto") return;
  const move = ({ touches: [one] }) => {
    const by = y - one.clientY, now = Date.now();
    speed = by / Math.max(1, now - at);
    [y, at] = [one.clientY, now];
    log.scrollTop += by;
  };
  // The card may be drawn anew meanwhile, and only what was touched hears on.
  target.addEventListener("touchmove", move, { passive: true });
  for (const what of ["touchend", "touchcancel"]) target.addEventListener(what, () => {
    target.removeEventListener("touchmove", move);
    if (Date.now() - at < 60 && Math.abs(speed) > 0.2) log.scrollBy({ top: speed * 250, behavior: calm.matches ? "auto" : "smooth" });
  }, { once: true });
}

/* What the app calls: with what the hub answered or said, how it stands, and for its Back button */
export let isLeft = false; // the owner looks at something else; Android says so up to a second before the page is hidden
if (onPhone) {
  on("line", () => drawMore?.());
  addEventListener("resize", arrive);
  window.agentPhonePage = {
    answered,
    takeOver,
    says: (data) => phoneEvents.onmessage?.({ data }),
    // talk: which conversation with the Mac this is. In a new one the hub begins anew to say what happens.
    line(isUp, now, talk) {
      sayWhy(isUp, now);
      if (isUp && phoneEvents.readyState && talk === talked) return;
      if (isUp) talked = talk;
      phoneEvents.readyState = Number(isUp);
      if (isUp) phoneEvents.onopen?.(); else phoneEvents.onerror?.();
    },
    // The app was closed, and nothing comes here until it is opened again. This is what it shows then at once.
    rest() {
      phoneEvents.readyState = 0;
      chat.current = false;
      keepChat(toKeep());
      tell({ waits: waiting() });
    },
    left(is) {
      isLeft = is;
      lookAgain();
    },
    phone(how) {
      mine = how;
      drawMore?.();
      drawTabs();
    },
    keyboard,
    back: goBack,
  };
  document.documentElement.classList.add("phone");
  // "Select all" means the message in which something is marked, and not the whole chat.
  let marked = null;
  document.addEventListener("selectionchange", () => {
    const at = getSelection(), node = !at.isCollapsed && !areFound() && at.anchorNode?.parentElement?.closest(".script > li, #flow .item") || null;
    if (node === marked) return;
    marked?.classList.remove("marked");
    node?.classList.add("marked");
    document.body.classList.toggle("marking", Boolean(node));
    marked = node;
  });
  // For something that turns all the time a phone draws sixty pictures a second. There the rings turn once now and then.
  const beat = () => setTimeout(beat, document.documentElement.classList.toggle("beat") ? 1300 : 2300);
  beat();
  $("asks").addEventListener("touchstart", followFinger, { passive: true });
  strip.id = "strip";
  strip.role = "status";
  $("bar").before(strip);
  // The list of the AIs is a page like the others there.
  $("names").className = "scroll over";
  $("names").tabIndex = -1;
  $("names").hidden = true;
  $("log").after($("names"));
  $("tabs").append(...tabs.values());
  $("tabs").ariaLabel = t("Menu", "메뉴");
  $("tabs").hidden = false;
}
