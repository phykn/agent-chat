// Draws the log and scrolls it. Only the blocks around what is being read exist as nodes, each is kept by its key and drawn anew
// only if it changed.
import { $, calm, el, onPhone, t } from "../../shared/base.js";
import { chat, older, on, setView } from "../../shared/chat.js";
import { blocks, firstWhole, holds, idOf, inView, markNew, newOnes, receipts } from "./blocks.js";
import { showWords } from "./found.js";
import { item, KINDS, PAGE, unfolded, whole } from "./items.js";
import { isInView, nodeOf, sight, toTheEnd } from "./sight.js";
import { closeOver, isOver, wayBack } from "../search.js";

/* Drawing */
const STEP = 24, MOST = 160;
export const log = $("log"), flow = $("flow");
// Where the log begins, below the bar.
export const edge = () => log.getBoundingClientRect().top;
export const nodes = new Map(); // key -> { node, sig }
export let first = null, last = null; // the messages at the ends of what is drawn; null: the latest STEP blocks, the end
export let follow = true; // the end stays in view
let fresh = null; // the message that has just come, or was sent
let aimed; // the one that the box answers
export let all = []; // the blocks of all loaded messages

export function draw() {
  follows();
  all = blocks();
  const whole = firstWhole(all), stands = receipts();
  let from = first === null ? -1 : all.findIndex((b) => holds(b, first)), to = last === null ? all.length : all.findIndex((b) => holds(b, last)) + 1;
  if (follow || !to) to = all.length, last = null;
  // At the end only the latest are kept; further up what is read stays, whatever comes.
  if (from < 0 || follow && to - from > 4 * STEP) from = to - STEP;
  if (to - from > MOST) to = from + MOST;
  from = Math.max(whole, from);
  const part = all.slice(from, to);
  first = part.map(idOf).find(Boolean) ?? null;
  if (to < all.length) last = part.map(idOf).findLast(Boolean);
  // What stands first says of which day it is.
  const day = part[0] && part[0].kind !== "day" && all.slice(0, from).findLast((b) => b.kind === "day");
  if (day) part.unshift(day);

  const place = follow ? null : placeNow(), kept = new Set(part.map((b) => b.key));
  for (const [key, { node }] of nodes) if (!kept.has(key)) node.remove(), nodes.delete(key);
  let at = flow.firstChild;
  for (const b of part) {
    b.stands = stands.get(b.key);
    const kind = KINDS[b.kind], sig = kind.sig(b);
    let had = nodes.get(b.key);
    if (!had || had.sig !== sig) {
      let node;
      try { node = had && kind.update ? kind.update(had.node, b) : kind.build(b); } catch (e) {
        // One message that cannot be drawn must not keep the rest away.
        console.error(e);
        node = item("news", null, el("div", "body", b.m?.text || t("This cannot be shown.", "이 글은 보여 줄 수 없어요.")));
      }
      if (had && had.node !== node && had.node.parentNode === flow) {
        if (had.node === at) at = node;
        had.node.replaceWith(node);
      }
      if (!had && b.key === fresh) {
        // Only this once, also if the node is moved later.
        node.classList.add("fresh");
        setTimeout(() => node.classList.remove("fresh"), 400);
      }
      node.classList.toggle("aimed", b.key === aimed);
      nodes.set(b.key, had = { node, sig });
      node.dataset.key = b.key;
    }
    // The line above the new messages moves down, not all of them up: the browser would lose the place.
    if (at && had.node === at.nextSibling) at.remove(), at = had.node;
    if (had.node === at) at = at.nextSibling; else flow.insertBefore(had.node, at);
  }
  const came = follow && part.some((b) => b.kind === "news" && b.key === fresh) && nodes.get(fresh).node;
  fresh = null;
  // It stands in the way of the end as long as it is there.
  $("nothing").hidden = part.length > 0 || !chat.loaded;
  if (follow) toEnd(); else putBack(place);
  // What has just come and is higher than the window is read from its beginning.
  const above = came ? came.getBoundingClientRect().top - edge() - 12 : 0;
  if (above < -40) {
    follow = false;
    glide = 0;
    log.scrollTop += above;
  }
  look();
}

