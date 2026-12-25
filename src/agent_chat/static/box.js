// The message box: whom it goes to, the question it answers, the names that @ offers, and sending.
import { $, ago, ask, calm, el, icon, press, t, words } from "./base.js";
import { agent, chat, here, isGuest, isOpen, KINDS, kindOf, post, PROGRAMS } from "./chat.js";
import { face, faceState, stateOf } from "./list.js";
import { aimAt, goTo, isInSight, toWhom } from "./log.js";
import { itemsOf, strip } from "./pictures.js";
import { closeOver } from "./search.js";
import { isYesNo, known, MENTION, plain, plainLines, question, QUOTED, shown } from "./text.js";

const box = $("text"), form = $("form");
// What is half written, for each view: its text; re: the message it answers; auto: only because a question is open; left: the
// questions that the owner does not want to answer now.
const drafts = JSON.parse(localStorage.getItem("drafts")) || { [localStorage.getItem("view") || ""]: { text: localStorage.getItem("draft") || "" } }; // as version 1 kept it
const now = () => (drafts[chat.view || ""] ||= { text: "" });
const keep = () => localStorage.setItem("drafts", JSON.stringify(drafts));
let info = null; // why something was not sent: { text, again, stays: also while the owner types, view: where it happened }
let sending = false;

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
const openHere = () => chat.questions.filter((q) => !chat.view || q.sender === chat.view);
export function answer(m) {
  closeOver();
  Object.assign(now(), { re: m.id, auto: false });
  keep();
  drawBox();
  box.focus();
}
// The app has led to a message: an empty box answers it.
export function turnTo(id) {
  const m = chat.byId.get(id);
  if (m && agent(m.sender) && !now().text.trim()) answer(m);
}
// Something else than the answer comes first. An open question stays above the box.
export function letGo() {
  const d = now();
  if (!d.re) return false;
  d.left = [...(d.left || []).filter(isOpen), d.re];
  d.re = null;
  keep();
  drawBox();
  return true;
}
function aim() {
  const d = now(), isEmpty = !d.text.trim();
  if (!chat.loaded) return;
  // What is begun keeps its aim, whatever becomes of the question.
  if (d.re && (!answered() || d.auto && isEmpty && !isOpen(d.re))) d.re = null;
  // An empty box turns by itself to the question that has waited longest.
  const next = !d.re && isEmpty && openHere().find((q) => !d.left?.includes(q.id));
  if (next) Object.assign(d, { re: next.id, auto: true });
}

