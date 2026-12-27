// The log: what is for the owner stands by itself, what agents tell each other is folded into one line for each pair.
// Only the blocks around what is being read exist as nodes, each is kept by its key and drawn anew only if it changed.
import { $, atWork, calm, copyButton, dayOf, el, icon, KO, lasting, many, ms, noteText, onPhone, press, t, timeOf, timesOf, words } from "../shared/base.js";
import { answer, choices } from "./box.js";
import { agent, chat, dayOfMessage, HUB, isGone, isGuest, isOpen, kindOf, older, on, PROGRAMS, setView } from "../shared/chat.js";
import { face, faceOf, isSlow } from "./list.js";
import { itemsOf, remote, show, strip } from "./pictures.js";
import { closeOver, isOver, wayBack } from "./search.js";
import { gist, known, lead, markdown, named, picks, plain, question, said, shown } from "../shared/text.js";

/* What stands in the log */
// What the owner says to nobody in particular is for everyone.
export const inView = (m) => !chat.view || m.sender === chat.view || m.to.includes(chat.view) || m.to.includes("all") || m.sender === "owner" && !m.to.length;
// What names no agent is for the owner, also where the hub sends no notification for it.
export const isForOwner = (m) => m.sender !== "owner" && (m.news || !m.to.length);
let newFrom = null; // the first message that came while the owner was away