/* Scrolling. What is being read never moves, whatever is drawn above or below it. */
let end = 0; // where the end was
let glide = 0; // until when it glides there
function toEnd() {
  // The guide in the empty chat begins at its top.
  const top = chat.messages.length ? log.scrollHeight : 0;
  if (Date.now() < glide) return log.scrollTo({ top, behavior: "smooth" });
  log.scrollTop = top;
  end = log.scrollTop;
}
export const isAtEnd = () => log.scrollHeight - log.scrollTop - log.clientHeight < 40;
// Whoever scrolled up a moment ago stays there, also before the page hears of it.
// A log that has just changed its size was not scrolled by anybody.
const follows = () => (follow &&= log.clientHeight !== high || log.scrollTop > end - 2 || isAtEnd());
function goToEnd() {
  led = null;
  follow = true;
  end = 0;
}
// The first messages in view, with where they are, those of an opened talk too. Not the lines between them: the day goes up when
// more is drawn.
export function placeNow() {
  const seen = [], bar = edge();
  let low = 0, high = flow.children.length;
  while (low < high) {
    const mid = low + high >> 1;
    if (flow.children[mid].getBoundingClientRect().bottom > bar) high = mid; else low = mid + 1;
  }
  for (let node = flow.children[low]; node && seen.length < 6; node = node.nextSibling) {
    if (node.matches(".day, .new")) continue;
    if (node.classList.contains("open")) for (const li of node.querySelectorAll(".script > li")) {
      const box = li.getBoundingClientRect();
      if (li.dataset.id && box.bottom > bar && seen.length < 6) seen.push([`li[data-id="${li.dataset.id}"]`, box.top]);
    }
    if (node.getBoundingClientRect().top > bar || !seen.length) seen.push([`:scope > [data-key="${node.dataset.key}"]`, node.getBoundingClientRect().top]);
  }
  return seen;
}
function putBack(place) {
  for (const [which, top] of place) {
    const node = flow.querySelector(which);
    if (!node) continue;
    const by = node.getBoundingClientRect().top - top;
    if (Math.abs(by) > 0.5) log.scrollTop += by;
    return;
  }
}
// Changes something and keeps one node where it is, such as the button that was pressed.
export function hold(node, change) {
  const top = node.getBoundingClientRect().top;
  change();
  log.scrollTop += node.getBoundingClientRect().top - top;
  follow = isAtEnd();
}
// Opens a talk or folds it.
export function toggle(key) {
  const node = nodes.get(key).node, head = node.querySelector(".line"), opens = !unfolded.has(key), focused = node.contains(document.activeElement);
  follow = false;
  hold(head, () => {
    opens ? unfolded.set(key, Math.max(0, all.find((b) => b.key === key).list.length - PAGE)) : unfolded.delete(key);
    draw();
  });
  // Folded from the middle of a long talk, its line comes back into view. What opens behind the box comes out as far as it can.
  const above = node.getBoundingClientRect().top - edge() - 12, behind = node.getBoundingClientRect().bottom + 12 - $("dock").getBoundingClientRect().top;
  if (!opens && above < 0) log.scrollTop += above;
  if (opens && behind > 0) log.scrollBy({ top: Math.min(behind, above), behavior: calm.matches ? "auto" : "smooth" });
  if (focused) head.focus({ preventScroll: true });
  if (opens && !calm.matches) node.querySelector(".script").animate([{ opacity: 0, transform: "translateY(-6px)" }, { opacity: 1, transform: "none" }], { duration: 220, easing: "cubic-bezier(.2,.8,.2,1)" });
  look();
}
// A picture from the web tells its size only once it is there.
export function resized(change) {
  const place = follows() ? null : placeNow(), had = log.clientHeight;
  change();
  if (follow) toEnd(); else putBack(place);
  // The bar above and the menu below may have another height now.
  high += log.clientHeight - had;
}

