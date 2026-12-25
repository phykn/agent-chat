// The log: what is for the owner stands by itself, what agents tell each other is folded into one line for each pair.
// Only the blocks around what is being read exist as nodes, each is kept by its key and drawn anew only if it changed.
import { $, atWork, calm, copyButton, dayOf, el, icon, KO, lasting, many, ms, noteText, press, t, timeOf, timesOf, words } from "./base.js";
import { answer, choices } from "./box.js";
import { agent, chat, dayOfMessage, HUB, isGuest, isOpen, kindOf, older, PROGRAMS, setView } from "./chat.js";
import { face, faceOf } from "./list.js";
import { itemsOf, remote, show, strip } from "./pictures.js";
import { closeOver } from "./search.js";
import { gist, known, lead, markdown, named, plain, question, said, shown } from "./text.js";

/* What stands in the log */
// What the owner says to nobody in particular is for everyone.
export const inView = (m) => !chat.view || m.sender === chat.view || m.to.includes(chat.view) || m.to.includes("all") || m.sender === "owner" && !m.to.length;
// What names no agent is for the owner, also where the hub sends no notification for it.
export const isForOwner = (m) => m.sender !== "owner" && (m.news || !m.to.length);
let newFrom = null; // the first message that came while the owner was away

function blocks() {
  const out = [];
  let talks = new Map(), day = null, isMarked = newFrom === null;
  const flush = () => {
    out.push(...talks.values());
    talks = new Map();
  };
  for (const m of chat.messages) {
    if (!inView(m)) continue;
    if (dayOfMessage(m) !== day) {
      flush();
      day = dayOfMessage(m);
      out.push({ kind: "day", key: day, at: m.at });
    }
    if (!isMarked && m.news && m.id >= newFrom) {
      isMarked = true;
      flush();
      out.push({ kind: "new", key: "new" });
    }
    if (m.sender === "owner") {
      flush();
      // What it answers stands above it, unless that is the message right before it.
      const about = m.reply_to && out.at(-1).m?.id !== m.reply_to && chat.byId.get(m.reply_to);
      out.push({ kind: "own", key: m.id, m, about });
    } else if (isForOwner(m)) {
      flush();
      const before = out.at(-1);
      const goesOn = before.kind === "news" && before.m.sender === m.sender && ms(m.at) - ms(before.m.at) < 3e5 && !isOpen(m.id);
      out.push({ kind: m.sender === HUB ? "note" : "news", key: m.id, m, goesOn });
    } else {
      // The hub's line about a request belongs to the talk of the two.
      const pair = [...new Set(m.sender === HUB ? m.to : [m.sender, ...m.to])].sort().join();
      if (!talks.has(pair)) talks.set(pair, { kind: "talk", key: "talk " + m.id, list: [] });
      talks.get(pair).list.push(m);
    }
  }
  flush();
  return out;
}
const holds = (b, id) => b.m?.id === id || Boolean(b.list?.some((m) => m.id === id));
const idOf = (b) => b?.m?.id ?? b?.list?.[0].id;
// What goes on before the first loaded message is not whole yet: blocks count from the one after the first that ends all talks.
const firstWhole = (all) => (chat.more ? Math.max(0, Math.min(all.length - 1, all.findIndex((b, i) => i > 0 && !b.list && b.kind !== "new") + 1)) : 0);

/* How it stands with what the owner wrote: by message, [text, whether the owner has to do something] */
const NOT_HERE = (a) => (isGuest(a.name) ? t("not here. It gets this when it is back", "지금 없어요. 돌아오면 받아요")
  : t(`not here. Say “join the chat” in its ${PROGRAMS[a.kind]}, and it gets this`, `지금 없어요. 그 ${PROGRAMS[a.kind]}에서 “채팅 들어가”라고 하면 받아요`));
