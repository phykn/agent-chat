// What the page knows of the chat, and its line to the hub. Nothing here draws; whoever does listens with on().
import { ask, dayKey, inApp, keptChat, ms, onPhone, phoneEvents, tell } from "./base.js";
import { known } from "./text.js";

export const HUB = "Agent Chat"; // signs what the hub says by itself
export const chat = {
  messages: [], // the latest ones, without gaps, oldest first
  byId: new Map(),
  posted: new Map(), // the last message of each sender
  answers: new Map(), // message -> who answered it
  more: false, // older ones are still at the hub
  agents: [],
  nicknames: {}, // what else calls somebody: whom (who), and whether it does so without @ at the start of a text (opens)
  questions: [], // that wait for the owner's answer
  settings: {},
  seen: 0, // the last message the owner saw
  view: null, // the agent whose messages are shown, or null for all
  loaded: false,
  current: false, // whether all that the hub has is here
};

const heard = {};
// what: "change" (messages, agents or questions), "message" (one that came now; or the last of several, how many, the first, and that
// they came while there was no line),
// "picture" (a message's pictures changed), "clear", "line" (whether the hub answers), "current" (after that: the chat here is that of
// the hub again), "view".
export const on = (what, act) => (heard[what] ||= []).push(act);
const tellAll = (what, ...facts) => heard[what]?.forEach((act) => act(...facts));

export const agent = (name) => chat.agents.find((a) => a.name === name);
// The four kinds of AI, all on the same level; they only need some order. There is one Pickle and one Muse, with these names;
// of the other two each session is one.
export const PROGRAMS = { pickle: "Pickle", muse: "Muse", claude: "Claude Code", codex: "Codex" };
export const KINDS = Object.keys(PROGRAMS);
export const isGuest = (name) => name === "pickle" || name === "muse";
// m: its message, which says so if it is from Codex. One that has left the list is known by its last message.
export const kindOf = (name, m = agent(name) || chat.byId.get(chat.posted.get(name))) => (isGuest(name) ? name : m?.kind || "claude");
// Folded up in the list: those that the owner has sent out (out: since when), and those that were not there for a day. @all does not
// open their windows either.
export const isGone = (a) => Boolean(a.out) || !isGuest(a.name) && a.state === "away" && Date.now() - ms(a.seen || 0) > 864e5;
export const here = () => chat.agents.filter((a) => !isGone(a));
export const gone = () => chat.agents.filter(isGone);
export const isOpen = (id) => chat.questions.some((q) => q.id === id);
export const unseen = () => chat.messages.filter((m) => m.news && m.id > chat.seen && !m.seen);

function note(msg) {
  chat.byId.set(msg.id, msg);
  if (msg.reply_to) chat.answers.set(msg.reply_to, new Set(chat.answers.get(msg.reply_to)).add(msg.sender));
}
function take(msg) {
  const had = chat.byId.get(msg.id);
  if (had) {
    // Its pictures may have been copied while the line was broken.
    had.pictures = msg.pictures;
    return false;
  }
  note(msg);
  // Almost always the newest; one that crossed another on the way still finds its place.
  let at = chat.messages.length;
  while (at && chat.messages[at - 1].id > msg.id) at--;
  chat.messages.splice(at, 0, msg);
  chat.posted.set(msg.sender, Math.max(msg.id, chat.posted.get(msg.sender) || 0));
  return true;
}

// Questions that the owner has put away, or wants back (then with the message), as long as the hub does not know of it.
const moved = new Map();
// How often the line has brought how things stand. An answer to what was asked before that is older, and is not taken for it.
let told = 0;
function takeState({ agents, questions, nicknames }) {
  if (agents) {
    // Those of one kind stand in the order they joined.
    chat.agents = [...agents].sort((a, b) => KINDS.indexOf(a.kind) - KINDS.indexOf(b.kind));
    known.clear();
    for (const name of ["all", ...agents.map((a) => a.name)]) known.add(name);
  }
  if (questions) {
    const back = [...moved.values()].filter((m) => m && !questions.some((q) => q.id === m.id));
    chat.questions = [...questions.filter((q) => moved.get(q.id) !== null), ...back].sort((a, b) => a.id - b.id);
  }
  if (nicknames) chat.nicknames = nicknames;
}

// Returns those of its messages that are new here.
function takeChat(said) {
  const fresh = said.messages.filter(take);
  if (!said.joins) chat.more = said.more;
  chat.settings = said.settings;
  // Never more than there is: a chat that came back from a backup may be shorter than what was seen of it.
  chat.seen = Math.min(Math.max(chat.seen, said.seen), chat.messages.at(-1)?.id || 0);
  takeState(said);
  return fresh;
}

// The chat from the hub: at first, and after the line was broken what came meanwhile.
async function load() {
  // From the first of the latest whose pictures were still to come.
  const last = chat.messages.at(-1)?.id, open = chat.messages.slice(-20).find((m) => m.pictures?.some((p) => !p.copy));
  const said = await ask("/api/chat" + (last ? `?after=${open ? open.id - 1 : last}` : ""));
  // Cleared, or more than the page gets at once has come: it starts anew.
  if (last && !said.joins) forget();
  const fresh = takeChat(said), first = !chat.loaded;
  told++;
  // What was seen while there was no line.
  if (chat.seen > said.seen) ask("/api/seen", { id: chat.seen }).catch(() => {});
  // What is still open and what the owner has not seen is there from the start, however long ago it came.
  const from = Math.min(...chat.questions.map((q) => q.id), ...chat.agents.flatMap((a) => a.owes), first && chat.seen ? chat.seen + 1 : Infinity);
  if (chat.more && from < chat.messages[0].id) await older(from);
  chat.loaded = true;
  // One notification for all that came while the line was broken. Before they are drawn: at the end they count as seen.
  const news = fresh.filter((m) => m.news && m.id > chat.seen);
  if (!first && news.length) tellAll("message", news.at(-1), news.length, news[0], true);
  tellAll("change");
}