let drawn = "";
export function drawBox() {
  aim();
  const to = whom(), names = toWhom(to), re = to.includes(answered()?.sender) ? answered() : null, asked = re && isOpen(re.id), open = openHere();
  // The question stands above the box if it is out of sight, or if there are several and it has to be clear which one is meant.
  const bad = info?.view === chat.view && info, card = bad ? null : re ? (asked && open.length > 1 || !isInSight(re.id)) && re : open[0] && !isInSight(open[0].id) && open[0];
  const key = JSON.stringify([bad?.text, card?.id, card && isOpen(card.id), re?.id, open.length, card?.pictures?.map((p) => p.copy)]);
  // Drawn anew only if it changed, so that VoiceOver says a question once and a pressed button stays.
  if (key !== drawn) {
    drawn = key;
    $("asks").replaceChildren(...(bad ? [notice()] : card ? [about(card, card === re, open.length - 1)] : []));
  }
  const time = $("asks").querySelector(".when");
  if (time && time.textContent !== ago(card.at)) time.textContent = ago(card.at);
  aimAt(re?.id);
  form.classList.toggle("asked", Boolean(asked));
  $("let-go").hidden = !re;
  if ($("aim").textContent !== names) $("aim").textContent = names;
  $("aim").title = to.length ? t("Choose whom it goes to", "받을 상대 고르기") : t("Everyone gets it, and one answer is enough. Press to choose just one", "모두가 받고, 한\u00a0명이 답하면 돼요. 누르면 한\u00a0명만 고를 수 있어요");
  const isAway = to.length === 1 ? agent(to[0])?.state === "away" : !to.length && chat.loaded && chat.agents.every((a) => a.state === "away");
  box.placeholder = re ? t("Write your answer", "답을 쓰세요")
    : isAway ? to.length ? t("It gets this when it is back", "글을 남기면 돌아와서 받아요") : t("No AI is here now. The next one that joins gets this", "지금 AI가 없어요. 글을 남기면 다음에 들어온 AI가 받아요")
    : !to.length && innerWidth > 760 ? t("Write a message. Use @ to call just one", "할 말을 쓰세요. 한\u00a0명만 부를 땐 @이름") : t("Write a message", "할 말을 쓰세요");
}
function notice() {
  return el("div", "ask bad", icon("alert"), el("p", "", info.text), el("div", "side", info.again && press("btn", "", info.again, t("Try Again", "다시 시도")),
    press("round small", t("Close", "닫기"), () => tellOwner(null), icon("x"))));
}
function tellOwner(text, again, stays) {
  info = text && { text, again, stays, view: chat.view };
  drawBox();
}
function about(m, isAim, others) {
  const asks = isOpen(m.id), [before, asked, after] = asks ? question(shown(m)) : ["", "", ""], part = (text) => ({ ...m, text, to: ["-"] });
  // The time changes by itself, which VoiceOver need not say.
  const time = el("span", "when", ago(m.at));
  time.ariaHidden = "true";
  const title = el("div", "title", el("b", "", asks ? t(`${m.sender} asks`, `${m.sender}의 질문`) : t(`Answering ${m.sender}`, `${m.sender}의 글에 답하기`)), time,
    others > 0 && asks && el("span", "", t(`${others} more after this`, `질문이 ${others}개 더 있어요`)));
  const first = asked && plain(part([before, after].join("\n"))), lines = plainLines(asked ? part(asked) : m);
  const say = el("div", "words", title, ...(asks ? [first && el("p", "", ...words(first)), el("div", "q", ...(lines.length ? lines : [plain(m)]).map((line) => el("p", "", ...words(line))))]
    : [el("p", "", ...words(plain(m)))]));
  say.title = t("Show in Chat", "대화에서 보기");
  say.onclick = () => getSelection().isCollapsed && goTo(m.id);
  return el("div", "ask" + (asks ? "" : " quote"), face(m.sender, asks ? "asks" : "", kindOf(m.sender, m)),
    el("div", "", say, asks && strip(itemsOf([m]), { high: 72, most: 7 }), asks && choices(m, isAim)));
}
const YES = t("Yes, do that", "그렇게 해 줘");
// What can be done with an open question: the same in the chat and above the box. isAim: the box answers it already.
export function choices(m, isAim) {
  const [, asked] = question(shown(m)), once = (act) => (e) => e.detail < 2 && act(); // the second click of two would meet the next question
  return el("div", "quick", asked && isYesNo(asked) && press("btn", "", once(() => say(m.id, YES)), YES), !isAim && press("btn to-answer", "", () => answer(m), t("Answer", "답하기")),
    press("btn", t("Takes the question away without an answer", "답하지 않고 질문을 치워요"), once(() => drop(m)), t("No Answer", "답 안 하기")));
}
function drop(m) {
  chat.questions = chat.questions.filter((q) => q.id !== m.id);
  if (now().re === m.id) now().re = null;
  drawBox();
  ask("/api/question/drop", { id: m.id }).catch(() => {});
  box.focus();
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
  keep();
  size();
  drawBox();
  suggest();
};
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