function receipts() {
  const out = new Map(), told = new Set();
  let reported = false; // whether an AI told the owner something later without naming a message
  for (let i = chat.messages.length - 1; i >= 0; i--) {
    const m = chat.messages[i], age = Date.now() - ms(m.at);
    // So long the hub keeps for somebody what the owner wrote by name.
    if (age > 6048e5) break;
    if (m.sender !== "owner") {
      reported ||= m.news && !m.reply_to;
      continue;
    }
    const read = (a) => a.read_upto >= m.id, owes = (a) => a.owes.includes(m.id);
    const done = (a) => read(a) && chat.posted.get(a.name) > m.id && !owes(a);
    const waits = t(`read, no answer ${lasting(m.at)}`, `읽음, ${lasting(m.at)} 답 없음`), isLate = m.asks && age > 18e4;
    const stands = (a) => (read(a) ? a.state !== "working" && isLate && owes(a) ? [waits, true] : [t("read", "읽음")]
      : a.note ? [noteText(a.note), true] : a.state === "away" ? [NOT_HERE(a), true]
      : a.name === "pickle" && a.state === "listening" ? [t("comes within 5 minutes", "5분 안에 와요")] : [t("not read yet", "아직 안 읽음")]);
    if (!m.to.length) {
      // For everyone, and one answer is enough.
      if (age > 864e5 || chat.answers.has(m.id) || reported) continue;
      const took = chat.agents.filter((a) => read(a) && m.id > a.began || owes(a));
      out.set(m.id, [took.length ? took.some((a) => a.state === "working") || !isLate ? [t("read", "읽음")] : [waits + t(". Ask one of them by name", ". 한\u00a0명을 이름으로 불러 보세요"), true]
        : chat.agents.some((a) => a.state !== "away") ? [t("not read yet", "아직 안 읽음")]
        : [t("No AI is here now. The next one that joins gets this", "지금 AI가 없어요. 들어오면 받아요"), true]]);
      continue;
    }
    const all = m.to.includes("all"), asked = chat.agents.filter((a) => (all || m.to.includes(a.name)) && (m.id > a.began || owes(a)));
    // What somebody has not read says so under each message; what it has read, only under the latest that waits for it.
    const open = asked.filter((a) => (!read(a) || !told.has(a.name) && (owes(a) || !done(a))) && (age < 864e5 || !read(a) || owes(a)));
    open.forEach((a) => told.add(a.name));
    if (open.length > 3) out.set(m.id, [[t(`read by ${asked.filter(read).length} of ${asked.length}`, `${asked.length}명 중 ${asked.filter(read).length}명 읽음`)]]);
    else out.set(m.id, open.map((a) => (asked.length > 1 ? [`${a.name}: ${stands(a)[0]}`, stands(a)[1]] : stands(a))));
  }
  return out;
}

/* One block of each kind: sig tells whether it changed, update changes what is there instead of making it anew */
const item = (cls, slot, ...kids) => el("div", "item " + cls, slot || el("span"), el("div", "in", ...kids));
export const toWhom = (to) => (!to.length || to.includes("all") ? t("to everyone", "모두에게") : t("to " + to.join(", "), to.join(", ") + "에게"));
const looks = (m) => (m.pictures || []).map((p) => p.copy || "?").join() + (m.links || 0);
const article = (node, m, name = m.sender) => {
  node.setAttribute("role", "article");
  node.ariaLabel = `${name}, ${timeOf(m.at)}`;
  node.dataset.id = m.id;
  return node;
};

