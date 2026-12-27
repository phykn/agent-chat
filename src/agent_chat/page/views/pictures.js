// Pictures: rows of them in the log, all of them on the wall, one of them large; and those that links lead to.
import { $, ask, calm, copyText, dayKey, dayOf, el, icon, ms, onPhone, press, ring, t, tell, timeOf } from "../shared/base.js";
import { chat, on, setting } from "../shared/chat.js";
import { goAside, resized } from "./log.js";
import { fetched } from "./search.js";
import { firstSentence, nameOf, plain } from "../shared/text.js";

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

// Those that did not come, as there was no connection. They are asked for again once there is one.
const missing = new Set();
on("line", (isUp) => {
  if (!isUp) return;
  for (const img of missing) img.src = img.src;
  missing.clear();
});
// high: how high its row is, in points. list: what the arrows in the large view lead through.
function tile(p, high, list, more) {
  const a = shapeOf(p), anew = () => node.replaceWith(tile(p, high, list, more));
  const node = press("pic", "", () => (p.copy ? show(list(), (x) => x.id === p.id && x.n === p.n, node) : fetchPicture(p, node, anew)));
  node.style.setProperty("--a", a);
  node.ariaLabel = t("Picture: ", "그림: ") + (firstSentence(p.asked) || nameOf(p));
  if (p.copy) {
    const img = new Image();
    // The small copy is 640 on its longer side. A point of the screen is two of it, on a phone up to four.
    img.src = fileOf(high * Math.max(1, a) * Math.max(2, devicePixelRatio) > 760 ? p.copy : p.small);
    img.alt = "";
    img.decoding = "async";
    img.loading = "lazy";
    img.draggable = false;
    img.onerror = async () => {
      const { status } = await fetch(img.src).catch(() => ({}));
      if (status !== 404) return missing.add(img);
      // The copy is gone: pressed, it is made anew.
      p.copy = null;
      anew();
    };
    node.append(img);
  } else {
    node.classList.add("closed");
    // Of one that has just come the copy is on its way. Only if it takes long does this say what it is.
    node.classList.toggle("soon", Date.now() - ms(p.at) < 1e4);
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
    t("They show here once you are connected.", "다시 이어지면 여기에 보여요."), loadWall, () => mine === round && !wall.length);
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

/* One picture, large. On the phone those before and after it stand beside it, and all of them follow the finger. */
let film = [], at = 0, from = null, back = null;
const viewer = $("viewer"), EASE = "cubic-bezier(.2,.8,.2,1)";
const made = new Map(); // picture -> its node, as long as the view is open: nothing flashes on the way to the next one
export const isLarge = () => !viewer.hidden;
export function show(list, which, tileNode) {
  // What came several times is one picture here.
  const one = list.find(which);
  film = list.filter((p, i) => p.copy && (p === one || p.copy !== one?.copy && list.findIndex((x) => x.copy === p.copy) === i));
  at = film.indexOf(one);
  if (at < 0) return;
  from = tileNode || null;
  back = document.activeElement;
  viewer.hidden = false;
  $("app").inert = $("fold").inert = true;
  tell({ sheet: true, shade: "large" });
  viewer.replaceChildren(el("div", "top", press("round close", t("Close (Esc)", "닫기 (Esc)"), hide, icon("x"))),
    el("div", "stage", press("round prev", t("Previous (←)", "이전 (←)"), () => step(-1), icon("left")), press("round next", t("Next (→)", "다음 (→)"), () => step(1), icon("right"))),
    el("div", "foot"), el("div", "film"));
  draw();
  viewer.focus();
  if (calm.matches) return;
  viewer.animate([{ backgroundColor: "transparent" }, {}], 200);
  for (const node of viewer.querySelectorAll(".top, .foot, .film")) node.animate([{ opacity: 0 }, {}], 200);
  if (from) fly(from.getBoundingClientRect());
}
// Out of its place in the chat, or from where it is now back there.
function fly(a, away) {
  const img = viewer.querySelector(".now"), { transform, translate } = getComputedStyle(img);
  viewer.classList.add("held");
  img.style.transform = img.style.translate = "none";
  const b = img.getBoundingClientRect();
  img.style.transform = img.style.translate = "";
  if (!away) viewer.classList.remove("held");
  if (!b.width || !a.width) return null;
  const there = { transform: `translate(${a.x + a.width / 2 - b.x - b.width / 2}px, ${a.y + a.height / 2 - b.y - b.height / 2}px) scale(${a.width / b.width})`, translate: "none" };
  return away ? img.animate([{ transform, translate }, { ...there, opacity: 0.3 }], { duration: 180, easing: EASE, fill: "forwards" }) : img.animate([there, { transform: "none", translate: "none" }], { duration: 300, easing: EASE });
}
export async function hide() {
  if (viewer.hidden) return;
  tell({ shade: "" });
  if (!calm.matches) {
    viewer.classList.add("going");
    const goes = from?.isConnected && fly(from.getBoundingClientRect(), true) || viewer.querySelector(".now").animate([{}, { opacity: 0 }], { duration: 140, fill: "forwards" });
    viewer.animate([{}, { backgroundColor: "transparent" }], { duration: 180, fill: "forwards" });
    await Promise.race([goes.finished, new Promise((done) => setTimeout(done, 300))]);
  }
  viewer.hidden = true;
  viewer.replaceChildren();
  viewer.getAnimations().forEach((one) => one.cancel());
  viewer.className = viewer.style.backgroundColor = "";
  made.clear();
  $("app").inert = $("fold").inert = false;
  tell({ sheet: false });
  (back?.isConnected ? back : $(onPhone ? "log" : "text")).focus({ preventScroll: true });
}
/* Fingers on it: two make it larger, and one then moves it; two quick taps do the same, or undo it. As long as all of it shows, one
   finger draws it to the side, to the next one, or down, back to the chat. */
let near = { by: 1, x: 0, y: 0 }, touch = null, tapped = null;
// Makes it so many times as large and keeps the point (x, y) of the screen where it is, or moves it there from another.
function zoomTo(by, { x, y }, from = { x, y }, was = near) {
  const img = viewer.querySelector(".now"), box = img.parentNode.getBoundingClientRect();
  by = Math.min(6, Math.max(1, by));
  const middle = [box.x + box.width / 2, box.y + box.height / 2], times = by / was.by;
  // No edge of it comes further in than the edge of the screen.
  const within = (at, size, room) => Math.max(-1, Math.min(1, at / (Math.max(0, size * by - room) / 2 || Infinity))) * Math.max(0, size * by - room) / 2;
  near = { by, x: within(x - middle[0] - (from.x - middle[0] - was.x) * times, img.offsetWidth, box.width), y: within(y - middle[1] - (from.y - middle[1] - was.y) * times, img.offsetHeight, box.height) };
  img.style.transform = by > 1 ? `translate(${near.x}px, ${near.y}px) scale(${by})` : "";
  // It gets all of the screen, and only the way out stays over it.
  viewer.classList.toggle("near", by > 1);
}
// Where a finger has drawn it to while all of it shows. On the way down the chat shines through.
function shift(x, y) {
  viewer.style.setProperty("--x", x + "px");
  viewer.style.setProperty("--y", y + "px");
  viewer.classList.toggle("going", y > 0);
  viewer.style.backgroundColor = y > 0 ? `rgb(22 22 24 / ${Math.max(0.4, 1 - y / 500)})` : "";
}
const fingers = (e) => {
  const [a, b = a] = e.touches;
  return { count: e.touches.length, x: (a.clientX + b.clientX) / 2, y: (a.clientY + b.clientY) / 2, apart: Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY) };
};
viewer.addEventListener("touchstart", (e) => {
  if (touch?.way) shift(0, 0);
  touch = e.target.closest(".film, button") ? null : { ...fingers(e), at: e.timeStamp, was: near, moved: touch?.moved || e.touches.length > 1 };
}, { passive: true });
viewer.addEventListener("touchmove", (e) => {
  if (!touch) return;
  const now = fingers(e), x = now.x - touch.x, y = now.y - touch.y;
  viewer.classList.add("held");
  if (touch.count > 1 || near.by > 1) {
    touch.moved = true;
    return zoomTo(touch.was.by * (touch.count > 1 ? now.apart / touch.apart : 1), now, touch, touch.was);
  }
  if (!touch.way && Math.hypot(x, y) > 10) touch.way = Math.abs(x) > Math.abs(y) ? "aside" : y > 0 ? "down" : "up";
  // At the end of the film it gives way only a little.
  if (touch.way === "aside") shift(film[at - Math.sign(x)] ? x : x / 3, 0);
  if (touch.way === "down") shift(x, Math.max(0, y));
}, { passive: true });
viewer.addEventListener("touchend", (e) => {
  if (!touch) return;
  // One of two fingers is still there and moves it on.
  if (e.touches.length) return void (touch = { ...fingers(e), at: e.timeStamp, was: near, moved: true });
  const { clientX, clientY } = e.changedTouches[0], x = clientX - touch.x, y = clientY - touch.y, { moved, way, at: began } = touch, isQuick = e.timeStamp - began < 250;
  touch = null;
  viewer.classList.remove("held");
  if (moved) return;
  if (way === "aside" && Math.abs(x) > (isQuick ? 25 : 60) && film[at - Math.sign(x)]) return step(-Math.sign(x));
  if (way === "down" && y > (isQuick ? 40 : 90)) return hide();
  shift(0, 0);
  if (way) return;
  const isSecond = tapped && e.timeStamp - tapped.at < 300 && Math.hypot(clientX - tapped.x, clientY - tapped.y) < 30;
  tapped = isSecond ? null : { at: e.timeStamp, x: clientX, y: clientY };
  if (isSecond) zoomTo(near.by > 1 ? 1 : 2.5, { x: clientX, y: clientY });
}, { passive: true });
viewer.addEventListener("touchcancel", () => {
  touch = null;
  viewer.classList.remove("held");
  shift(0, 0);
});
export function step(by) {
  if (!film[at + by]) return;
  at += by;
  from = null;
  draw();
  // An arrow that has nowhere to lead any more loses the focus.
  if (!viewer.contains(document.activeElement) || document.activeElement.disabled) viewer.focus({ preventScroll: true });
}
function imageOf(p) {
  if (made.has(p)) return made.get(p);
  const img = new Image();
  img.src = fileOf(p.copy);
  img.alt = firstSentence(p.asked) || nameOf(p);
  img.decoding = "sync"; // or the page is empty for a moment, though the chat shows it already
  // Its place is known before the file is there, and until then the small copy shows.
  img.style.setProperty("--a", shapeOf(p));
  img.style.setProperty("--w", p.width + "px");
  if (!img.complete) img.style.backgroundImage = `url(${fileOf(p.small)})`;
  img.onload = () => (img.style.backgroundImage = "");
  made.set(p, img);
  return img;
}
function draw() {
  const p = film[at], stage = viewer.querySelector(".stage"), beside = [at - 1, at, at + 1].filter((i) => film[i]), shown = onPhone ? beside : [at];
  near = { by: 1, x: 0, y: 0 };
  viewer.classList.remove("near");
  shift(0, 0);
  const all = beside.map((i) => imageOf(film[i])); // the next ones are fetched in advance
  for (const old of stage.querySelectorAll("img")) if (!all.includes(old) || !onPhone) old.remove();
  beside.forEach((i, n) => {
    all[n].style.transform = "";
    all[n].style.setProperty("--at", i - at);
    all[n].classList.toggle("now", i === at);
    all[n].ariaHidden = i === at ? null : "true";
    if (shown.includes(i) && !all[n].isConnected) stage.append(all[n]);
  });
  const [prev, next] = stage.querySelectorAll("button");
  prev.disabled = !at;
  next.disabled = at === film.length - 1;
  const say = (button, words) => {
    const was = button.textContent;
    button.textContent = words;
    setTimeout(() => (button.textContent = was), 1500);
  };
  const problem = el("span", "problem");
  const finder = !onPhone && press("btn", "", () => ask("/api/picture", { id: p.id, n: p.n, do: "show" }).catch((e) => (problem.textContent = e.message)), t("Show in Finder", "Finder에서 보기"));
  // Outside this app it has the name that it has in the chat.
  const file = { picture: p.copy, type: "image/" + p.copy.split(".").pop().replace("jpg", "jpeg"), name: nameOf(p).replace(/\.\w+$/, "") };
  const share = onPhone && press("btn", "", () => tell({ ...file, share: true }), t("Share", "공유"));
  const save = onPhone && press("btn", "", () => tell({ ...file, save: true }), t("Save", "저장"));
  const copy = !onPhone && press("btn", "", async () => {
    try {
      await copyPicture(imageOf(p));
      say(copy, t("Copied", "복사됨"));
    } catch {
      copyText(p.path);
      say(copy, t("Path copied", "경로 복사됨"));
    }
  }, t("Copy", "복사"));
  const there = press("btn", "", async () => {
    from = null;
    await hide();
    goAside(p.id);
  }, t("Show in Chat", "대화에서 보기"));
  const small = viewer.querySelector(".film"), thumbs = [];
  for (let i = Math.max(0, at - 24); i <= Math.min(film.length - 1, at + 24); i++) {
    const thumb = new Image(), button = press("", "", () => step(i - at), thumb);
    thumb.src = fileOf(film[i].small);
    thumb.alt = "";
    thumb.decoding = "sync";
    button.tabIndex = -1;
    button.ariaLabel = nameOf(film[i]);
    button.style.setProperty("--a", shapeOf(film[i]));
    if (i === at) button.setAttribute("aria-current", "true");
    thumbs.push(button);
  }
  small.replaceChildren(...thumbs);
  viewer.ariaLabel = nameOf(p);
  viewer.querySelector(".foot").replaceChildren(el("div", "cap", el("p", "", firstSentence(p.asked) || nameOf(p)),
    el("div", "meta", el("span", "", p.sender), el("span", "", `${dayOf(p.at)} ${timeOf(p.at)}`), firstSentence(p.asked) && el("span", "", nameOf(p)), problem)), el("div", "do", ...[there, finder, save, share, copy].filter(Boolean)));
  // The one that is shown stands in the middle.
  const now = small.querySelector("[aria-current]");
  small.style.transform = `translateX(${small.offsetWidth / 2 - (now.offsetLeft - small.offsetLeft) - now.offsetWidth / 2}px)`;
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