// Draws more above or below once the end of what is drawn comes near. Returns whether there was more.
function grow() {
  const high = log.clientHeight, from = all.findIndex((b) => holds(b, first)), start = firstWhole(all);
  const above = log.scrollTop < 1.5 * high && all.slice(start, Math.max(start, from)).findLast(idOf);
  if (above) first = idOf(all.slice(Math.max(start, from - STEP), from).find(idOf) || above);
  else if (last !== null && log.scrollHeight - log.scrollTop - high < 1.5 * high) {
    const to = all.findIndex((b) => holds(b, last)) + 1 + STEP;
    last = to >= all.length ? null : idOf(all.slice(0, to).findLast(idOf));
    if (to - from > MOST) first = idOf(all.slice(to - MOST).find(idOf));
  } else return false;
  const was = follows();
  follow = false;
  draw();
  if (follow = was) toEnd();
  return true;
}
let filling = false;
async function fill() {
  if (filling || !chat.loaded) return;
  filling = true;
  // At most so many rounds, whatever goes wrong.
  for (let n = 0; n < 40; n++) {
    if (grow()) continue;
    if (!chat.more || log.scrollTop > 1.5 * log.clientHeight || !await older()) break;
    all = blocks();
  }
  filling = false;
}

on("current", () => fill());

let looking = false;
// How large the log was when it was last looked at, and what was read there.
let wide = log.clientWidth, high = log.clientHeight, read = null, stood = 0;
let sized = () => {};
export const whenSized = (act) => (sized = act);
log.addEventListener("scroll", () => {
  if (log.clientHeight === high) stood = log.scrollTop;
  // Not if it scrolled only because its size has just changed, which is seen to below. On its way down to the end it still follows,
  // also if the box below gets higher or lower meanwhile.
  if (log.clientHeight === high) {
    const top = log.scrollTop;
    follow = last === null && (isAtEnd() || follow && top > end - 2);
    end = isAtEnd() ? top : follow ? Math.max(end, top) : end;
  }
  if (looking) return;
  looking = true;
  requestAnimationFrame(() => {
    looking = false;
    read = follow ? null : placeNow();
    look();
    fill();
  });
}, { passive: true });
// Whoever takes hold of it stops it.
for (const what of ["pointerdown", "wheel"]) log.addEventListener(what, () => {
  led = null;
  if (Date.now() < glide && !isAtEnd()) {
    follow = false;
    log.scrollTop = log.scrollTop;
  }
  glide = 0;
}, { passive: true });
new ResizeObserver(() => {
  if (led?.isEarly) led(true);
  else if (follows()) toEnd();
}).observe(flow);
new ResizeObserver(() => {
  const isFollowed = follows(), isTurned = wide && wide !== log.clientWidth, by = high && high - log.clientHeight;
  wide = log.clientWidth;
  high = log.clientHeight;
  if (led) led();
  else if (isFollowed) toEnd();
  // In another width the lines break elsewhere: what was read stays. The keyboard of a phone takes its room from below: there
  // what was read right above the message box stays above it.
  else if (isTurned && read) putBack(read);
  // Near the end the browser has moved it already.
  else if (onPhone && !isTurned) log.scrollTop = by + Math.max(stood, log.scrollTop);
  stood = log.scrollTop;
  look();
  sized();
  // The frame around the log, which is just as large: the browser looks from the outside in, and the box beside the log may change here.
}).observe(log.parentNode);

// Hears of it whenever something else may be in view.
let look = () => {};
export const whenLooked = (act) => (look = act);
export const lookAgain = () => look();
export function aimAt(id) {
  if (id === aimed) return;
  nodes.get(aimed)?.node.classList.remove("aimed");
  aimed = id;
  nodes.get(aimed)?.node.classList.add("aimed");
}
export const arrived = (id) => (fresh = id);
export function sent(id) {
  wayBack(null);
  arrived(id);
  goToEnd();
  first = last = null;
}

