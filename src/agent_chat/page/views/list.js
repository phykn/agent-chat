// The AIs: their faces, what each is doing, and the list of them at the left.
import { $, ago, ask, atWork, dayKey, dayOf, el, icon, isNow, lasting, logo, LOOK_THERE, ms, noteText, onPhone, phoneEvents, press, ring, span, t, timeOf } from "../shared/base.js";
import { agent, chat, gone, here, HUB, isGuest, kindOf, PROGRAMS, refresh, setView, unseen } from "../shared/chat.js";
import { isForOwner } from "./log/blocks.js";
import { sure } from "./sheets/sheet.js";
import { plain } from "../shared/text.js";

/* Faces: the official icon of each AI. There may be several of Claude Code and Codex, so the name stands beside it wherever it
   shows. */
// state: "working", "waiting" (for another AI), "stuck", "away", "asks" (the owner) or nothing.
export function face(name, state = "", kind = name === "all" ? name : kindOf(name)) {
  const node = el("span", "", kind === "all" ? ring("", { dot: true }) : el("span", "disc", (kind === "claude" || kind === "muse") && logo(kind)));
  node.ariaHidden = "true";
  node.dataset.kind = kind;
  return setState(node, state);
}
// The face stays the same node, so that it glides from one state to the next.
function setState(node, state) {
  node.className = `face ${node.dataset.kind} ${state}`;
  node.querySelector(".turn, .still")?.remove();
  if (state === "working") node.append(ring("turn", { thin: true }));
  if (state === "waiting" || state === "stuck") node.append(ring("still", { thin: true }));
  return node;
}
// Whoever signs a message: an AI, the owner, who is the dot, or the hub.
export const faceOf = (m) => (m.sender === "owner" ? el("span", "me") : m.sender === HUB ? ring("hub", { dot: true }) : face(m.sender, "", kindOf(m.sender, m)));

/* What an AI is doing */
const asks = (a) => chat.questions.some((m) => m.sender === a.name);
const late = (a) => {
  const id = a.owes.findLast((id) => a.read_upto >= id), msg = id && chat.byId.get(id);
  return a.state !== "working" && msg && Date.now() - ms(msg.at) > 18e4 ? msg : null;
};
// The last sign of a session at work: what it writes down for itself ("now": in the last minutes), or what it said here.
export const heardOf = (a) => (a.heard === "now" ? Date.now() : [a.working_since, a.heard, chat.byId.get(chat.posted.get(a.name))?.at].filter(Boolean).sort().at(-1));
// So long without a sign it may be waiting for a yes in its own window. If only its messages tell, silence means less.
export const isQuiet = (a) => !isGuest(a.name) && !a.unseen && a.state === "working" && Date.now() - ms(heardOf(a)) > (a.heard ? 6e5 : 36e5);
const hasAsked = (a) => a.state === "working" && a.asked;
const goneSince = (a) => (a.left ? t(`Left ${ago(a.seen)}`, `${ago(a.seen)}에 나갔어요`.replace("방금에", "방금")) : t(`Last here ${ago(a.seen)}`, `${ago(a.seen)}까지 있었어요`));
const outSince = (a) => t(`You removed it ${ago(a.out)}`, `${ago(a.out)}에 내보냈어요`.replace("방금에", "방금"));

// A Codex comes only while its conversation is open: unlike a Claude Code, the app cannot open it.
export const isShut = (a) => a.kind === "codex" && a.state === "away" && !a.left && !a.out && !a.note;

// A Pickle that does not listen all the time: with the first kind of invitation it looks every five minutes.
export const isSlow = (a) => a.quick === false;

