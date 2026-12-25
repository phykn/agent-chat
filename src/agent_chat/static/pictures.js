// Pictures: rows of them in the log, all of them on the wall, one of them large; and those that links lead to.
import { $, ask, calm, copyText, dayKey, dayOf, el, icon, press, ring, t, tell, timeOf } from "./base.js";
import { chat, setting } from "./chat.js";
import { goTo, resized } from "./log.js";
import { firstSentence, nameOf, plain } from "./text.js";

// Every picture with where it comes from. asked: the text of what it was made for, or else of its own message. Muse draws what
// the owner asked for; a session tells the owner itself what it shows.
export function itemsOf(messages) {
  return messages.flatMap((m) => (m.pictures || []).map((p) => ({ ...p, id: m.id, sender: m.sender, at: m.at, get asked() {
    const about = chat.byId.get(m.about);
    return about && about.sender !== m.sender && (about.sender !== "owner" || m.sender === "muse") ? plain(about) : plain(m);
  } })));
}
const fileOf = (name) => "/picture/" + name;
const shapeOf = (p) => (p.width && p.height ? p.width / p.height : 1);

// high: how high its row is, in points. list: what the arrows in the large view lead through.
function tile(p, high, list, more) {
  const a = shapeOf(p), anew = () => node.replaceWith(tile(p, high, list, more));
  const node = press("pic", "", () => (p.copy ? show(list(), (x) => x.id === p.id && x.n === p.n, node) : fetchPicture(p, node, anew)));
  node.style.setProperty("--a", a);
  node.ariaLabel = t("Picture: ", "그림: ") + (firstSentence(p.asked) || nameOf(p));
  if (p.copy) {
    const img = new Image();
    // The small copy is 640 on its longer side, and a point of the screen is two of it.
    img.src = fileOf(high * Math.max(1, a) * 2 > 760 ? p.copy : p.small);
    img.alt = "";
    img.decoding = "async";
    img.loading = "lazy";
    img.draggable = false;
    // The copy is gone: pressed, it is made anew.
    img.onerror = () => {
      p.copy = null;
      anew();
    };
    node.append(img);
  } else {
    node.classList.add("closed");
    node.append(icon("photo"), el("span", "", nameOf(p)));
    node.title = t("Show this picture. macOS may ask whether Agent Chat may look there.", "이 그림 보기. Agent Chat이 이 폴더를 봐도 되는지 macOS가 물을 수 있어요.");
  }
  if (more) {
    node.append(el("span", "plus", "+" + more));
    node.ariaLabel += t(`, and ${more} before`, `, 앞에 ${more}장 더`);
  }
  return node;
}
// Not copied yet, since macOS asks the owner before the app looks there.
async function fetchPicture(p, node, anew) {
  node.disabled = true;
  try {
    Object.assign(p, await ask("/api/picture", { id: p.id, n: p.n, do: "copy" }, 90));
    anew();
  } catch (e) {
    node.lastChild.textContent = e.message;
    node.classList.add("failed");
    node.disabled = false;
  }
}

// One row, all of one height, each in its own shape; no script measures anything. most: how wide the row may be, in heights:
// the newest that fit are shown, the oldest of them first, and how many came before stands on it. A file that came twice
// counts once. frame: the shape of a picture that is being made.
export function strip(items, { high, most = Infinity, frame }) {
  const latest = new Map();
  for (const p of items) latest.delete(p.path), latest.set(p.path, p);
  const list = [...latest.values()];
  let from = list.length, sum = frame || 0;
  while (from && (sum + shapeOf(list[from - 1]) <= most || from === list.length && !frame)) sum += shapeOf(list[--from]);
  // "+1" would take the room of the picture itself.
  if (from === 1) sum += shapeOf(list[--from]);
  if (!list.length && !frame) return null;
  const row = el("div", "pics"), log = () => itemsOf(chat.messages);
  row.style.setProperty("--sum", sum);
  row.style.setProperty("--h", high + "px");
  row.append(...list.slice(from).map((p, i) => tile(p, high, log, !i && from)));
  if (frame) {
    const node = el("div", "pic frame", ring("turn"));
    node.style.setProperty("--a", frame);
    row.append(node);
  }
  return row;
}

