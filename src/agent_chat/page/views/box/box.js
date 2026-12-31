// The message box: what is half written, the question it answers, and sending.
import { $, ago, calm, el, icon, memory, noteText, onPhone, press, t, tell } from "../../shared/base.js";
import { agent, chat, isOpen, on, post, putAway } from "../../shared/chat.js";
import { about, lineTo } from "./asking.js";
import { closeList, keyInNames, typed } from "./names.js";
import { check, hush, isListening } from "./voice.js";
import { warning } from "./warning.js";
import { answered, namesIn, whom } from "./whom.js";
import { isShut } from "../list.js";
import { toWhom } from "../log/items.js";
import { aimAt } from "../log/log.js";
import { isInSight, toTheEnd } from "../log/sight.js";
import { isSaid } from "../phone.js";
import { closeOver } from "../search.js";

const box = $("text"), form = $("form");
// What is half written, for each view: its text; re: the message it answers; auto: only until its question is closed; left: the
// questions that the owner does not want to answer now; waits: what was sent of it and is not known to have arrived.
const drafts = JSON.parse(memory.getItem("drafts")) || { [memory.getItem("view") || ""]: { text: memory.getItem("draft") || "" } }; // as version 1 kept it
// An older version aimed the box of the whole chat at a question by itself.
if (drafts[""]?.auto && !drafts[""].text.trim()) drafts[""].re = null;
export const now = () => (drafts[chat.view || ""] ||= { text: "" });
let beside = JSON.parse(memory.getItem("beside")) || []; // answers that wait while something else stands in the box: { text, id, once }
export const keep = () => {
  memory.setItem("drafts", JSON.stringify(drafts));
  memory.setItem("beside", JSON.stringify(beside));
};
let info = null; // why something was not sent: { text, again, word: for the button, stays: also while the owner types, view: where it happened }
let isMissing = false; // the owner wants to see a message that the phone does not have yet
export function misses(is) {
  if (is === isMissing) return;
  isMissing = is;
  drawBox();
}

/* The question that waits */
export const openHere = () => chat.questions.filter((q) => !chat.view || q.sender === chat.view);
export function answer(m) {
  closeOver();
  Object.assign(now(), { re: m.id, auto: false, waits: null });
  keep();
  drawBox();
  box.focus();
}
// The app has led to a message: an empty box answers it. On a phone the owner reads it first, so neither the keyboard nor another
// question comes over it.
export function turnTo(id) {
  const m = chat.byId.get(id);
  if (!m || !agent(m.sender) || now().text.trim()) return;
  if (!onPhone) return answer(m);
  Object.assign(now(), { re: id, auto: isOpen(id), waits: null });
  keep();
  drawBox();
}
// Whether the owner has chosen what the box answers.
export const isAimed = () => Boolean(now().re) && !now().auto;
// Something else than the answer comes first. An open question stays above the box.
export function letGo() {
  const d = now();
  if (!d.re) return false;
  d.left = [...(d.left || []).filter(isOpen), d.re];
  d.re = d.waits = null;
  keep();
  drawBox();
  return true;
}
function aim() {
  const d = now(), isEmpty = !d.text.trim();
  if (!chat.loaded) return;
  // What is begun keeps its aim, whatever becomes of the question.
  if (d.re && (!answered() || d.auto && isEmpty && !isOpen(d.re))) d.re = null;
  // What is written in the whole chat goes to everyone until the owner says otherwise. Among the messages of one AI all goes to that
  // one, so there an empty box answers the question that has waited longest. On a phone not while the owner writes there.
  const next = chat.view && !d.re && isEmpty && !(onPhone && document.activeElement === box) && openHere().find((q) => !d.left?.includes(q.id));
  if (next) Object.assign(d, { re: next.id, auto: true });
}