// Another agent's messages, or the chat was cleared. Each view stays where it was read.
const places = new Map();
let shownView = null;
export function reset(cleared) {
  if (cleared) places.clear(), unfolded.clear(), whole.clear(), markNew(null);
  else places.set(shownView, follow ? null : { first, last, place: placeNow() });
  shownView = chat.view;
  const was = places.get(shownView);
  nodes.clear();
  flow.replaceChildren();
  ({ first, last } = was || { first: null, last: null });
  if (was) follow = false; else goToEnd();
  draw();
  if (was) putBack(was.place);
  setTimeout(fill, 50); // once the page stands
}
// On from here: to where the new begins as long as that is further down, else to the end. Also if all of it fits there: on that way
// the chat follows when the box below grows.
export function onward() {
  const [m] = sight().news === "below" ? newOnes() : [], mark = nodes.get("new")?.node.getBoundingClientRect().top;
  if (m && !(last === null && mark - toTheEnd() > edge() + 60)) return goTo(m.id, null, true);
  goToEnd();
  glide = last === null && !calm.matches ? Date.now() + 1000 : 0;
  if (last !== null) draw(); else toEnd();
}

// For a moment: puts what was just led to in its place again, if the window changes meanwhile, as when the keyboard goes. When the app of
// the phone has just been opened, what came while it was closed is still on its way (isEarly), and does not push it out of sight.
let led = null;
function leadTo(go) {
  led = go;
  go.isEarly = !chat.current;
  go();
  setTimeout(() => led === go && (led = null), chat.current ? 800 : 5000);
}
// A line in the chat leads to another message. On the phone Back leads to where it was pressed, as long as that message is in view.
export async function goAside(id) {
  if (isOver()) return goTo(id);
  const from = { view: chat.view, first, last, follow, place: placeNow() };
  if (!await goTo(id)) return;
  // It may have been in view all along.
  if (chat.view === from.view && String(placeNow()) === String(from.place)) return;
  wayBack(() => {
    if (!isInView(id)) return false;
    // Its view knows itself where it stood.
    if (chat.view !== from.view) return setView(from.view), true;
    ({ first, last } = from);
    led = null;
    if (from.follow) goToEnd();
    draw();
    if (!from.follow) putBack(from.place);
    return true;
  });
}
// Leads to a message wherever it is: older ones are loaded, the talk it is in opens. marks: what it was found by, the whole phrase
// and then its words. smooth: glides there if it is near.
export async function goTo(id, marks, smooth) {
  closeOver(true);
  while (chat.more && chat.messages[0]?.id > id) if (!await older(id)) break;
  const m = chat.byId.get(id);
  if (!m) return false;
  if (!inView(m)) setView(null);
  let at;
  do {
    all = blocks();
    at = all.findIndex((b) => holds(b, id));
  } while (at < firstWhole(all) && await older());
  const b = all[at];
  if (b.list && (marks || b.list.length > 1)) unfolded.set(b.key, Math.max(0, Math.min(unfolded.get(b.key) ?? b.list.length - PAGE, b.list.findIndex((x) => x.id === id) - 10)));
  follow = false;
  let glides = smooth && nodes.has(b.key) && !calm.matches;
  if (!nodes.has(b.key)) {
    first = idOf(all.slice(Math.max(0, at - 8), at + 1).find(idOf));
    last = at + STEP >= all.length ? null : idOf(all.slice(at, at + STEP).findLast(idOf));
  }
  draw();
  const node = nodeOf(id) || nodes.get(b.key).node, words = marks && showWords(node, marks), line = nodes.get("new")?.node;
  leadTo((again) => {
    if (!node.isConnected) return;
    // All of it if it fits, else its beginning, or the words. Of what is new as much as there is room for. What can be read already
    // stays where it is.
    const isNew = !words && line && node.previousSibling === line, high = log.clientHeight, box = (isNew ? line : node).getBoundingClientRect();
    const to = words && box.height > high / 2 ? words.getBoundingClientRect() : box;
    if (again || isNew || to.top < edge() + 8 || to.bottom > $("dock").getBoundingClientRect().top - 8)
      log.scrollBy({ top: to.top - edge() - (isNew ? 8 : Math.max(40, (high - to.height) / 2.6 - 52)), behavior: glides ? "smooth" : "auto" });
    glides = false;
    follow = chat.current && last === null && isAtEnd();
  });
  node.classList.remove("flash");
  void node.offsetWidth; // starts the light anew
  node.classList.add("flash");
  setTimeout(() => node.classList.remove("flash"), 1900);
  look();
  fill();
  return true;
}