const KINDS = {
  day: { sig: (b) => dayOf(b.at), build: (b) => item("day", null, dayOf(b.at)) },
  new: { sig: () => "", build: () => item("new", null, t("New since you looked", "새로 온 글")) },
  note: {
    sig: () => "",
    build: ({ m }) => article(item("note", faceOf(m), ...words(noteText(m.text))), m, HUB),
  },
  own: {
    sig: (b) => JSON.stringify([b.stands, b.about?.id, looks(b.m)]),
    build(b) {
      const { m } = b, text = named(shown(m), m) || (m.pictures?.length ? "" : m.text);
      return this.update(article(item("own", faceOf(m), el("div", "said" + (text.length > 280 ? " long" : ""), ...mentions(text)), el("div", "meta")), m, t("You", "나")), b);
    },
    update(node, { m, stands, about }) {
      const text = node.querySelector(".said"), pictures = strip(itemsOf([m]), { high: 200 });
      node.querySelectorAll(".quoted, .pics").forEach((old) => old.remove());
      if (about) text.before(quoted(about));
      if (pictures) text.after(pictures);
      node.querySelector(".meta").replaceChildren(el("span", "", toWhom(m.to)), el("time", "", timeOf(m.at)),
        ...(stands || []).map(([text, need]) => el("span", need ? "need" : "", text)));
      return node;
    },
  },
  news: {
    sig: (b) => [b.goesOn, isOpen(b.m.id), looks(b.m)].join(),
    build({ m, goesOn }) {
      const asks = isOpen(m.id);
      const node = article(item("news" + (goesOn ? " on" : ""), goesOn ? null : face(m.sender, asks ? "asks" : "", kindOf(m.sender, m))), m), box = node.lastChild;
      if (!goesOn) box.append(el("div", "who", el("b", "", m.sender), el("time", "", timeOf(m.at))));
      box.append(...letter(m, asks));
      const pictures = strip(itemsOf([m]), { high: 400 });
      if (pictures) box.append(pictures);
      if (asks) box.append(choices(m));
      node.append(el("div", "acts", press("round", t("Answer", "답하기"), () => answer(m), icon("reply")), copyButton(() => said(m))));
      return node;
    },
  },
  talk: {
    sig: (b) => JSON.stringify([b.talk = talkOf(b), b.list.length, b.list.map(looks).join(""), unfolded.get(b.key)]),
    build(b) {
      const [one, two] = b.talk.names;
      const line = press("line", "", () => toggle(b.key));
      return this.update(item("talk", el("span", "pair", face(one), face(two)), line), b);
    },
    update(node, b) {
      const { talk, list } = b, isUnfolded = unfolded.has(b.key), box = node.lastChild, line = box.firstChild;
      const faces = [talk.names[0], talk.names[1]].map((name) => face(name, name === talk.busy ? "working" : ""));
      if (node.dataset.busy !== String(talk.busy)) node.firstChild.replaceChildren(...faces);
      node.dataset.busy = talk.busy;
      node.classList.toggle("open", isUnfolded);
      line.ariaExpanded = isUnfolded;
      line.replaceChildren(el("b", "", talk.names.join(", ")), el("span", "what" + (talk.stopped ? " need" : ""), talk.what),
        el("span", "count", talk.state || talk.count), ...(talk.busy ? [] : [el("time", "", talk.time)]), icon("chev"));
      const paper = box.querySelector(".script");
      if (isUnfolded) {
        box.querySelector(":scope > .pics")?.remove();
        if (paper) write(paper, b); else box.append(write(el("ol", "script"), b));
      } else {
        paper?.remove();
        box.querySelector(":scope > .pics")?.remove();
        const pictures = strip(itemsOf(list), { high: 112, most: 5.2, frame: talk.frame });
        if (pictures) box.append(pictures);
      }
      return node;
    },
  },
};
// The message that is answered, in one line that leads to it.
const quoted = (m) => {
  const asked = question(shown(m))[1];
  return press("quoted", "", () => goTo(m.id), icon("reply"), el("span", "", asked && !asked.includes("\n") ? plain({ ...m, text: asked, to: [] }) : gist(plain(m))));
};
const mentions = (text) => text.split(/(@[a-z0-9_-]+)/gi).flatMap((part, i) => (i % 2 && known.has(part.slice(1).toLowerCase()) ? el("span", "mention", part) : words(part)));

/* A message for the owner */
const isLong = (text, letters, lines) => text.length > letters || text.split("\n").reduce((n, line) => n + Math.max(1, Math.ceil(line.length / (KO ? 44 : 80))), 0) > lines;
const whole = new Set(); // long texts that the owner has unfolded
// What is long is folded. Whether it is, is counted and never measured; code and tables stay whole.
function folding(text, with_, id, letters, lines) {
  const body = el("div", "body", ...markdown(text, with_));
  if (!isLong(text, letters, lines) || body.querySelector(".code, table")) return [body];
  const show = () => {
    body.classList.toggle("folded", !whole.has(id));
    more.textContent = whole.has(id) ? t("Show Less", "접기") : t("Show More", "더 보기");
  };
  const more = press("more", "", () => hold(more, () => {
    if (!whole.delete(id)) whole.add(id);
    show();
  }));
  show();
  return [body, more];
}
function letter(m, asks) {
  const text = shown(m), with_ = { pictures: m.pictures, onPicture: (p) => open(m, p), images: [] };
  if (!text) return [];
  // What it opens with is bold, before and after the owner has answered. Only what is asked has a mark until then.
  const parts = asks && question(text), [before, asked, after] = parts?.[1] ? parts : [text, "", ""];
  const [first] = m.news ? lead(text) : [""], opens = first && before.startsWith(first);
  const strong = (text, cls) => (text ? [el("div", "body " + cls, ...markdown(text, with_))] : []);
  const part = (text, id) => (text ? folding(text, with_, id, 2200, 18) : []);
  const out = [...strong(opens && first, "lead"), ...part(opens ? before.slice(first.length).trim() : before, m.id),
    ...strong(asked, asked === first ? "lead asked" : "asked"), ...part(after, m.id + "after")];
  const pictures = remote(with_.images);
  return pictures ? [...out, pictures] : out;
}
const open = (m, p) => show(itemsOf(chat.messages), (x) => x.id === m.id && x.n === p.n);

