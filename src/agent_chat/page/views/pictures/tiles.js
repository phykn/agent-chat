// Pictures in a message: rows of them, and those that links lead to.
import { ask, el, icon, ms, press, ring, t } from "../../shared/base.js";
import { chat, on, setting } from "../../shared/chat.js";
import { firstSentence, nameOf, plain } from "../../shared/text.js";
import { resized } from "../log/log.js";
import { show } from "./viewer.js";

// Every picture with where it comes from. asked: the text of what it was made for, or else of its own message. Muse draws what
// the owner asked for; a session tells the owner itself what it shows.
export function itemsOf(messages) {
  return messages.flatMap((m) => (m.pictures || []).map((p) => ({ ...p, id: m.id, sender: m.sender, at: m.at, get asked() {
    const about = chat.byId.get(m.about);
    return about && about.sender !== m.sender && (about.sender !== "owner" || m.sender === "muse") ? plain(about) : plain(m);
  } })));
}
export const fileOf = (name) => "/picture/" + name;
export const shapeOf = (p) => (p.width && p.height ? p.width / p.height : 1);

// Those that did not come, as there was no connection. They are asked for again once there is one.
const missing = new Set();
on("line", (isUp) => {
  if (!isUp) return;
  for (const img of missing) img.src = img.src;
  missing.clear();
});
// high: how high its row is, in points. list: what the arrows in the large view lead through.
export function tile(p, high, list, more) {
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