/* Sending */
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
  if (isGuest(kind)) return t(`${program} is not connected. Connect it in Settings, or take its name out.`, `${program}: 연결돼 있지 않아요. 설정에서 연결하거나, 이름을 빼고 보내세요.`) + again;
  if (kind) return t(`No ${program} is in the chat. Say “join the chat” there, or take the name out.`, `${program}: 채팅에 없어요. 거기서 “채팅 들어가”라고 하거나, 이름을 빼고 보내세요.`) + again;
  const [meant] = [...chat.agents.map((a) => a.name), ...nicks].filter((name) => apart(unknown[0], name) <= (name.length > 4 ? 2 : 1)).sort((a, b) => apart(unknown[0], a) - apart(unknown[0], b));
  return t(`Nobody here is named ${unknown.map((name) => "@" + name).join(", ")}.${meant ? ` Did you mean @${meant}?` : ""}`,
    `${unknown.map((name) => "@" + name).join(", ")}: 이런 이름은 없어요.${meant ? ` 혹시 @${meant}인가요?` : ""}`) + again;
}
let last = { text: "", once: "" }; // a text that is tried again keeps its number, so that it is never posted twice
async function send() {
  const text = box.value.trim(), d = now(), view = chat.view;
  if (!text || $("send").disabled || sending) return;
  const problem = warning(text);
  if (problem) return tellOwner(problem);
  const to = whom(), named = namesIn(text), called = namesIn(text, false), re = answered(), answers = re && to.includes(re.sender);
  // Whom the text itself does not call, that name goes in front. After it a nickname calls nobody without its @ any more.
  const missing = answers || to.every((name) => named.includes(name)) ? [] : to.filter((name) => !called.includes(name));
  // A quote or code must start its own line.
  const full = missing.length ? missing.map((name) => "@" + name).join(" ") + (/^\s*(>|```|~~~)/.test(text) ? "\n" : " ") + text : text;
  if (last.text !== full) last = { text: full, once: crypto.randomUUID() };
  sending = true;
  form.classList.add("sending");
  try {
    await post(full, answers ? re.id : 0, last.once);
    last = { text: "", once: "" };
    // What was typed on meanwhile stays.
    d.text = d.text.trim() === text ? "" : d.text.replace(text, "").trim();
    d.re = null;
    keep();
    info = null;
    if (chat.view === view) {
      box.value = d.text;
      size();
    }
  } catch (e) {
    info = { text: e.silent ? t("The app did not answer. If your message is not in the chat above, try again.", "앱이 응답하지 않았어요. 위 대화에 내 글이 없으면 다시 시도하세요.") : t("Not sent. ", "보내지 못했어요. ") + e.message, again: send, view };
  }
  sending = false;
  form.classList.remove("sending");
  $("suggest").hidden = true;
  drawBox();
}
// An answer that was not typed in the box: one click, or in the notification. Returns whether it was posted.
export async function say(id, text, once = crypto.randomUUID()) {
  const d = now();
  try {
    await post(text, id, once);
    if (d.re === id) d.re = null;
    keep();
    tellOwner(null);
    return true;
  } catch (e) {
    if (d.text.trim()) tellOwner(`${t("Not sent: ", "보내지 못했어요: ")}“${text}”. ${e.message}`, () => say(id, text, once), true);
    else {
      // It waits in the box, where it can be sent again.
      Object.assign(d, { text, re: id, auto: false });
      last = { text, once };
      keep();
      showDraft();
      tellOwner(t("Not sent. ", "보내지 못했어요. ") + e.message, send);
    }
    return false;
  }
}
form.onsubmit = (e) => {
  e.preventDefault();
  send();
};

/* What @ offers: each AI by its name, and with the @ those that call several: all of one kind, and everyone */
function offers() {
  const nicksOf = (who) => Object.keys(chat.nicknames).filter((nick) => who.every((name) => chat.nicknames[nick].who.includes(name)));
  const several = KINDS.filter((kind) => chat.nicknames[kind]?.who.length > 1);
  return [...here().map((a) => ({ name: a.name, nicks: [...a.aliases, ...nicksOf([a.name])], face: () => face(a.name, faceState(a)), say: stateOf(a).split(/[,.]/)[0] })),
    ...several.map((kind) => ({ name: kind, isMany: true, nicks: nicksOf(chat.nicknames[kind].who), face: () => face(kind, "", kind), say: t(`All ${chat.nicknames[kind].who.length} of ${PROGRAMS[kind]}`, `${PROGRAMS[kind]} ${chat.nicknames[kind].who.length}명 모두`) })),
    { name: "all", isMany: true, nicks: [t("everyone", "모두")], face: () => face("all"), say: t("Each of them answers", "모두가 각자 답해요") }];
}
let picked = 0;
const wordAt = () => box.value.slice(0, box.selectionStart).match(/(?:^|\s)@([\p{L}\p{N}_-]*)$/u)?.[1];
function suggest() {
  const word = wordAt()?.toLowerCase(), list = $("suggest");
  const found = word === undefined ? [] : offers().filter((one) => [one.name, ...one.nicks].some((name) => name.toLowerCase().startsWith(word)));
  list.hidden = !found.length;
  picked = 0;
  list.replaceChildren(...found.map((one, i) => {
    const li = el("li", "", one.face(), el("b", "", (one.isMany ? "@" : "") + one.name), el("span", "", one.say));
    li.id = "pick-" + one.name;
    li.setAttribute("role", "option");
    li.ariaSelected = String(!i);
    li.onmousedown = (e) => {
      e.preventDefault();
      pick(one.name);
    };
    return li;
  }));
  if (found.length) box.setAttribute("aria-activedescendant", "pick-" + found[0].name); else box.removeAttribute("aria-activedescendant");
}
function pick(name) {
  const word = wordAt();
  if (word === undefined) return;
  // The whole word goes, also what stands after the cursor.
  const rest = box.value.slice(box.selectionStart).match(/^[\p{L}\p{N}_-]*/u)[0];
  box.setSelectionRange(box.selectionStart - word.length - 1, box.selectionStart + rest.length);
  type(`@${name} `);
  $("suggest").hidden = true;
}
document.addEventListener("selectionchange", () => { if (!$("suggest").hidden) suggest(); });
box.onblur = () => ($("suggest").hidden = true);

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
      return void (list.hidden = true);
    }
  }
  if (e.key === "Enter" && !e.shiftKey) {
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
  if ($("suggest").hidden) return type((/\S$/.test(box.value.slice(0, box.selectionStart)) ? " " : "") + "@");
  // Pressed again, the @ of the first time goes with the names it offered.
  if (wordAt() === "") document.execCommand("delete");
  $("suggest").hidden = true;
};
$("let-go").onmousedown = (e) => e.preventDefault();
$("let-go").onclick = letGo;