/* What agents tell each other */
const unfolded = new Map(); // key of an opened talk -> how many of its first messages are left out
function talkOf(b) {
  const { list } = b, first = list[0], last = list.at(-1);
  const names = [...new Set(first.sender === HUB ? first.to : [first.sender, ...first.to])];
  const at = names.map(agent).find((a) => a?.state === "working" && a.task && list.some((m) => m.id === a.task.id));
  // It is about what was asked last; what goes back to a request is an answer, also if it asks something.
  const ask = at ? chat.byId.get(at.task.id) : list.findLast((m) => m.asks && !m.reply_to) || list.findLast((m) => !m.reply_to && m.sender !== HUB) || first;
  const pictures = new Set(list.flatMap((m) => (m.pictures || []).map((p) => p.path))).size;
  const count = [t(many(list.length, "message"), `글 ${list.length}개`), pictures && t(many(pictures, "picture"), `그림 ${pictures}장`)].filter(Boolean).join(", ");
  const size = at && ask.text.match(/(?<!\d)(\d{3,4})\s*[x×*]\s*(\d{3,4})(?!\d)/);
  const stopped = !at && last.sender === HUB;
  return {
    names, stopped, busy: at?.name, count: list.length > 1 ? count : pictures > 1 ? t(`${pictures} pictures`, `그림 ${pictures}장`) : "",
    state: at && `${at.name} ${atWork(at.working_since)}`,
    what: stopped ? noteText(last.text) : gist(plain(ask)), time: timesOf(first.at, last.at),
    frame: size && Math.min(3, Math.max(0.4, size[1] / size[2])),
  };
}

const PAGE = 40;
// The messages of an opened talk. Rows are only added, so what is selected or has the focus stays.
function write(paper, b) {
  const { list } = b, from = unfolded.get(b.key);
  const rows = new Map([...paper.children].map((li) => [li.dataset.id, li]));
  const nodes = list.slice(from).map((m, i) => {
    const had = rows.get(String(m.id)), look = looks(m) + (i ? "" : "first");
    if (had?.dataset.look === look) return had;
    const li = line(m, list, i && list[from + i - 1]);
    li.dataset.look = look;
    return li;
  });
  if (from) {
    // The first row changes once others stand above it, the second stays.
    const stays = nodes[1] || nodes[0], more = press("more", "", () => hold(stays, () => {
      unfolded.set(b.key, Math.max(0, from - 100));
      draw();
    }), t(many(from, "earlier message"), `앞의 글 ${from}개 보기`));
    nodes.unshift(el("li", "edge", more));
  }
  if (nodes.length > 4) nodes.push(el("li", "edge", press("more", "", () => toggle(b.key), t("Show Less", "접기"))));
  paper.replaceChildren(...nodes);
  return paper;
}
function line(m, list, before) {
  const goesOn = before && m.about === before.id, about = !goesOn && m.reply_to && list.find((o) => o.id === m.about);
  const text = m.sender === HUB ? noteText(m.text) : shown(m);
  const li = article(el("li", (m.asks ? "asks" : "") + (before?.sender === m.sender ? " same" : "")), m), box = el("div", "", before?.sender !== m.sender && el("b", "", m.sender));
  if (about) box.append(quoted(about));
  if (text) box.append(...folding(text, { pictures: m.pictures, onPicture: (p) => open(m, p) }, m.id, 700, 12));
  const pictures = strip(itemsOf([m]), { high: 150 });
  if (pictures) box.append(pictures);
  li.append(faceOf(m), box, el("time", "", timeOf(m.at)));
  return li;
}