/* Pictures on the web. Loading one tells its site that this chat was read, so the owner says once for each site that it may. */
// Only public https addresses, so that no message makes the Mac call devices on its own network.
function hostOf(url) {
  try {
    const { protocol, hostname: host } = new URL(url);
    return protocol === "https:" && host.includes(".") && !host.includes(":") && !/^[\d.]+$|(^|\.)(localhost|local|internal|lan|home\.arpa|ts\.net)$/i.test(host) ? host : "";
  } catch { return ""; }
}
export function remote(urls) {
  const found = [...new Set(urls)].filter(hostOf).slice(0, 4), hosts = [...new Set(found.map(hostOf))];
  if (!found.length) return null;
  const box = el("div", "remote");
  const load = (host) => {
    for (const url of found.filter((url) => hostOf(url) === host)) {
      const img = new Image(), a = el("a", "", img);
      img.alt = t("Picture from ", "그림: ") + host;
      img.referrerPolicy = "no-referrer";
      a.href = a.title = url;
      a.target = "_blank";
      a.rel = "noreferrer";
      img.onload = () => resized(() => box.append(a));
      img.src = url;
    }
  };
  for (const host of hosts) {
    if (chat.settings.sites?.includes(host)) load(host);
    else {
      const button = press("btn", "", () => {
        button.remove();
        load(host);
        setting({ site: host }).catch(() => {});
      }, t(`Show pictures from ${host}`, `${host}의 그림 보기`));
      box.append(button);
    }
  }
  return box;
}