let drawn = "", isLow = true; // whether the chat is at its end, or close to it
export function drawBox() {
  aim();
  const to = whom(), names = unknownAim() ? t("to the AI in the notification", "알림 보낸 AI에게") : toWhom(to), re = to.includes(answered()?.sender) ? answered() : null, asked = re && isOpen(re.id), open = openHere();
  // The question stands above the box only if it is out of sight. In sight it has its mark, and nothing is said twice.
  const isOnItsWay = Boolean(flying) && now().waits?.once === flying;
  // Above the page of a phone may stand already that there is no line. Then it shows at once that this waits as well.
  const waits = isWaiting(now()) && (!isOnItsWay || isSaid) || beside.length > 0;
  const bad = info?.view === chat.view ? info : waits ? { text: later(...beside.map((it) => it.text)), again: () => sendWaiting(), waits } : isMissing && isSaid ? { text: t("This message shows here once you are connected.", "이 글은 다시 이어지면 보여요.") } : null;
  let card = bad ? null : re ? !isInSight(re.id) && re : open[0] && !isInSight(open[0].id) && open[0];
  // All of it shows only at the end of the chat: whoever reads further up gets a line that leads to it, unless they have chosen to
  // answer it. On a phone whoever writes the answer needs the question alone, and whoever writes something else no more than the line.
  const isTyping = onPhone && document.body.classList.contains("typing"), isBegun = onPhone && Boolean(now().text.trim());
  isLow = toTheEnd() < (isLow ? 90 : 40);
  if (isTyping && card !== re) card = null;
  const how = !isTyping && (isLow ? isBegun && card !== re : onPhone || !isAimed() || card !== re) ? "line" : isTyping || isBegun ? "short" : "";
  const line = bad || gone;
  const key = JSON.stringify([line?.text, line?.id, isSaid, card?.id, card && isOpen(card.id), re?.id, open.length, card?.pictures?.map((p) => p.copy),
    innerWidth, document.documentElement.style.fontSize, how, onPhone && [innerHeight, $("dock").hidden]]);
  // Drawn anew only if it changed, so that VoiceOver says a question once and a pressed button stays.
  if (key !== drawn) {
    drawn = key;
    const had = [...$("asks").children].map((node) => node.dataset.of);
    const put = (of, node) => {
      node.dataset.of = of;
      // Only what was not there before comes in with a movement.
      node.classList.toggle("same", had.includes(String(of)));
      return node;
    };
    $("asks").replaceChildren(...(line ? [put(line.text, notice(line))] : []), ...(card ? [put(card.id, how === "line" ? lineTo(card) : about(card, card === re, open.length - 1))] : []));
    const last = $("asks").lastChild, before = last?.querySelector(".words > p");
    if (how === "short") last?.classList.add("short");
    // Whoever says yes has to see all that they say yes to.
    else if (card && isOpen(card.id) && before?.scrollHeight > before?.clientHeight + 1) before.after(press("more", "", null, t("Show All", "전체 보기")));
    // Nor does all of it show where it would leave nothing of the chat: with very large text, or on a phone that lies on its side.
    if (onPhone && card && !how && $("log").clientHeight - $("dock").offsetHeight < 100) last.replaceWith(put(card.id, lineTo(card)));
  }
  const time = $("asks").querySelector(".when");
  if (time && time.textContent !== ago(card.at)) time.textContent = ago(card.at);
  aimAt(re?.id);
  form.classList.toggle("asked", Boolean(asked));
  form.classList.toggle("sending", isOnItsWay);
  $("let-go").hidden = !re;
  const goes = $("aim"), room = names + form.clientWidth;
  if (goes.dataset.room !== room) {
    goes.dataset.room = room;
    goes.textContent = names;
    // Of several, as many as there is room for, and how many more.
    const short = [...to].sort((a, b) => a.length - b.length);
    for (let n = to.length - 1; n > 0 && goes.scrollWidth > goes.clientWidth; n--) {
      const some = short.slice(0, n).join(", "), more = to.length - n;
      goes.textContent = t(`to ${some} and ${more} more`, `${some} 외 ${more}명에게`);
    }
  }
  goes.title = to.length > 1 ? names : to.length ? t("Choose whom it goes to", "받을 상대 고르기") : t("Everyone gets it. All may answer, and one does the work. Press to choose just one", "모두가 받아요. 다 같이 답하고, 일은 한\u00a0명이 맡아요. 누르면 한\u00a0명만 고를 수 있어요");
  const one = to.length === 1 && agent(to[0]), isAway = one ? one.state === "away" && !one.opens : !to.length && chat.loaded && chat.agents.every((a) => a.state === "away");
  const hint = isListening() ? t("Listening. Say what you want to write", "듣고 있어요. 말하면 여기에 적어요")
    : re ? t("Write your answer", "답을 쓰세요")
    : isAway ? one ? one.out ? t("It gets this once you bring it back", "글을 남기면 다시 부를 때 받아요") : isShut(one) ? t("It gets this once you open it again", "글을 남기면 다시 열 때 받아요") : t("It gets this when it is back", "글을 남기면 돌아와서 받아요")
      : chat.agents.some((a) => a.opens) ? t("Their windows are closed. Call one with @name", "창이 닫혀 있어요. @이름으로 부르면 와요")
      : t("No AI is here now. The next one that joins gets this", "지금 AI가 없어요. 글을 남기면 다음에 들어온 AI가 받아요")
    : !to.length && innerWidth > 760 ? t("Write a message. Use @ to call just one", "할 말을 쓰세요. 한\u00a0명만 부를 땐 @이름") : t("Write a message", "할 말을 쓰세요");
  if (box.placeholder === hint) return;
  box.placeholder = hint;
  requestAnimationFrame(size); // a long one takes two lines
}
function notice({ text, again, word, undo, waits }) {
  // Closed, nothing waits any more: what is in the box is only written there.
  const close = () => {
    gone = null;
    isMissing &&= Boolean(waits);
    now().waits = null;
    beside = [];
    keep();
    tellOwner(null);
  };
  // What can be taken back goes by itself, and an × beside that would take it away for good. On the phone the button to try again
  // stands above the page, and whoever closes this has to know that it stops what waits.
  return el("div", "ask " + (undo ? "done" : "bad"), icon(undo ? "check" : "alert"), el("p", "", text), el("div", "side",
    ...(undo ? [press("btn", "", undo, t("Undo", "되돌리기"))] : waits && onPhone ? [!isSaid && press("btn", "", again, t("Try Again", "다시 시도")), press("btn", "", close, t("Cancel", "취소"))]
      : [again && press("btn", "", again, word || t("Try Again", "다시 시도")), press("round small", t("Close", "닫기"), close, icon("x"))])));
}
export function tellOwner(text, again, stays, word) {
  info = text && { text, again, word, stays, view: chat.view };
  drawBox();
}
// A press beside something else on a phone is quickly done, so for a while it can be taken back.
let gone = null; // what stands above the box then
export function drop(m) {
  const wasAimed = now().re === m.id, { auto } = now();
  if (wasAimed) now().re = now().waits = null;
  const mine = gone = { id: m.id, text: t(`${m.sender}'s question is put away.`, `${m.sender}의 질문을 치웠어요.`), undo() {
    gone = null;
    // It stands there again, as before.
    if (wasAimed && !now().text.trim()) Object.assign(now(), { re: m.id, auto });
    putAway(m, true);
    if (!onPhone) box.focus();
  } };
  putAway(m);
  setTimeout(() => gone === mine && (gone = null, drawBox()), 8000);
  if (!onPhone) box.focus();
}

