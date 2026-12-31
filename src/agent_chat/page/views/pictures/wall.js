// All pictures of the chat.
import { $, ask, dayKey, dayOf, el, t } from "../../shared/base.js";
import { chat, on } from "../../shared/chat.js";
import { plain } from "../../shared/text.js";
import { itemsOf, shapeOf, tile } from "./tiles.js";
import { fetched } from "../search.js";

/* The wall: rows that fill the width, each picture whole */
let wall = [], more = false, before = null; // before: down to where the hub has told of them; null: not at all yet
let round = 0, loading = false; // only what was asked for since the wall was opened counts
// The latest first. The same picture stands there once, at its latest day, and each version of a file by itself.
function gather(pictures) {
  const keyOf = (p) => p.copy || p.path, seen = new Set();
  wall = [...wall.filter((p) => !pictures.some((x) => x.id === p.id && x.n === p.n)), ...pictures].sort((a, b) => b.id - a.id || a.n - b.n)
    .filter((p) => !seen.has(keyOf(p)) && seen.add(keyOf(p)));
  drawWall();
}
export function openWall() {
  wall = [];
  more = loading = false;
  before = null;
  round++;
  $("wall").scrollTop = 0;
  $("wall-in").replaceChildren();
  // Those of the messages that are here already show at once.
  gather(itemsOf(chat.messages));
  loadWall();
}
async function loadWall() {
  if (loading) return;
  loading = true;
  const mine = round, said = await fetched(ask("/api/pictures" + (before ? "?before=" + before : "")), $("wall-in"), t("Getting the pictures…", "그림을 가져오고 있어요…"),
    t("You'll see them here once you're connected again.", "다시 연결되면 여기에 보여요."), loadWall, () => mine === round && !wall.length);
  if (mine !== round) return;
  loading = false;
  if (!said) return;
  before = said.pictures.at(-1)?.id || 1;
  more = said.more;
  gather(said.pictures.map((p) => ({ ...p, asked: plain({ sender: p.sender, text: p.asked, to: ["-"], pictures: [] }) })));
}
// A message's pictures have come or changed.
export function hang(m) {
  if (!$("wall").hidden) gather(itemsOf([m]));
}
on("current", () => {
  if ($("wall").hidden) return;
  gather(itemsOf(chat.messages));
  if (!before) loadWall();
});
on("clear", () => $("wall").hidden || openWall());
export function drawWall() {
  if ($("wall").hidden || !wall.length && !before) return;
  const box = $("wall-in"), days = new Map(); // not Map.groupBy, which came with macOS 14.4
  // The rows that are there already stay, or all pictures would flicker when more come.
  const had = new Map([...box.children].map((node) => [node.dataset.look, node]));
  const once = (look, make) => {
    const node = had.get(look) || make();
    node.dataset.look = look;
    return node;
  };
  for (const p of wall) days.set(dayKey(p.at), days.get(dayKey(p.at)) || []).get(dayKey(p.at)).push(p);
  const out = [...days.values()].flatMap((list) => {
    const day = dayOf(list[0].at);
    return [once(day, () => el("h2", "", day)), ...rows(list, box.clientWidth, innerWidth > 760 ? 190 : 130, () => wall, once)];
  });
  if (!wall.length) out.push(el("p", "none", t("Pictures that your AIs send gather here.", "AI가 보낸 그림이 여기에 모여요.")));
  for (const node of [...box.children]) if (!out.includes(node)) node.remove();
  let at = box.firstChild;
  for (const node of out) if (node === at) at = at.nextSibling; else box.insertBefore(node, at);
}
// Rows that fill the width, each picture whole; the last one is not stretched. all: what the arrows in the large view lead through.
// once: makes a row, or has it already.
export function rows(items, width, high, all, once = (look, make) => make()) {
  const out = [];
  let row = [], sum = 0;
  const put = (full) => {
    if (!row.length) return;
    out.push(once(JSON.stringify([full, high, row.map((p) => [p.id, p.n, p.copy, shapeOf(p)])]), () => {
      const line = el("div", "pics", ...row.map((p) => tile(p, high, all)));
      line.style.setProperty("--sum", sum);
      line.style.setProperty("--h", full ? "2000px" : high + "px");
      return line;
    }));
    row = [], sum = 0;
  };
  for (const p of items) {
    row.push(p);
    sum += shapeOf(p);
    if (sum * high + 6 * (row.length - 1) >= width) put(true);
  }
  put(false);
  return out;
}
$("wall").addEventListener("scroll", () => {
  const { scrollHeight, scrollTop, clientHeight } = $("wall");
  if (more && scrollHeight - scrollTop - clientHeight < 2 * clientHeight) loadWall();
}, { passive: true });
