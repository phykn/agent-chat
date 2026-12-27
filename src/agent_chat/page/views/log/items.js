// How each kind of block looks.
import { atWork, copyButton, dayOf, el, icon, KO, many, noteText, onPhone, press, t, timeOf, timesOf, words } from "../../shared/base.js";
import { agent, chat, HUB, isOpen, kindOf } from "../../shared/chat.js";
import { gist, known, lead, markdown, named, picks, plain, question, said, shown } from "../../shared/text.js";
import { answer, choices } from "../box/box.js";
import { face, faceOf } from "../list.js";
import { draw, goAside, hold, toggle } from "./log.js";
import { itemsOf, remote, strip } from "../pictures/tiles.js";
import { show } from "../pictures/viewer.js";

/* One block of each kind: sig tells whether it changed, update changes what is there instead of making it anew */
export const item = (cls, slot, ...kids) => el("div", "item " + cls, slot || el("span"), el("div", "in", ...kids));
export const toWhom = (to) => (!to.length || to.includes("all") ? t("to everyone", "모두에게") : t("to " + to.join(", "), to.join(", ") + "에게"));
const looks = (m) => (m.pictures || []).map((p) => p.copy || "?").join() + (m.links || 0);
const article = (node, m, name = m.sender) => {
  node.setAttribute("role", "article");
  node.ariaLabel = `${name}, ${timeOf(m.at)}`;
  node.dataset.id = m.id;
  return node;
};

export const KINDS = {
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
export const whole = new Set(); // long texts that the owner has unfolded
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
export const unfolded = new Map(); // key of an opened talk -> how many of its first messages are left out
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

export const PAGE = 40;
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
