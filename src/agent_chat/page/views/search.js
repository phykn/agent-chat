// What opens over the chat: all of its pictures, and what is found in it. On the phone, which has room for one thing at a time, the
// list of the AIs and the settings as well.
import { $, ask, dayKey, dayOf, el, onPhone, press, t, timeOf, words } from "../shared/base.js";
import { chat, on } from "../shared/chat.js";
import { drawList, faceOf } from "./list.js";
import { isForOwner } from "./log/blocks.js";
import { goTo, lookAgain } from "./log/log.js";
import { isSaid } from "./phone.js";
import { itemsOf } from "./pictures/tiles.js";
import { openWall, rows } from "./pictures/wall.js";
import { plain } from "../shared/text.js";

let round = 0; // only the answer to the latest question counts
const PAGES = ["wall", "hits", ...(onPhone ? ["names", "more"] : [])];
// Which of them is open; "log" is the chat.
export const page = () => PAGES.find((id) => !$(id).hidden) || "log";
export const isOver = () => page() !== "log";
let before = null; // leads to where the owner was before a hit, a picture or a line led them elsewhere: Back on the phone
export const wayBack = (way) => (before = way);
export function backTo() {
  const way = before;
  before = null;
  return Boolean(way?.());
}
export function turnPage(to) {
  before = null;
  for (const id of PAGES) $(id).hidden = id !== to;
  if (to !== "hits") round++;
  $("log").inert = $("dock").hidden = isOver();
  $("find").hidden = $("hits").hidden;
  $("open-find").hidden = $("open-pictures").hidden = !$("hits").hidden;
  $("open-pictures").ariaPressed = String(!$("wall").hidden);
  drawList();
  lookAgain();
}
export function closeOver(isLed) {
  if (!isOver()) return false;
  const was = page();
  turnPage("log");
  if (isLed && ["wall", "hits"].includes(was)) before = () => (turnPage(was), true);
  if (!onPhone) $("text").focus();
  return true;
}
export function openPictures() {
  if (!$("wall").hidden) return closeOver();
  turnPage("wall");
  openWall();
}
export function openFind() {
  if ($("hits").hidden) {
    turnPage("hits");
    find();
  }
  $("query").focus();
  $("query").select();
}

// The line below the title shows as soon as something is behind it.
for (const id of PAGES) $(id).addEventListener("scroll", () => lookAgain(), { passive: true });
// What the hub was asked for, or null if it does not come. Then node says why, and after a second without an answer that it is under
// way. later: what becomes of it once there is a line again. isWanted: whether node still waits for it.
export async function fetched(asked, node, busy, later, again, isWanted) {
  const say = (text, cls = "", ...more) => isWanted() && node.replaceChildren(el("p", "none " + cls, ...words(text), ...more));
  const timer = setTimeout(() => say(isSaid ? later : busy), isSaid ? 0 : 1000);
  try { return await asked; } catch (e) {
    if (onPhone && e.silent) say(later, "lost"); else say(e.message, e.silent ? "lost" : "", press("btn", "", again, t("Try Again", "다시 시도")));
    return null;
  } finally { clearTimeout(timer); }
}

// What it could not find without the Mac it finds once that is back.
on("current", () => { if ($("hits-in").querySelector(".lost")) find(); });