// The second line in the list, and whether the owner has to do something: it "asks" them, or is "stuck" without them.
function doing(a) {
  const owed = late(a);
  if (a.out) return [outSince(a)];
  if (asks(a)) return [t("Waits for your answer", "내 답을 기다려요"), "asks"];
  // What keeps it away matters once something waits for it.
  if (a.note) return [noteText(a.note), a.waits || a.owes.length ? "stuck" : "note"];
  // Whoever opens its window now does not see what it does there, and the one or the other gets lost.
  if (a.unseen) return [t("At work, its window closed", "창 없이 일하는 중")];
  if (hasAsked(a)) return [t("Asked for your OK. ", "허락을 물었어요. ") + LOOK_THERE, "stuck"];
  if (isQuiet(a)) return [t(`Nothing heard ${lasting(heardOf(a))}`, `${lasting(heardOf(a))} 소식 없음`), "stuck"];
  if (a.state === "working") return [a.task ? plain({ ...a.task, to: ["-"] }) : ""];
  if (owed) return [t(`No answer ${lasting(owed.at)}`, `${lasting(owed.at)} 답 없음`), "stuck"];
  if (a.opens && a.waits) return [t("On its way", "부르는 중")];
  if (isShut(a)) return [t("Closed. Answers once it is open", "닫혀 있어요. 열어야 답해요")];
  if (a.state === "away") return [goneSince(a)];
  if (a.waits) return [t("On its way", "부르는 중")];
  if (a.waits_for.length) return [t(`Waits for ${a.waits_for.join(", ")}`, `${a.waits_for.join(", ")} 답을 기다리는 중`)];
  return [""];
}
export const isStuck = (a) => doing(a)[1] === "stuck";
// The same in a sentence. What stands before the first full stop is enough beside its name.
export function stateOf(a) {
  const owed = late(a);
  if (a.out) return outSince(a);
  if (a.note) return noteText(a.note);
  if (a.unseen) return t("At work with its window closed. Do not open the window until it is done", "창 없이 일하고 있어요. 끝날 때까지 그 창을 열지 마세요");
  if (hasAsked(a)) return t(`Asked for your OK at ${timeOf(a.asked)}. `, `${timeOf(a.asked)}에 허락을 물었어요. `) + LOOK_THERE;
  if (isQuiet(a)) return t(`Nothing heard ${lasting(heardOf(a))}. It may be waiting for your OK. `, `${lasting(heardOf(a))} 소식이 없어요. 허락을 기다리는 중일 수 있어요. `) + LOOK_THERE;
  if (a.state === "working") return atWork(a.working_since).replace(/^a/, "A");
  if (owed) return t(`No answer ${lasting(owed.at)}. It has read your message`, `${lasting(owed.at)} 답이 없어요. 글은 읽었어요`);
  if (a.opens) return t("Its window is closed. Comes when you call it by name", "창이 닫혀 있어요. 이름으로 부르면 와요");
  if (isShut(a)) return onPhone ? t("This Codex is closed. Open the conversation again on your Mac, and it answers", "Codex가 닫혀 있어요. Mac에서 이 대화를 다시 열어야 답해요")
    : t("This Codex is closed. Open the conversation again, and it answers", "Codex가 닫혀 있어요. 이 대화를 다시 열어야 답해요");
  if (a.state === "away") return a.left ? goneSince(a) : t("Not here. ", "지금 없어요. ") + goneSince(a);
  return isSlow(a) ? t("Comes within 5 minutes when you write to it", "글을 쓰면 5분 안에 와요") : t("Comes when you write to it", "글을 쓰면 바로 와요");
}
// How it stands with all of them: who is at work, or else how many are here.
// isShort: without their names.
export function allState(isShort) {
  const busy = chat.agents.filter((a) => a.state === "working").map((a) => a.name), here = chat.agents.filter((a) => a.state !== "away").length;
  return busy.length > (isShort ? 1 : 2) ? t(`${busy.length} AIs at work`, `AI ${busy.length}명이 일하는 중`) : busy.length ? t(`${busy.join(", ")} at work`, `${busy.join(", ")} 일하는 중`) : here ? t(`${here} AI${here > 1 ? "s" : ""} here`, `AI ${here}명이 있어요`)
    : chat.agents.some((a) => a.opens) ? t("Call an AI by its name", "이름으로 부르면 와요") : t("No AI is here now", "지금 AI가 없어요");
}
export const faceState = (a) => (!a ? "" : asks(a) ? "asks" : a.state === "working" ? (hasAsked(a) || isQuiet(a) ? "stuck" : "working")
  : a.state === "away" ? "away" : a.waits || a.waits_for.length ? "waiting" : "");

/* The list */
const rows = new Map(); // name -> its row; kept, so that focus stays and the rings turn on
function row(name) {
  const node = press("row", "", () => (name === "gone" ? showGone() : setView(name === "all" ? null : name)));
  const kept = { node, li: el("li", "", node), parts: {} };
  rows.set(name, kept);
  return kept;
}
function fill(name, a, hasNews) {
  const kept = rows.get(name) || row(name), { node, parts } = kept;
  const [does, need = ""] = a ? doing(a) : [""];
  // On the phone the list has a page of its own, with room for what each said last.
  const last = onPhone && a && !does && chat.messages.findLast((m) => m.sender === name && isForOwner(m));
  const say = does || (last ? plain(last) : onPhone && a ? stateOf(a) : "");
  const title = name === "all" ? t("All Messages", "전체 대화") : name !== "gone" ? name : gone().some((a) => a.out) ? t(`Not in the chat: ${gone().length}`, `채팅에 없는 AI ${gone().length}명`)
    : t(`Away for days: ${gone().length}`, `며칠째 안 온 AI ${gone().length}명`);
  // Where the others show when they last wrote, it has to say that this is how long.
  // Without a line nobody knows whether it is still at it.
  const since = a?.state === "working" && !need && !(onPhone && !phoneEvents.readyState) && a.working_since;
  const when = since ? (!onPhone ? span : isNow(since) ? atWork : lasting)(since) : last ? (dayKey(last.at) === dayKey(Date.now()) ? timeOf(last.at) : dayOf(last.at, true)) : "";
  const now = { kind: a?.kind || name, state: faceState(a), title, say, need, when, mark: need === "stuck" ? "you stuck" : need === "asks" || hasNews ? "you" : "" };
  // Only what changed is drawn anew.
  if (now.kind !== parts.kind) node.querySelector(".face, .icon")?.remove(), node.prepend(name === "gone" ? icon("chev") : face(name, now.state, now.kind));
  else if (now.state !== parts.state) setState(node.firstChild, now.state);
  if (now.title !== parts.title || say !== parts.say || need !== parts.need) {
    node.querySelector(".label")?.remove();
    node.firstChild.after(el("span", "label", el("b", "", title), say && el("small", need === "note" ? "long" : need && "need", say)));
  }
  if (when !== parts.when || now.mark !== parts.mark) {
    node.querySelector(".when, .you")?.remove();
    if (now.mark) node.append(el("i", now.mark, need === "stuck" && icon("bang")));
    else if (when) node.append(el("span", "when", when));
  }
  kept.parts = now;
  const others = (a?.aliases || []).filter((nick) => nick !== name).join(", "), program = a && !isGuest(name) && PROGRAMS[a.kind];
  node.title = a ? [others ? `${name} (${others})` : name, [program, a.folder].filter(Boolean).join(", "), stateOf(a), say && !need && say].filter(Boolean).join("\n") : title;
  const state = a && stateOf(a);
  node.ariaLabel = [title, program, state, !state?.includes(say) && say, hasNews && t("new message", "새 글")].filter(Boolean).join(", ");
  if (name !== "gone" && !onPhone) node.ariaPressed = String((chat.view || "all") === name && $("wall").hidden);
  return kept.li;
}