/* Writing */
export function size() {
  // As high as its text, up to what the style allows.
  box.style.height = "0";
  box.style.height = box.scrollHeight + "px";
  // A name alone says nothing yet.
  $("send").disabled = !box.value.replace(/@[\p{L}\p{N}_-]*/gu, "").trim();
}
box.oninput = () => {
  hush(); // from here on the owner writes by hand
  changed();
  typed();
};
// Puts there what was heard. at: where the cursor stands then.
export function write(text, at) {
  box.value = text;
  box.setSelectionRange(at, at);
  changed();
  if (at === text.length) box.scrollTop = box.scrollHeight;
}
function changed() {
  now().text = box.value;
  if (info?.view === chat.view && !info.stays) info = null;
  gone = null;
  keep();
  size();
  drawBox();
}
// Its lines break elsewhere when it gets wider or narrower: in another window, or beside a long name.
let across = 0;
new ResizeObserver(() => {
  if (!box.clientWidth || box.clientWidth === across) return;
  across = box.clientWidth;
  requestAnimationFrame(size);
}).observe(box);
// Puts text at the cursor as if it were typed, so Undo takes it back.
export function type(text) {
  box.focus();
  if (document.execCommand("insertText", false, text)) return;
  box.setRangeText(text, box.selectionStart, box.selectionEnd, "end");
  box.oninput();
}
// Another view has its own draft and its own aim.
export function showDraft() {
  check();
  box.value = now().text;
  size();
  drawBox();
}