function toggle(key) {
  const node = nodes.get(key).node, head = node.querySelector(".line"), opens = !unfolded.has(key), focused = node.contains(document.activeElement);
  follow = false;
  hold(head, () => {
    opens ? unfolded.set(key, Math.max(0, all.find((b) => b.key === key).list.length - PAGE)) : unfolded.delete(key);
    draw();
  });
  // Folded from the middle of a long talk, its line comes back into view.
  const above = node.getBoundingClientRect().top - BAR - 12;
  if (!opens && above < 0) log.scrollTop += above;
  if (focused) head.focus({ preventScroll: true });
  if (opens && !calm.matches) node.querySelector(".script").animate([{ opacity: 0, transform: "translateY(-6px)" }, { opacity: 1, transform: "none" }], { duration: 220, easing: "cubic-bezier(.2,.8,.2,1)" });
  look();
}

/* Drawing */
const STEP = 24, MOST = 160, BAR = 52;
const log = $("log"), flow = $("flow");
const nodes = new Map(); // key -> { node, sig }
let first = null, last = null; // the messages at the ends of what is drawn; null: the latest STEP blocks, the end
let follow = true; // the end stays in view
let fresh = null; // the message that has just come, or was sent
let aimed; // the one that the box answers
let all = []; // the blocks of all loaded messages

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

  const place = follow ? null : placeNow(), kept = new Set();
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
      if (!had && b.key === fresh) node.classList.add("fresh");
      node.classList.toggle("aimed", b.key === aimed);
      nodes.set(b.key, had = { node, sig });
      node.dataset.key = b.key;
    }
    kept.add(b.key);
    if (had.node === at) at = at.nextSibling; else flow.insertBefore(had.node, at);
  }
  for (const [key, { node }] of nodes) if (!kept.has(key)) node.remove(), nodes.delete(key);
  fresh = null;
  if (follow) toEnd(); else putBack(place);
  $("nothing").hidden = part.length > 0 || !chat.loaded;
  look();
}