async function find() {
  const text = $("query").value.trim(), mine = ++round;
  if (!text) return draw([], itemsOf(chat.messages).reverse());
  const said = await fetched(ask("/api/search?text=" + encodeURIComponent(text)), $("hits-in"), t("Searching…", "찾고 있어요…"),
    t("It will search once you're connected again.", "다시 연결되면 찾아볼게요."), find, () => mine === round);
  if (!said || mine !== round) return;
  // A picture is found by its own message, and by what was asked for.
  const found = said.messages.reverse(), ids = new Set(found.map((m) => m.id));
  draw(found, itemsOf([...found, ...said.made.filter((m) => !ids.has(m.id))]).sort((a, b) => b.id - a.id), text, said.most);
}
function draw(found, pictures, text, most) {
  const box = $("hits-in"), seen = new Set(), out = [];
  const some = pictures.filter((p) => !seen.has(p.path) && seen.add(p.path)).slice(0, text ? 24 : 12);
  if (some.length) out.push(el("h2", "", text ? t("Pictures", "그림") : t("Latest pictures", "최근 그림")), ...rows(some, box.clientWidth, 110, () => some));
  // What the owner said or was told comes first, then what the agents told each other.
  const isMine = (m) => m.sender === "owner" || isForOwner(m);
  const each = text?.split(/\s+/).map((word) => word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  // Where all of it stands as it was written, that is meant, else each word.
  const marks = text && [each.join("\\s+"), each.join("|")].map((what) => new RegExp(`(${what})`, "gi"));
  for (const [name, list] of [[t("With you", "나와 나눈 글"), found.filter(isMine)], [t("Between your AIs", "AI끼리 나눈 글"), found.filter((m) => !isMine(m))]]) {
    if (!list.length) continue;
    out.push(el("h2", "", name), ...list.slice(0, 12).map((m) => hit(m, marks)));
    if (list.length > 12) {
      const rest = () => [...list.slice(12).map((m) => hit(m, marks)), list.length >= most && el("p", "rest", t(`Only the latest ${most}. Another word finds older ones.`, `최근 ${most}개만 보여요. 단어를 더 쓰면 오래된 글도 찾아요.`))];
      const more = press("more", "", () => more.replaceWith(...rest().filter(Boolean)), t(`${list.length - 12} more`, `${list.length - 12}개 더 보기`));
      out.push(more);
    }
  }
  if (!out.length) out.push(el("p", "none", text ? t(`Nothing found for “${text}”`, `“${text}” 검색 결과가 없어요`) : t("Finds words, names and pictures in the whole chat.", "모든 대화에서 글, 이름, 그림을 찾아요.")));
  box.replaceChildren(...out);
  $("hits").scrollTop = 0;
  at = -1;
  aim();
}
function hit(m, marks) {
  const text = plain(m), mark = marks.find((one) => text.search(one) >= 0) || marks[1], found = text.search(mark);
  // From a little before the first word that was found.
  const from = found > 60 ? text.lastIndexOf(" ", found - 24) + 1 : 0;
  const parts = text.slice(from, from + 400).split(mark).map((part, i) => (i % 2 ? el("mark", "", part) : part));
  const node = press("hit", "", () => goTo(m.id, marks), faceOf(m), el("span", "", el("span", "who", el("b", "", m.sender === "owner" ? t("You", "나") : m.sender),
    el("time", "", (dayKey(m.at) === dayKey(Date.now()) ? "" : dayOf(m.at) + " ") + timeOf(m.at))), el("span", "words", from > 0 && "… ", ...parts)));
  const small = m.pictures.find((p) => p.copy)?.small;
  if (small) {
    const img = new Image();
    img.src = "/picture/" + small;
    img.alt = "";
    node.append(img);
  }
  node.id = "hit-" + m.id;
  return node;
}

/* Keys: the arrows go through what was found while the cursor stays in the field */
let at = -1, timer;
function aim() {
  const all = [...$("hits-in").querySelectorAll(".hit")];
  all.forEach((node, i) => node.classList.toggle("on", i === at));
  if (at < 0) return $("query").removeAttribute("aria-activedescendant");
  $("query").setAttribute("aria-activedescendant", all[at].id);
  all[at].scrollIntoView({ block: "nearest" });
}
$("query").oninput = () => {
  clearTimeout(timer);
  timer = setTimeout(find, 120);
};
$("query").onkeydown = (e) => {
  const all = $("hits-in").querySelectorAll(".hit");
  if (e.isComposing || e.keyCode === 229 || !all.length) return;
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    at = Math.min(all.length - 1, Math.max(0, at + (e.key === "ArrowDown" ? 1 : -1)));
    aim();
  } else if (e.key === "Enter") {
    // On the phone that only puts the keyboard away, which hides half of what was found.
    if (onPhone) $("query").blur(); else all[Math.max(0, at)].click();
  }
};
if (onPhone) $("hits").addEventListener("touchmove", () => $("query").blur(), { passive: true });
// On the phone it empties the field: the menu leads elsewhere.
$("find-close").onclick = () => {
  if (!onPhone) return closeOver();
  $("query").value = "";
  $("query").focus();
  find();
};