/* Sending. What does not arrive waits where it was written and goes out by itself as soon as there is a line again. It keeps its
   number (once), so that it is never posted twice. */
let flying = null; // the number of what is on its way from the box
// Also if the owner has written on after it.
const isWaiting = (d) => Boolean(d.waits) && d.text.trim().startsWith(d.waits.typed);
// The question that a waiting text answers if this page has never got it: the answer was given in its notification.
const unknownAim = () => (isWaiting(now()) && now().waits.id && !chat.byId.has(now().waits.id) ? now().waits.id : 0);
const ANYWAY = t("Send It Anyway", "그래도 보내기");
const cited = (texts) => (texts.length ? ": " + texts.map((text) => `“${text.length > 60 ? text.slice(0, 60) + "…" : text}”`).join(", ") : "") + ". ";
const later = (...texts) => t("Not sent yet", "아직 못 보냈어요") + cited(texts) + (onPhone ? t("It goes out by itself once you are connected.", "다시 이어지면 저절로 보내요.")
  : t("It goes out by itself once the app answers.", "앱이 다시 응답하면 저절로 보내요."));
const refused = (why, ...texts) => t("Not sent", "보내지 못했어요") + cited(texts) + why;
function send() {
  const text = box.value.trim(), d = now();
  if (!text || $("send").disabled || flying) return;
  hush();
  const problem = warning(text);
  if (problem) return tellOwner(problem);
  const asker = unknownAim();
  if (asker) {
    if (text !== d.waits.typed) d.waits = { text, id: asker, typed: text, once: crypto.randomUUID(), open: true };
    return deliver(chat.view || "");
  }
  const to = whom(), named = namesIn(text), called = namesIn(text, false), re = answered(), answers = re && to.includes(re.sender);
  // Whom the text itself does not call, that name goes in front. After it a nickname calls nobody without its @ any more.
  const missing = answers || to.every((name) => named.includes(name)) ? [] : to.filter((name) => !called.includes(name));
  // A quote or code must start its own line.
  const full = missing.length ? missing.map((name) => "@" + name).join(" ") + (/^\s*(>|```|~~~)/.test(text) ? "\n" : " ") + text : text;
  const id = answers ? re.id : 0;
  // Whoever writes something else has passed over what is open: what they write next is no answer to it either.
  if (!answers) d.left = openHere().map((q) => q.id);
  if (d.waits?.text !== full || d.waits.id !== id) d.waits = { text: full, id, typed: text, once: crypto.randomUUID(), open: !id || isOpen(id) };
  deliver(chat.view || "");
}
// Sends what waits in the box of a view. isLate: by itself.
async function deliver(view, isLate) {
  if (flying) return;
  if (isSaid) {
    // Known to have no line, it is not even tried: what is on its way can no longer be cancelled.
    info = null;
    keep();
    closeList();
    tell({ again: true });
    return drawBox();
  }
  const d = drafts[view], { text, id, typed, once, open } = d.waits;
  let isPosted = false;
  flying = once;
  info = null;
  keep();
  drawBox();
  try {
    await post(text, id, once, isLate, open);
    isPosted = true;
    // What was typed on meanwhile stays, and so does another answer that has taken its place.
    if (!d.waits || d.waits.once === once) Object.assign(d, { text: d.text.trim() === typed ? "" : d.text.replace(typed, "").trim(), re: null, waits: null });
    if ((chat.view || "") === view) {
      box.value = d.text;
      size();
    }
  } catch (e) {
    if (!e.silent) {
      d.waits = null;
      info = { text: refused(e.message), again: send, word: e.status === 409 && ANYWAY, view: view || null };
    }
  }
  flying = null;
  keep();
  closeList();
  drawBox();
  // Another answer came in its place too late. The hub asks before it takes that one as well.
  if (isPosted && isWaiting(d)) deliver(view, true);
}
// An answer that was not typed in the box, but in the notification. Returns whether it was posted.
export async function say(id, text, isLate) {
  const d = now(), had = [d.waits, ...beside].find((it) => it?.id === id && it.text === text), once = had?.once || crypto.randomUUID(), open = had?.open ?? isOpen(id);
  // That there is no line stands above the page already, so it waits from the start.
  if (isSaid && notSent(id, text, once, "", open)) return deliver(chat.view || ""), false;
  try {
    await post(text, id, once, isLate, open);
    arrived([once]);
    if (d.re === id) d.re = d.waits = null;
    info = null;
    keep();
    showDraft();
    return true;
  } catch (e) {
    notSent(id, text, once, e.silent ? "" : e.message, open, e.status === 409);
    return false;
  }
}
// These wait no more, wherever they stand.
function arrived(numbers) {
  for (const d of Object.values(drafts)) {
    if (!numbers.includes(d.waits?.once)) continue;
    if (isWaiting(d)) Object.assign(d, { text: d.text.trim().slice(d.waits.typed.length).trim(), re: null });
    d.waits = null;
  }
  beside = beside.filter((it) => !numbers.includes(it.once));
}
// It waits in the box, or beside it if something else is begun there. why: it was refused. open: whether its question was open when
// it was written. isLate: refused because it is not any more. Returns whether it stands in the box.
function notSent(id, text, once, why, open = true, isLate = false) {
  // Of two answers to one question the last one counts.
  const d = now(), isFree = !d.text.trim() || d.text === text || Boolean(id) && isWaiting(d) && d.waits.id === id;
  beside = beside.filter((it) => it.once !== once && (!id || it.id !== id));
  if (isFree) {
    Object.assign(d, { text, re: id, auto: false, waits: why ? null : { text, id, typed: text, once, open } });
    keep();
    showDraft();
  } else if (!why) beside.push({ text, id, once, open });
  if (why) tellOwner(refused(why, ...(isFree ? [] : [text])), isFree ? send : () => say(id, text), !isFree, isLate && ANYWAY); else drawBox();
  return isFree;
}
// All that waits goes out: by itself, or because the owner says so.
async function sendWaiting(isLate) {
  for (const view in drafts) if (isWaiting(drafts[view])) await deliver(view, isLate);
  for (const { id, text } of beside) await say(id, text, isLate);
}
on("current", () => sendWaiting(true));
// While this page is closed the app of the phone sees to all of that: it gets what waits, but not what is on its way, which it
// carries anyway. Open again, the page hears what is still to be sent (refused: why the hub did not want it), and what went out.
export const waiting = () => [...Object.values(drafts).filter(isWaiting).map((d) => d.waits), ...beside]
  .filter((it) => it.once !== flying).map(({ text, id, once, open }) => ({ text, reply_to: id, once, open }));
export function takeOver(left, sent) {
  arrived([...sent, ...left.filter((it) => it.refused).map((it) => it.once)]);
  const had = waiting().map((it) => it.once);
  for (const { text, reply_to, once, open, refused } of left) if (!had.includes(once) && once !== flying) notSent(reply_to, text, once, refused && noteText(refused), open, Boolean(refused));
  keep();
  showDraft();
}
form.onsubmit = (e) => {
  e.preventDefault();
  send();
};

box.onkeydown = (e) => {
  // 229: the Enter that ends a Hangul syllable, which must not send.
  if (e.isComposing || e.keyCode === 229) return;
  if (keyInNames(e)) return;
  // On the phone Enter begins a new line, as in its other chats; the button sends.
  if (e.key === "Enter" && !e.shiftKey && !onPhone) {
    e.preventDefault();
    send();
  }
  if (e.key === "PageUp" || e.key === "PageDown") {
    e.preventDefault();
    $("log").scrollBy({ top: (e.key === "PageUp" ? -0.85 : 0.85) * $("log").clientHeight, behavior: calm.matches ? "auto" : "smooth" });
  }
};
$("let-go").onmousedown = (e) => e.preventDefault();
$("let-go").onclick = letGo;