// What the phone keeps, so that the chat shows at once when its app opens again: the latest messages, as the hub says them.
const KEPT = 500;
export const toKeep = () => (chat.loaded ? JSON.stringify({ messages: chat.messages.slice(-KEPT), more: chat.more || chat.messages.length > KEPT,
  settings: chat.settings, seen: chat.seen, agents: chat.agents, questions: chat.questions, nicknames: chat.nicknames }) : "");

function forget() {
  chat.messages = [];
  chat.byId.clear();
  chat.posted.clear();
  chat.answers.clear();
  chat.questions = [];
  chat.more = false;
  tellAll("clear");
}

// Older messages; with back all of them down to that one. Returns whether any came.
let asking = null;
export function older(back) {
  return asking ||= (async () => {
    const first = chat.messages[0]?.id;
    if (!chat.more || !first) return false;
    const said = await ask(`/api/chat?before=${first}${back ? "&since=" + back : ""}`);
    // Cleared meanwhile.
    if (chat.messages[0]?.id !== first) return false;
    said.messages.forEach(note);
    chat.messages.unshift(...said.messages);
    chat.more = said.more;
    return said.messages.length > 0;
  })().catch(() => false).finally(() => (asking = null));
}

export function setView(name) {
  chat.view = name;
  tellAll("view");
}

export async function refresh() {
  const was = told, agents = await ask("/api/agents");
  if (told === was) takeState({ agents });
  tellAll("change");
}

export async function setting(change) {
  chat.settings = await ask("/api/settings", change);
}

// The owner's message. once: a number of our own for it, so that trying again never posts it twice. isLate: it goes by itself, after
// it has waited for a line. The hub then refuses an answer that is out of date, and nothing leads the owner away from what they read.
// isLate: by itself, after it had to wait. open: whether it answers a question that was open when it was written, or none.
export async function post(text, reply_to, once, isLate, open = true) {
  const was = told, said = await ask("/api/chat", { text, reply_to, once, late: Boolean(isLate && open) });
  const { agents, questions, nicknames, ...msg } = said;
  if (told === was) takeState(said);
  if (take(msg) && !isLate) tellAll("message", msg, 1, msg);
  tellAll("change");
  return msg;
}

// The owner does not want to answer it, or does after all (isBack). Without a line the hub hears of it as soon as there is one again.
export function putAway(m, isBack) {
  moved.set(m.id, isBack ? m : null);
  takeState(chat);
  tellAll("change");
  sayMoved();
}
const sayMoved = () => moved.forEach((m, id) => ask("/api/question/drop", { id, undo: Boolean(m) }).then(() => moved.get(id) === m && moved.delete(id), () => {}));
on("line", (isUp) => isUp && sayMoved());

// The owner has seen these. The hub keeps one number, up to which all is seen; so what was seen in one view while another still
// has something new is known only here.
export function saw(msgs) {
  for (const m of msgs) m.seen = true;
  const last = chat.messages.at(-1)?.id;
  if (!(last > chat.seen) || unseen().length) return;
  chat.seen = last;
  ask("/api/seen", { id: last }).catch(() => {});
}

export const dayOfMessage = (m) => (m.day ||= dayKey(m.at));

function listen() {
  const events = onPhone ? phoneEvents : new EventSource("/api/events");
  // What comes while the chat loads waits, so that all stand in order.
  let ready = Promise.resolve();
  const get = async () => {
    for (let wait = 500; ; wait = Math.min(wait * 2, 8000)) {
      try {
        await load();
        break;
      } catch (e) {
        // Refused: without the app's key nothing here will ever answer.
        if (e.status === 403 && inApp) return tell({ reload: true });
        if (events.readyState !== EventSource.OPEN) return;
        await new Promise((done) => setTimeout(done, wait));
      }
    }
    chat.current = true;
    tellAll("current");
  };
  events.onopen = () => {
    chat.current = false;
    tellAll("line", true);
    ready = get();
  };
  events.onerror = () => {
    chat.current = false;
    tellAll("line", false);
    // While it only connects anew the browser goes on by itself. Refused, it has given up.
    if (events.readyState !== EventSource.CLOSED) return;
    if (inApp) tell({ reload: true });
    else setTimeout(listen, 3000);
  };
  events.onmessage = async (event) => {
    await ready;
    const said = JSON.parse(event.data);
    if (said.cleared) return forget(), tellAll("change");
    if (said.pictures) {
      const msg = chat.byId.get(said.pictures.id);
      if (msg) {
        msg.pictures = said.pictures.pictures;
        tellAll("picture", msg);
      }
    }
    // Read on the owner's other screen.
    if (said.seen > chat.seen) chat.seen = said.seen;
    if (said.agents || said.questions) told++;
    takeState(said);
    if (said.message && take(said.message)) tellAll("message", said.message, 1, said.message);
    tellAll("change");
  };
}

export function start() {
  const kept = keptChat();
  if (kept) {
    takeChat(JSON.parse(kept));
    chat.loaded = true;
    tellAll("change");
  }
  listen();
}
