// What opens over the chat: all of its pictures, and what is found in it.
import { $, ask, dayKey, dayOf, el, press, t, timeOf } from "./base.js";
import { chat } from "./chat.js";
import { drawList, faceOf } from "./list.js";
import { goTo, isForOwner, lookAgain } from "./log.js";
import { itemsOf, openWall, rows } from "./pictures.js";
import { plain } from "./text.js";

export const isOver = () => !$("wall").hidden || !$("hits").hidden;
function cover() {
  $("log").inert = $("dock").hidden = isOver();
  $("find").hidden = $("hits").hidden;
  $("open-find").hidden = $("open-pictures").hidden = !$("hits").hidden;
  $("open-pictures").ariaPressed = String(!$("wall").hidden);
  drawList();
  lookAgain();
}
export function closeOver() {
  if (!isOver()) return false;
  $("wall").hidden = $("hits").hidden = true;
  round++;
  cover();
  $("text").focus();
  return true;
}
export function openPictures() {
  if (!$("wall").hidden) return closeOver();
  $("hits").hidden = true;
  openWall();
  cover();
}
export function openFind() {
  $("wall").hidden = true;
  if ($("hits").hidden) {
    $("hits").hidden = false;
    cover();
    find();
  }
  $("query").focus();
  $("query").select();
}

let round = 0; // only the answer to the latest question counts
async function find() {
  const text = $("query").value.trim(), mine = ++round;
  if (!text) return draw([], itemsOf(chat.messages).reverse());
  let said;
  try { said = await ask("/api/search?text=" + encodeURIComponent(text)); } catch (e) {
    if (mine === round) $("hits-in").replaceChildren(el("p", "none", e.message));
    return;
  }
  if (mine !== round) return;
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
  const marks = text && new RegExp(`(${text.split(/\s+/).map((word) => word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "gi");
  for (const [name, list] of [[t("With you", "나와 나눈 글"), found.filter(isMine)], [t("Between your AIs", "AI끼리 나눈 글"), found.filter((m) => !isMine(m))]]) {
    if (!list.length) continue;
    out.push(el("h2", "", name), ...list.slice(0, 12).map((m) => hit(m, marks)));
    if (list.length > 12) {
      const rest = () => [...list.slice(12).map((m) => hit(m, marks)), list.length >= most && el("p", "rest", t(`Only the latest ${most}. Another word finds older ones.`, `최근 ${most}개만 보여요. 낱말을 더 쓰면 오래된 글도 찾아요.`))];
      const more = press("more", "", () => more.replaceWith(...rest().filter(Boolean)), t(`${list.length - 12} more`, `${list.length - 12}개 더 보기`));
      out.push(more);
    }
  }
  if (!out.length) out.push(el("p", "none", text ? t(`Nothing found for “${text}”`, `“${text}”에 맞는 글이 없어요`) : t("Finds words, names and pictures in the whole chat.", "모든 대화에서 글, 이름, 그림을 찾아요.")));
  box.replaceChildren(...out);
  $("hits").scrollTop = 0;
  at = -1;
  aim();
}
function hit(m, marks) {
  const text = plain(m), found = text.search(marks);
  // From a little before the first word that was found.
  const from = found > 60 ? text.lastIndexOf(" ", found - 24) + 1 : 0;
  const parts = text.slice(from, from + 400).split(marks).map((part, i) => (i % 2 ? el("mark", "", part) : part));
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
  } else if (e.key === "Enter") all[Math.max(0, at)].click();
};
