// The message box: whom it goes to, the question it answers, the names that @ offers, and sending.
import { $, ago, calm, el, icon, memory, noteText, onPhone, press, t, tell, words } from "../shared/base.js";
import { agent, chat, here, isGuest, isOpen, KINDS, kindOf, on, post, PROGRAMS, putAway } from "../shared/chat.js";
import { face, faceState, stateOf } from "./list.js";
import { aimAt, goAside, isInSight, toTheEnd, toWhom } from "./log.js";
import { isSaid } from "./phone.js";
import { itemsOf, strip } from "./pictures.js";
import { closeOver } from "./search.js";
import { isYesNo, known, MENTION, picks, plain, plainLines, question, QUOTED, shown } from "../shared/text.js";

const box = $("text"), form = $("form");
// What is half written, for each view: its text; re: the message it answers; auto: only because a question is open; left: the
// questions that the owner does not want to answer now; waits: what was sent of it and is not known to have arrived.
const drafts = JSON.parse(memory.getItem("drafts")) || { [memory.getItem("view") || ""]: { text: memory.getItem("draft") || "" } }; // as version 1 kept it
const now = () => (drafts[chat.view || ""] ||= { text: "" });
let beside = JSON.parse(memory.getItem("beside")) || []; // answers that wait while something else stands in the box: { text, id, once }
const keep = () => {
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

/* Whom it goes to */
const safe = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
// The names in a text, read as the hub reads them. A nickname may mean several, and some call somebody without @ too if they
// open the text.
function namesIn(text, mayOpen = true) {
  const said = text.replace(QUOTED, " "), out = new Set([...said.matchAll(MENTION)].map((m) => m[1].toLowerCase()).filter((name) => known.has(name)));
  mayOpen &&= !out.size;
  for (const [nick, { who, opens }] of Object.entries(chat.nicknames)) {
    const end = /[\x00-\x7f]$/.test(nick) ? "(?![a-z0-9_-])" : "";
    if (new RegExp(`(?<![\\p{L}\\p{N}_@])@${safe(nick)}${end}`, "iu").test(said)
      || mayOpen && opens && new RegExp(`^\\s*${safe(nick)}[야아님]?(?![\\p{L}\\p{N}_'’-]|\\.[\\p{L}\\p{N}_])`, "iu").test(said)) who.forEach((name) => out.add(name));
  }
  return [...out];
}
// The message that is answered, if it is one.
const answered = () => chat.byId.get(now().re);
// Whom the text goes to; empty: everyone, and one answer is enough.
function whom() {
  const named = namesIn(box.value), re = answered();
  if (named.includes("all")) return ["all"];
  // Aimed at a question only by itself, it goes to another as soon as the owner names one.
  if (re && !(now().auto && named.length && !named.includes(re.sender))) return [...new Set([re.sender, ...named])];
  return chat.view ? [...new Set([chat.view, ...named])] : named;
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
  // An empty box turns by itself to the question that has waited longest. On a phone not while the owner writes there: the second of
  // two short messages would go to somebody else than the first.
  const next = !d.re && isEmpty && !(onPhone && document.activeElement === box) && openHere().find((q) => !d.left?.includes(q.id));
  if (next) Object.assign(d, { re: next.id, auto: true });
}

let drawn = "", isLow = true; // whether the chat is at its end, or close to it
export function drawBox() {
  aim();
  const to = whom(), names = unknownAim() ? t("to the AI in the notification", "알림 보낸 AI에게") : toWhom(to), re = to.includes(answered()?.sender) ? answered() : null, asked = re && isOpen(re.id), open = openHere();
  // The question stands above the box if it is out of sight, or if there are several and it has to be clear which one is meant. A
  // phone has no room to say it twice.
  const isOnItsWay = Boolean(flying) && now().waits?.once === flying;
  // Above the page of a phone may stand already that there is no line. Then it shows at once that this waits as well.
  const waits = isWaiting(now()) && (!isOnItsWay || isSaid) || beside.length > 0;
  const bad = info?.view === chat.view ? info : waits ? { text: later(...beside.map((it) => it.text)), again: () => sendWaiting(), waits } : isMissing && isSaid ? { text: t("This message shows here once you are connected.", "이 글은 다시 이어지면 보여요.") } : null;
  let card = bad ? null : re ? (asked && open.length > 1 && !onPhone || !isInSight(re.id)) && re : open[0] && !isInSight(open[0].id) && open[0];
  // There all of it shows only at the end of the chat. Whoever writes the answer needs the question alone, and whoever reads further
  // up or has put it aside no more than a line that leads to it.
  let how = "";
  if (onPhone) {
    const isTyping = document.body.classList.contains("typing");
    isLow = toTheEnd() < (isLow ? 90 : 40);
    if (isTyping && card !== re) card = null;
    how = !isTyping && (card !== re || !isLow) ? "line" : isTyping || now().text.trim() ? "short" : "";
  }
  const line = bad || gone;
  const key = JSON.stringify([line?.text, line?.id, isSaid, card?.id, card && isOpen(card.id), re?.id, open.length, card?.pictures?.map((p) => p.copy),
    innerWidth, document.documentElement.style.fontSize, onPhone && [how, innerHeight, $("dock").hidden]]);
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
  goes.title = to.length > 1 ? names : to.length ? t("Choose whom it goes to", "받을 상대 고르기") : t("Everyone gets it, and one answer is enough. Press to choose just one", "모두가 받고, 한\u00a0명이 답하면 돼요. 누르면 한\u00a0명만 고를 수 있어요");
  const isAway = to.length === 1 ? agent(to[0])?.state === "away" && !agent(to[0]).opens : !to.length && chat.loaded && chat.agents.every((a) => a.state === "away");
  const hint = re ? t("Write your answer", "답을 쓰세요")
    : isAway ? to.length ? t("It gets this when it is back", "글을 남기면 돌아와서 받아요")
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
function tellOwner(text, again, stays, word) {
  info = text && { text, again, word, stays, view: chat.view };
  drawBox();
}
const titleOf = (m) => (isOpen(m.id) ? t(`${m.sender} asks`, `${m.sender}의 질문`) : t(`Answering ${m.sender}`, `${m.sender}의 글에 답하기`));
function lineTo(m) {
  const asked = isOpen(m.id) && question(shown(m))[1];
  return press("ask line-to", "", () => goAside(m.id), face(m.sender, isOpen(m.id) ? "asks" : "", kindOf(m.sender, m)),
    el("span", "", el("b", "", chat.view === m.sender && isOpen(m.id) ? t("Question", "질문") : titleOf(m)), " ", plain(asked ? { ...m, text: asked, to: ["-"] } : m)), icon("right"));
}
function about(m, isAim, others) {
  const asks = isOpen(m.id), [before, asked, after] = asks ? question(shown(m)) : ["", "", ""], part = (text) => ({ ...m, text, to: ["-"] });
  // The time changes by itself, which VoiceOver need not say.
  const time = el("span", "when", ago(m.at));
  time.ariaHidden = "true";
  const title = el("div", "title", el("b", "", titleOf(m)), time,
    others > 0 && asks && el("span", "", onPhone ? t(`${others} more`, `${others}개 더`) : t(`${others} more after this`, `질문이 ${others}개 더 있어요`)));
  // What there is to choose from stands on the buttons.
  const offered = picks(shown(m)), first = asked && plain(part([before, after].join("\n").split("\n").filter((line) => !offered.some((pick) => plain(part(line)) === pick)).join("\n"))), lines = plainLines(asked ? part(asked) : m);
  const say = el("div", "words", title, ...(asks ? [first && el("p", "", ...words(first)), el("div", "q", ...(lines.length ? lines : [plain(m)]).map((line) => el("p", "", ...words(line))))]
    : [el("p", "", ...words(plain(m)))]));
  say.title = t("Show in Chat", "대화에서 보기");
  say.onclick = () => getSelection().isCollapsed && goAside(m.id);
  return el("div", "ask" + (asks ? "" : " quote"), face(m.sender, asks ? "asks" : "", kindOf(m.sender, m)),
    el("div", "", say, asks && strip(itemsOf([m]), { high: 72, most: 7 }), asks && choices(m, isAim)));
}
const YES = t("Yes, do that", "그렇게 해 줘");
// What can be done with an open question: the same in the chat and above the box. isAim: the box answers it already.
export function choices(m, isAim) {
  const [, asked] = question(shown(m)), offered = picks(shown(m)), quick = asked && isYesNo(asked) ? [YES] : offered;
  const once = (act) => (e) => e.detail < 2 && act(e.currentTarget); // the second click of two would meet the next question
  const choose = async (button, pick) => {
    const row = button.parentNode;
    button.classList.add("chosen");
    row.inert = true;
    await say(m.id, pick);
    row.inert = false;
    button.classList.remove("chosen");
  };
  // The Mac has its cursor in the box already. On a phone this brings up the keyboard, and is there if nothing else is.
  return el("div", "quick", ...quick.map((pick) => press("btn", "", once((button) => choose(button, pick)), pick)),
    (!isAim || onPhone && !quick.length) && press("btn to-answer", "", () => answer(m), offered.length ? t("Something Else", "직접 쓰기") : t("Answer", "답하기")),
    press("btn quiet", t("Takes the question away without an answer", "답하지 않고 질문을 치워요"), once(() => drop(m)), t("No Answer", "답 안 하기")));
}
// A press beside something else on a phone is quickly done, so for a while it can be taken back.
let gone = null; // what stands above the box then
function drop(m) {
  if (now().re === m.id) now().re = now().waits = null;
  const mine = gone = { id: m.id, text: t(`${m.sender}'s question is put away.`, `${m.sender}의 질문을 치웠어요.`), undo() {
    gone = null;
    // It stands there again, as before.
    if (!now().text.trim()) Object.assign(now(), { re: m.id, auto: true });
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
  now().text = box.value;
  if (info?.view === chat.view && !info.stays) info = null;
  gone = null;
  isChoosing = false;
  keep();
  size();
  drawBox();
  suggest();
};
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
let warned = "";
// How many letters lie between two words.
function apart(a, b) {
  let row = [...Array(b.length + 1).keys()];
  for (let i = 1; i <= a.length; i++) row = row.reduce((next, up, j) => [...next, j ? Math.min(next[j - 1] + 1, up + 1, row[j - 1] + (a[i - 1] !== b[j - 1])) : i], []);
  return row.at(-1);
}
const CALLED = { pickle: /^(pickle|피클)/, muse: /^(muse|뮤즈)/, claude: /^(claude|클로드)/, codex: /^(codex|코덱스)/ };
function warning(text) {
  const most = 20000;
  if (text.length > most) return t(`Too long: ${text.length.toLocaleString()} characters. One message takes ${most.toLocaleString()}, so split it.`,
    `너무 길어요. 지금 ${text.length.toLocaleString()}자인데, 한 번에 ${most.toLocaleString()}자까지 돼요. 나눠서 보내세요.`);
  // Before the chat is there, no name is known.
  if (warned === text || !chat.loaded) return "";
  const said = text.replace(QUOTED, " "), nicks = Object.keys(chat.nicknames).map((nick) => nick.toLowerCase()), to = whom();
  const names = [...said.matchAll(MENTION)].map((m) => m[1].toLowerCase()).filter((name) => !known.has(name) && !nicks.includes(name) && name !== "owner");
  const korean = [...said.matchAll(/(?<![\p{L}\p{N}_./])@(?=[가-힣])([\p{L}\p{N}_-]+)/gu)].map((m) => m[1]).filter((name) => !nicks.some((nick) => name.startsWith(nick)));
  const unknown = [...new Set([...names, ...korean])];
  if (!unknown.length) return "";
  const kind = KINDS.find((kind) => CALLED[kind].test(unknown[0])), program = PROGRAMS[kind];
  // What names only a Muse or a Pickle that is not connected would reach nobody.
  const isLost = isGuest(kind) && !to.length;
  if (!isLost) warned = text;
  const again = isLost ? "" : t(` If you send it again as it is, it goes ${toWhom(to)}.`, ` 그대로 한 번 더 보내면 ${toWhom(to)} 가요.`);
  if (isGuest(kind)) return t(`${program} is not connected. Connect it ${onPhone ? "on your Mac" : "in Settings"}, or take its name out.`, `${program}: 연결돼 있지 않아요. ${onPhone ? "Mac" : "설정"}에서 연결하거나, 이름을 빼고 보내세요.`) + again;
  if (kind) return t(`No ${program} is in the chat. Say “join the chat” there${onPhone ? " on your Mac" : ""}, or take the name out.`, `${program}: 채팅에 없어요. ${onPhone ? "Mac의 " : ""}거기서 “채팅 들어가”라고 하거나, 이름을 빼고 보내세요.`) + again;
  const [meant] = [...chat.agents.map((a) => a.name), ...nicks].filter((name) => apart(unknown[0], name) <= (name.length > 4 ? 2 : 1)).sort((a, b) => apart(unknown[0], a) - apart(unknown[0], b));
  return t(`Nobody here is named ${unknown.map((name) => "@" + name).join(", ")}.${meant ? ` Did you mean @${meant}?` : ""}`,
    `${unknown.map((name) => "@" + name).join(", ")}: 이런 이름은 없어요.${meant ? ` 혹시 @${meant}인가요?` : ""}`) + again;
}
function send() {
  const text = box.value.trim(), d = now();
  if (!text || $("send").disabled || flying) return;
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
// An answer that was not typed in the box: one click, or in the notification. Returns whether it was posted.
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

/* What @ offers: each AI by its name, and with the @ those that call several: all of one kind, and everyone. The button that says who
   gets the text offers the same, and nobody in particular. */
let isChoosing = false; // whether the list came with that button
function offers() {
  const nicksOf = (who) => Object.keys(chat.nicknames).filter((nick) => who.every((name) => chat.nicknames[nick].who.includes(name)));
  const several = KINDS.filter((kind) => chat.nicknames[kind]?.who.length > 1);
  return [...(isChoosing && !chat.view ? [{ name: "", nicks: [], title: t("Everyone", "모두"), face: () => face("all"), say: t("One answer is enough", "한 명이 답하면 돼요") }] : []),
    ...here().map((a) => ({ name: a.name, nicks: [...a.aliases, ...nicksOf([a.name])], face: () => face(a.name, faceState(a)), say: stateOf(a).split(/[,.]/)[0] })),
    ...several.map((kind) => ({ name: kind, isMany: true, nicks: nicksOf(chat.nicknames[kind].who), face: () => face(kind, "", kind), say: t(`All ${chat.nicknames[kind].who.length} of ${PROGRAMS[kind]}`, `${PROGRAMS[kind]} ${chat.nicknames[kind].who.length}명 모두`) })),
    { name: "all", isMany: true, nicks: [t("everyone", "모두")], face: () => face("all"), say: t("Each of them answers", "모두가 각자 답해요") }];
}
let picked = 0;
const wordAt = () => box.value.slice(0, box.selectionStart).match(/(?:^|\s)@([\p{L}\p{N}_-]*)$/u)?.[1];
function suggest() {
  const word = isChoosing ? "" : wordAt()?.toLowerCase(), list = $("suggest");
  const found = word === undefined ? [] : offers().filter((one) => [one.name, ...one.nicks].some((name) => name.toLowerCase().startsWith(word)));
  list.hidden = !found.length;
  picked = 0;
  list.replaceChildren(...found.map((one, i) => {
    const li = el("li", "", one.face(), el("b", "", one.title || (one.isMany ? "@" : "") + one.name), el("span", "", one.say));
    li.id = "pick-" + one.name;
    li.setAttribute("role", "option");
    li.ariaSelected = String(!i);
    li.onmousedown = (e) => {
      e.preventDefault();
      pick(one.name);
    };
    return li;
  }));
  list.scrollTop = 0;
  // On the phone it lies over the question, right above the text, and is as high as there is room.
  if (onPhone) {
    list.style.setProperty("--over", form.offsetHeight + 8 + "px");
    list.style.setProperty("--free", form.getBoundingClientRect().top - 12 + "px");
  }
  if (found.length) box.setAttribute("aria-activedescendant", "pick-" + found[0].name); else box.removeAttribute("aria-activedescendant");
}
function closeList() {
  isChoosing = false;
  $("suggest").hidden = true;
}
// With the button the name goes in front, in the place of those that the text calls there so far.
function choose(name) {
  const isAnswer = Boolean(name) && answered()?.sender === name, put = !name || isAnswer || name === chat.view ? "" : `@${name} `;
  const [called] = box.value.match(/^(?:\s*@[\p{L}\p{N}_-]+[,:]?(?:\s+|$))*/u), at = put.length + Math.max(0, box.selectionStart - called.length);
  closeList();
  if (!isAnswer) Object.assign(now(), { re: null, waits: null, left: openHere().map((q) => q.id) });
  box.focus();
  box.setSelectionRange(0, called.length);
  if (put) type(put); else if (called) document.execCommand("delete");
  box.setSelectionRange(at, at);
  keep();
  drawBox();
}
function pick(name) {
  if (isChoosing) return choose(name);
  const word = wordAt();
  if (word === undefined) return;
  // The whole word goes, also what stands after the cursor.
  const rest = box.value.slice(box.selectionStart).match(/^[\p{L}\p{N}_-]*/u)[0];
  box.setSelectionRange(box.selectionStart - word.length - 1, box.selectionStart + rest.length);
  type(`@${name} `);
  closeList();
}
document.addEventListener("selectionchange", () => { if (!$("suggest").hidden && !isChoosing) suggest(); });
box.onblur = closeList;

box.onkeydown = (e) => {
  // 229: the Enter that ends a Hangul syllable, which must not send.
  if (e.isComposing || e.keyCode === 229) return;
  const list = $("suggest"), all = [...list.children];
  if (!list.hidden) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      picked = (picked + (e.key === "ArrowDown" ? 1 : all.length - 1)) % all.length;
      all.forEach((li, i) => (li.ariaSelected = String(i === picked)));
      all[picked].scrollIntoView({ block: "nearest" });
      return box.setAttribute("aria-activedescendant", all[picked].id);
    }
    if (e.key === "Enter" || e.key === "Tab") {
      e.preventDefault();
      return pick(all[picked].id.slice(5));
    }
    if (e.key === "Escape") {
      e.stopPropagation();
      return closeList();
    }
  }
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
$("aim").onmousedown = (e) => e.preventDefault();
$("aim").onclick = () => {
  if (!$("suggest").hidden) return closeList();
  box.focus();
  isChoosing = true;
  suggest();
};
$("let-go").onmousedown = (e) => e.preventDefault();
$("let-go").onclick = letGo;