let unfolded = false;
function showGone() {
  unfolded = !unfolded;
  drawList();
}
export function drawList() {
  const news = new Set(unseen().map((m) => m.sender)), away = gone(), list = $("agents");
  const nodes = [...(onPhone ? [] : [fill("all")]), ...here().map((a) => fill(a.name, a, a.name !== chat.view && news.has(a.name)))];
  if (away.length) {
    nodes.push(fill("gone"), ...(unfolded || away.some((a) => a.name === chat.view) ? away.map((a) => fill(a.name, a, false)) : []));
    rows.get("gone").node.ariaExpanded = String(unfolded);
  }
  for (const name of [...rows.keys()]) if (!agent(name) && !["all", "gone"].includes(name)) rows.delete(name);
  if (nodes.length !== list.children.length || nodes.some((node, i) => list.children[i] !== node)) {
    const box = onPhone ? $("names") : list, top = box.scrollTop;
    list.replaceChildren(...nodes);
    box.scrollTop = top;
  }
  // The empty chat says it itself.
  $("nobody").hidden = !chat.messages.length || chat.agents.some((a) => a.state !== "away");
}

// Stops one that works with its window closed. Returns what went wrong.
export async function halt(name) {
  if (!await sure(t(`Stop ${name}?`, `${name}: 멈출까요?`), t("What it is doing now is dropped. Write to it when you need it again.", "지금 하던 일은 그만둬요. 다시 필요하면 글을 쓰세요."), t("Stop", "멈추기"))) return "";
  try { await ask("/api/agents/stop", { name }); } catch (e) { return e.message; }
  return "";
}
// Sends one out of the chat, and brings it back. Each returns what went wrong.
export async function sendOut(name) {
  const a = agent(name), isAtWork = a.state === "working" || a.owes.length;
  if (!await sure(t(`Remove ${name} from the chat?`, `${name}: 채팅에서 내보낼까요?`), t("It can then neither read nor write here. ", "이 채팅을 더는 보거나 쓰지 못해요. ")
    + (isGuest(name) ? t("Its messages and its connection stay, and you can bring it back here.", "나눈 글과 연결은 그대로 남고, 여기서 다시 부를 수 있어요.") : t("Its messages stay, and you can bring it back here.", "나눈 글은 그대로 남고, 여기서 다시 부를 수 있어요."))
    + (isAtWork ? t(" What it is doing now will not come here, so ask another AI if you still need it.", " 하던 일의 결과도 올라오지 않으니, 필요하면 다른 AI에게 부탁하세요.") : ""), t("Remove", "내보내기"))) return "";
  try { await ask("/api/agents/out", { name }); } catch (e) { return e.message; }
  return "";
}
export async function bringBack(name) {
  try { await ask("/api/agents/back", { name }); } catch (e) { return e.message; }
  return "";
}
// One that comes back joins the list again by itself.
export async function forget(name) {
  if (!await sure(t(`Remove ${name} from the list?`, `${name}: 목록에서 지울까요?`), t("Its messages stay. To have it back, write “join the chat” in its window.", "나눈 글은 남아요. 그 창에 “채팅 들어가”라고 쓰면 다시 들어와요."),
    t("Remove", "지우기"))) return "";
  try { await ask("/api/agents/forget", { name }); } catch (e) {
    return e.silent ? e.message : t(`${name} is back, so it stays in the list.`, "방금 돌아와서 목록에 그대로 있어요.");
  }
  setView(null);
  refresh().catch(() => {});
  return "";
}