/* Scrolling. What is being read never moves, whatever is drawn above or below it. */
let end = 0; // where the end was
function toEnd() {
  // The guide in the empty chat begins at its top.
  log.scrollTop = chat.messages.length ? log.scrollHeight : 0;
  end = log.scrollTop;
}
const isAtEnd = () => log.scrollHeight - log.scrollTop - log.clientHeight < 40;
// Whoever scrolled up a moment ago stays there, also before the page hears of it.
const follows = () => (follow &&= log.scrollTop > end - 2 || isAtEnd());
function goToEnd() {
  follow = true;
  end = 0;
}
// The first messages in view, with where they are, those of an opened talk too. Not the lines between them: the day goes up when
// more is drawn.
function placeNow() {
  const seen = [];
  let low = 0, high = flow.children.length;
  while (low < high) {
    const mid = low + high >> 1;
    if (flow.children[mid].getBoundingClientRect().bottom > BAR) high = mid; else low = mid + 1;
  }
  for (let node = flow.children[low]; node && seen.length < 6; node = node.nextSibling) {
    if (node.matches(".day, .new")) continue;
    if (node.classList.contains("open")) for (const li of node.querySelectorAll(".script > li")) {
      const box = li.getBoundingClientRect();
      if (li.dataset.id && box.bottom > BAR && seen.length < 6) seen.push([`li[data-id="${li.dataset.id}"]`, box.top]);
    }
    if (node.getBoundingClientRect().top > BAR || !seen.length) seen.push([`:scope > [data-key="${node.dataset.key}"]`, node.getBoundingClientRect().top]);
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
function hold(node, change) {
  const top = node.getBoundingClientRect().top;
  change();
  log.scrollTop += node.getBoundingClientRect().top - top;
  follow = isAtEnd();
}
// A picture from the web tells its size only once it is there.
export function resized(change) {
  const place = follows() ? null : placeNow();
  change();
  if (follow) toEnd(); else putBack(place);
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

let looking = false;
log.addEventListener("scroll", () => {
  follow = last === null && isAtEnd();
  if (looking) return;
  looking = true;
  requestAnimationFrame(() => {
    looking = false;
    look();
    fill();
  });
}, { passive: true });
export const dockGrew = () => { if (follows()) toEnd(); };
new ResizeObserver(dockGrew).observe(flow);
new ResizeObserver(() => {
  dockGrew();
  look();
}).observe(log);

/* What is in view, for the bar above, the box below and what counts as seen */
let look = () => {};
export const whenLooked = (act) => (look = act);
export const lookAgain = () => look();
export function sight() {
  const top = placeNow()[0], node = top && flow.querySelector(top[0])?.closest(".item");
  const at = node && all.find((b) => String(b.key) === node.dataset.key);
  const mark = nodes.get("new")?.node.getBoundingClientRect().top;
  return {
    atEnd: follow || last === null && isAtEnd(), atTop: log.scrollTop < 8,
    at: at && (at.at || at.m?.at || at.list[0].at),
    // Where the first new message is: above, in view or below; undefined if none came.
    news: newFrom === null ? undefined : mark === undefined ? first > newFrom ? "above" : "below" : mark < BAR ? "above" : mark > log.clientHeight - 80 ? "below" : "here",
  };
}
// Whether a message can be read where it stands; of one with an open question, that question.
export function isInSight(id) {
  const node = nodes.get(id)?.node, box = (node?.querySelector(".asked") || node)?.getBoundingClientRect();
  return Boolean(box) && box.bottom > BAR + 20 && box.bottom < $("form").getBoundingClientRect().top;
}
// Whether any of it is in the window.
export function isInView(id) {
  const box = nodes.get(id)?.node.getBoundingClientRect();
  return Boolean(box) && box.bottom > BAR && box.top < $("form").getBoundingClientRect().top;
}
export function aimAt(id) {
  if (id === aimed) return;
  nodes.get(aimed)?.node.classList.remove("aimed");
  aimed = id;
  nodes.get(aimed)?.node.classList.add("aimed");
}
export const newSince = () => newFrom;
export const markNew = (id) => (newFrom = id);
export const arrived = (id) => (fresh = id);
export function sent(id) {
  arrived(id);
  goToEnd();
  first = last = null;
}

// Another agent's messages, or the chat was cleared. Each view stays where it was read.
const places = new Map();
let shownView = null;
export function reset(cleared) {
  if (cleared) places.clear(), unfolded.clear(), whole.clear(), newFrom = null;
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
export function latest(smooth) {
  goToEnd();
  if (last !== null) return draw();
  log.scrollTo({ top: log.scrollHeight, behavior: smooth && !calm.matches ? "smooth" : "auto" });
}

// The words that were looked for: what hides them unfolds, and they are selected.
function showWords(node, marks) {
  const texts = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
  while (texts.nextNode()) {
    const text = texts.currentNode, body = text.parentElement.closest(".body, .said"), at = body ? text.data.search(marks) : -1;
    if (at < 0) continue;
    if (body.classList.contains("folded")) body.nextElementSibling.click();
    getSelection().setBaseAndExtent(text, at, text, at + text.data.match(marks)[0].length);
    return getSelection().getRangeAt(0).getBoundingClientRect();
  }
  return null;
}
// Leads to a message wherever it is: older ones are loaded, the talk it is in opens. marks: the words it was found by.
export async function goTo(id, marks) {
  closeOver();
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
  if (!nodes.has(b.key)) {
    first = idOf(all.slice(Math.max(0, at - 8), at + 1).find(idOf));
    last = at + STEP >= all.length ? null : idOf(all.slice(at, at + STEP).findLast(idOf));
  }
  draw();
  const node = flow.querySelector(`li[data-id="${id}"]`) || nodes.get(b.key).node, words = marks && showWords(node, marks), high = log.clientHeight;
  // All of it if it fits, else its beginning, or the words.
  const box = node.getBoundingClientRect(), to = words && box.height > high / 2 ? words : box;
  log.scrollTop += to.top - Math.max(BAR + 40, (high - to.height) / 2.6);
  follow = last === null && isAtEnd();
  node.classList.remove("flash");
  void node.offsetWidth; // starts the light anew
  node.classList.add("flash");
  setTimeout(() => node.classList.remove("flash"), 1900);
  look();
  fill();
  return true;
}