function blocks() {
  const out = [], news = new Map();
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
      // What it answers stands above it, unless that is the message right before it. There a line leads to the answer in turn: it was
      // pressed or written there, and comes at the very end.
      const about = m.reply_to && out.at(-1).m?.id !== m.reply_to && chat.byId.get(m.reply_to);
      out.push({ kind: "own", key: m.id, m, about });
      if (about) news.get(about.id)?.mine.push(m);
    } else if (isForOwner(m)) {
      flush();
      const before = out.at(-1);
      const goesOn = before.kind === "news" && before.m.sender === m.sender && ms(m.at) - ms(before.m.at) < 3e5 && !isOpen(m.id);
      out.push({ kind: m.sender === HUB ? "note" : "news", key: m.id, m, goesOn, mine: [] });
      news.set(m.id, out.at(-1));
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
const LONG_AWAY = t("not called, as it was away for days. Call it by name", "며칠째 안 와서 @all로는 안 불렀어요. 이름으로 부르면 와요");
const NOT_HERE = (a) => (isGuest(a.name) ? t("not here. It gets this when it is back", "지금 없어요. 돌아오면 받아요")
  : t(`not here. Say “join the chat” in its ${PROGRAMS[a.kind]}${onPhone ? " on your Mac" : ""}, and it gets this`, `지금 없어요. ${onPhone ? "Mac의 " : ""}그 ${PROGRAMS[a.kind]}에서 “채팅 들어가”라고 하면 받아요`));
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
      : a.note ? [noteText(a.note), true] : a.state === "away" && !a.opens ? [NOT_HERE(a), true] : m.to.includes("all") && isGone(a) && !a.waits ? [LONG_AWAY, true]
      : isSlow(a) && a.state === "listening" ? [t("comes within 5 minutes", "5분 안에 와요")] : [t("not read yet", "아직 안 읽음")]);
    if (!m.to.length) {
      // For everyone, and one answer is enough.
      if (age > 864e5 || chat.answers.has(m.id) || reported) continue;
      const took = chat.agents.filter((a) => read(a) && m.id > a.began || owes(a));
      out.set(m.id, [took.length ? took.some((a) => a.state === "working") || !isLate ? [t("read", "읽음")] : [waits + t(". Ask one of them by name", ". 한\u00a0명을 이름으로 불러 보세요"), true]
        : chat.agents.some((a) => a.state !== "away") ? [t("not read yet", "아직 안 읽음")]
        : chat.agents.some((a) => a.opens) ? [t("Their windows are closed. Call one of them by name", "창이 닫혀 있어요. 한\u00a0명을 이름으로 불러 보세요"), true]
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
    sig: (b) => JSON.stringify([b.goesOn, isOpen(b.m.id), looks(b.m), b.mine.map((m) => m.id)]),
    build({ m, goesOn, mine }) {
      const asks = isOpen(m.id);
      const node = article(item("news" + (goesOn ? " on" : ""), goesOn ? null : face(m.sender, asks ? "asks" : "", kindOf(m.sender, m))), m), box = node.lastChild;
      if (!goesOn) box.append(el("div", "who", el("b", "", m.sender), el("time", "", timeOf(m.at))));
      box.append(...letter(m, asks));
      const pictures = strip(itemsOf([m]), { high: 400 });
      if (pictures) box.append(pictures);
      if (asks) {
        box.append(choices(m));
        // What there is to choose from stands on the buttons, until one of them is pressed.
        const offered = picks(shown(m)).join("\n");
        for (const list of box.querySelectorAll("ul, ol")) list.hidden = [...list.children].map((li) => li.textContent.trim()).join("\n") === offered;
      }
      box.append(...mine.map((own) => quoted(own, t("You: ", "내 답: ") + plain(own))));
      node.append(el("div", "acts", press("round", t("Answer", "답하기"), () => answer(m), icon("reply")),
        // On the phone nobody can use the place of a picture on the Mac.
        copyButton(() => (onPhone ? named(shown(m), m) : said(m)))));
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
// The message that is answered, or an answer, in one line that leads to it.
const quoted = (m, say) => {
  const asked = question(shown(m))[1];
  return press("quoted", "", () => goAside(m.id), icon("reply"), el("span", "", say || (asked && !asked.includes("\n") ? plain({ ...m, text: asked, to: [] }) : gist(plain(m)))));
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
  // What unfolds is read on from where it was; what folds keeps its button under the finger.
  const more = press("more", "", () => hold(whole.has(id) ? more : body, () => {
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
  // A phone has room for who talks with whom, and little else.
  const pictures = onPhone ? 0 : new Set(list.flatMap((m) => (m.pictures || []).map((p) => p.path))).size;
  const count = [t(many(list.length, "message"), `글 ${list.length}개`), pictures && t(many(pictures, "picture"), `그림 ${pictures}장`)].filter(Boolean).join(", ");
  const size = at && ask.text.match(/(?<!\d)(\d{3,4})\s*[x×*]\s*(\d{3,4})(?!\d)/);
  const stopped = !at && last.sender === HUB;
  return {
    names, stopped, busy: at?.name, count: list.length > 1 ? count : pictures > 1 ? t(`${pictures} pictures`, `그림 ${pictures}장`) : "",
    state: at && (onPhone ? "" : at.name + " ") + atWork(at.working_since),
    what: stopped ? noteText(last.text) : gist(plain(ask)), time: onPhone ? timeOf(last.at) : timesOf(first.at, last.at),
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
  // Folded from the middle of a long talk, its line comes back into view. What opens behind the box comes out as far as it can.
  const above = node.getBoundingClientRect().top - edge() - 12, behind = node.getBoundingClientRect().bottom + 12 - $("dock").getBoundingClientRect().top;
  if (!opens && above < 0) log.scrollTop += above;
  if (opens && behind > 0) log.scrollBy({ top: Math.min(behind, above), behavior: calm.matches ? "auto" : "smooth" });
  if (focused) head.focus({ preventScroll: true });
  if (opens && !calm.matches) node.querySelector(".script").animate([{ opacity: 0, transform: "translateY(-6px)" }, { opacity: 1, transform: "none" }], { duration: 220, easing: "cubic-bezier(.2,.8,.2,1)" });
  look();
}

/* Drawing */
const STEP = 24, MOST = 160;
const log = $("log"), flow = $("flow");
// Where the log begins, below the bar.
const edge = () => log.getBoundingClientRect().top;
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
const isAtEnd = () => log.scrollHeight - log.scrollTop - log.clientHeight < 40;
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
function placeNow() {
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
function hold(node, change) {
  const top = node.getBoundingClientRect().top;
  change();
  log.scrollTop += node.getBoundingClientRect().top - top;
  follow = isAtEnd();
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

/* What is in view, for the bar above, the box below and what counts as seen */
let look = () => {};
export const whenLooked = (act) => (look = act);
export const lookAgain = () => look();
export function sight() {
  const [read] = placeNow(), node = read && flow.querySelector(read[0])?.closest(".item"), bar = edge();
  const at = node && all.find((b) => String(b.key) === node.dataset.key);
  const mark = nodes.get("new")?.node.getBoundingClientRect().top;
  return {
    atEnd: follow || last === null && isAtEnd(), atTop: log.scrollTop < 8,
    at: at && (at.at || at.m?.at || at.list[0].at),
    // Where the first new message is: above, in view or below; undefined if none came.
    news: newFrom === null ? undefined : mark === undefined ? first > newFrom ? "above" : "below" : mark < bar ? "above" : mark > bar + log.clientHeight - 132 ? "below" : "here",
  };
}
// Whether a message can be read where it stands, or at the end if the chat is on its way there; of one with an open question, that
// question. Judged as if the box did not repeat it (#asks), or it would come and go by turns: at its end the chat makes room for
// that, further up it does not move.
export function isInSight(id) {
  const node = nodes.get(id)?.node, box = (node?.querySelector(".asked") || node)?.getBoundingClientRect();
  const bottom = box && box.bottom + (follow ? $("asks").offsetHeight - (log.scrollHeight - log.scrollTop - log.clientHeight) : 0);
  // Nor by the strip of the phone that says why there is no line: that comes and goes.
  return Boolean(box) && bottom > edge() - (document.getElementById("strip")?.offsetHeight || 0) + 20 && bottom < $("form").getBoundingClientRect().top;
}
// How far it is to the end of the chat.
export const toTheEnd = () => (follow ? 0 : last === null ? log.scrollHeight - log.scrollTop - log.clientHeight : Infinity);
const nodeOf = (id) => flow.querySelector(`li[data-id="${id}"]`) || nodes.get(id)?.node;
// Whether any of it is in the window.
export function isInView(id) {
  const box = nodeOf(id)?.getBoundingClientRect();
  return Boolean(box) && box.bottom > edge() && box.top < $("form").getBoundingClientRect().top;
}
// Whether its beginning is, so that it counts as seen.
export function isBegun(id) {
  const top = nodeOf(id)?.getBoundingClientRect().top;
  return top > edge() - 20 && top < $("dock").getBoundingClientRect().top - 60;
}
export function aimAt(id) {
  if (id === aimed) return;
  nodes.get(aimed)?.node.classList.remove("aimed");
  aimed = id;
  nodes.get(aimed)?.node.classList.add("aimed");
}
export const newSince = () => newFrom;
// What came while nobody looked, in this view.
export const newOnes = () => (newFrom === null ? [] : chat.messages.filter((m) => m.news && m.id >= newFrom && inView(m)));
export const markNew = (id) => (newFrom = id);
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
// On from here: to where the new begins as long as that is further down, else to the end. Also if all of it fits there: on that way
// the chat follows when the box below grows.
export function onward() {
  const [m] = sight().news === "below" ? newOnes() : [], mark = nodes.get("new")?.node.getBoundingClientRect().top;
  if (m && !(last === null && mark - toTheEnd() > edge() + 60)) return goTo(m.id, null, true);
  goToEnd();
  glide = last === null && !calm.matches ? Date.now() + 1000 : 0;
  if (last !== null) draw(); else toEnd();
}

// The words that were looked for: what hides them unfolds, and they are selected.
let found = null;
function showWords(node, marks) {
  for (const mark of marks) {
    const texts = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
    while (texts.nextNode()) {
      const text = texts.currentNode, body = text.parentElement.closest(".body, .said"), at = body ? text.data.search(mark) : -1;
      if (at < 0) continue;
      if (body.classList.contains("folded")) body.nextElementSibling.click();
      const range = document.createRange(), to = at + text.data.match(mark)[0].length;
      range.setStart(text, at);
      range.setEnd(text, to);
      getSelection().setBaseAndExtent(text, at, text, to);
      return (found = range);
    }
  }
  return null;
}
// Whether it is those that are marked, and nothing that the owner has marked.
export function areFound() {
  const now = getSelection();
  return Boolean(found) && now.anchorNode === found.startContainer && now.focusNode === found.endContainer && now.anchorOffset === found.startOffset && now.focusOffset === found.endOffset;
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