/* The wall: rows that fill the width, each picture whole */
let wall = [], more = false, before = null;
export async function openWall() {
  wall = [];
  before = null;
  $("wall").hidden = false;
  $("wall").scrollTop = 0;
  $("wall-in").replaceChildren();
  await loadWall();
}
let loading = false;
async function loadWall() {
  if (loading) return;
  loading = true;
  try {
    const said = await ask("/api/pictures" + (before ? "?before=" + before : ""));
    const seen = new Set(wall.map((p) => p.copy || p.path));
    for (const p of said.pictures) {
      // The same picture stands there once, at its latest day, and each version of a file by itself.
      const key = p.copy || p.path;
      if (!seen.has(key)) seen.add(key), wall.push({ ...p, asked: plain({ sender: p.sender, text: p.asked, to: ["-"], pictures: [] }) });
    }
    before = said.pictures.at(-1)?.id;
    more = said.more;
    drawWall();
  } catch (e) { $("wall-in").replaceChildren(el("p", "none", e.message)); }
  loading = false;
}
// A message's pictures have come or changed.
export function hang(m) {
  if ($("wall").hidden) return;
  for (const p of itemsOf([m])) {
    const had = wall.find((x) => x.id === p.id && x.n === p.n), key = p.copy || p.path;
    if (had) Object.assign(had, { copy: p.copy, small: p.small, width: p.width, height: p.height });
    else if (!wall.length || p.id > wall[0].id) wall = [p, ...wall.filter((x) => (x.copy || x.path) !== key)];
  }
  drawWall();
}
export function drawWall() {
  if ($("wall").hidden) return;
  const days = new Map(), out = []; // not Map.groupBy, which came with macOS 14.4
  for (const p of wall) days.set(dayKey(p.at), days.get(dayKey(p.at)) || []).get(dayKey(p.at)).push(p);
  for (const list of days.values()) out.push(el("h2", "", dayOf(list[0].at)), ...rows(list, $("wall-in").clientWidth, innerWidth > 760 ? 190 : 130, () => wall));
  if (!wall.length) out.push(el("p", "none", t("Pictures that your AIs send gather here.", "AI가 보낸 그림이 여기에 모여요.")));
  $("wall-in").replaceChildren(...out);
}
// Rows that fill the width, each picture whole; the last one is not stretched. all: what the arrows in the large view lead through.
export function rows(items, width, high, all) {
  const out = [];
  let row = [], sum = 0;
  const put = (full) => {
    if (!row.length) return;
    const line = el("div", "pics", ...row.map((p) => tile(p, high, all)));
    line.style.setProperty("--sum", sum);
    line.style.setProperty("--h", full ? "2000px" : high + "px");
    out.push(line);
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

/* One picture, large */
let film = [], at = 0, from = null, back = null;
const viewer = $("viewer");
export const isLarge = () => !viewer.hidden;
export function show(list, which, tileNode) {
  film = list.filter((p) => p.copy);
  at = film.findIndex(which);
  if (at < 0) return;
  from = tileNode || null;
  back = document.activeElement;
  viewer.hidden = false;
  $("app").inert = $("fold").inert = true;
  tell({ sheet: true });
  draw();
  viewer.focus();
  if (from && !calm.matches) fly(from.getBoundingClientRect());
}
function fly(a, away) {
  const img = viewer.querySelector(".stage img"), b = img.getBoundingClientRect();
  if (!b.width || !a.width) return null;
  const there = { transform: `translate(${a.x + a.width / 2 - b.x - b.width / 2}px, ${a.y + a.height / 2 - b.y - b.height / 2}px) scale(${a.width / b.width})` };
  return img.animate(away ? [{ transform: "none" }, { ...there, opacity: 0.3 }] : [there, { transform: "none" }], { duration: away ? 180 : 300, easing: "cubic-bezier(.2,.8,.2,1)" });
}
export async function hide() {
  if (viewer.hidden) return;
  if (from?.isConnected && !calm.matches) await Promise.race([fly(from.getBoundingClientRect(), true)?.finished, new Promise((done) => setTimeout(done, 300))]);
  viewer.hidden = true;
  viewer.replaceChildren();
  $("app").inert = $("fold").inert = false;
  tell({ sheet: false });
  (back?.isConnected ? back : $("text")).focus({ preventScroll: true });
}
export function step(by) {
  if (!film[at + by]) return;
  at += by;
  from = null;
  // The arrow that was pressed keeps the focus.
  const name = document.activeElement.className.split(" ").at(-1);
  draw();
  (name && viewer.querySelector(`button.${name}:enabled`) || viewer).focus({ preventScroll: true });
}
function draw() {
  const p = film[at], img = new Image();
  img.src = fileOf(p.copy);
  img.alt = p.asked || nameOf(p);
  // Its place is known before the file is there.
  img.style.setProperty("--a", shapeOf(p));
  img.style.setProperty("--w", p.width + "px");
  const say = (button, words) => {
    const was = button.textContent;
    button.textContent = words;
    setTimeout(() => (button.textContent = was), 1500);
  };
  const problem = el("span", "problem");
  const finder = press("btn", "", () => ask("/api/picture", { id: p.id, n: p.n, do: "show" }).catch((e) => (problem.textContent = e.message)), t("Show in Finder", "Finder에서 보기"));
  const copy = press("btn", "", async () => {
    try {
      await copyPicture(img);
      say(copy, t("Copied", "복사됨"));
    } catch {
      copyText(p.path);
      say(copy, t("Path copied", "경로 복사됨"));
    }
  }, t("Copy", "복사"));
  const there = press("btn", "", async () => {
    from = null;
    await hide();
    goTo(p.id);
  }, t("Show in Chat", "대화에서 보기"));
  const prev = press("round prev", t("Previous (←)", "이전 (←)"), () => step(-1), icon("left")), next = press("round next", t("Next (→)", "다음 (→)"), () => step(1), icon("right"));
  prev.disabled = !at;
  next.disabled = at === film.length - 1;
  const small = el("div", "film");
  for (let i = Math.max(0, at - 24); i <= Math.min(film.length - 1, at + 24); i++) {
    const thumb = new Image(), button = press("", "", () => step(i - at), thumb);
    thumb.src = fileOf(film[i].small);
    thumb.alt = "";
    button.tabIndex = -1;
    button.ariaLabel = nameOf(film[i]);
    button.style.setProperty("--a", shapeOf(film[i]));
    if (i === at) button.setAttribute("aria-current", "true");
    small.append(button);
  }
  viewer.ariaLabel = nameOf(p);
  viewer.replaceChildren(el("div", "top", press("round close", t("Close (Esc)", "닫기 (Esc)"), hide, icon("x"))), el("div", "stage", prev, img, next),
    el("div", "foot", el("div", "cap", el("p", "", firstSentence(p.asked) || nameOf(p)),
      el("div", "meta", el("span", "", p.sender), el("span", "", `${dayOf(p.at)} ${timeOf(p.at)}`), el("span", "", nameOf(p)), problem)), el("div", "do", there, finder, copy)), small);
  // The one that is shown stands in the middle.
  const now = small.querySelector("[aria-current]");
  small.style.transform = `translateX(${small.offsetWidth / 2 - (now.offsetLeft - small.offsetLeft) - now.offsetWidth / 2}px)`;
  for (const by of [1, -1]) if (film[at + by]) new Image().src = fileOf(film[at + by].copy);
}
// As a PNG, since that is what every program takes.
function copyPicture(img) {
  const file = (async () => {
    await img.decode();
    const canvas = el("canvas");
    canvas.width = img.naturalWidth;
    canvas.height = img.naturalHeight;
    canvas.getContext("2d").drawImage(img, 0, 0);
    return new Promise((done, fail) => canvas.toBlob((blob) => (blob ? done(blob) : fail()), "image/png"));
  })();
  return navigator.clipboard.write([new ClipboardItem({ "image/png": file })]);
}
viewer.onclick = (e) => { if (e.target === viewer || e.target.classList.contains("stage")) hide(); };
