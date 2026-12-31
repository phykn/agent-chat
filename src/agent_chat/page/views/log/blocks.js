// What stands in the log and in which order: messages, days, what is new, and what agents tell each other in one block for each
// pair. Draws nothing.
import { lasting, ms, noteText, onPhone, t } from "../../shared/base.js";
import { chat, dayOfMessage, HUB, isGone, isGuest, isOpen, PROGRAMS } from "../../shared/chat.js";
import { isShut, isSlow } from "../list.js";

/* What stands in the log */
// What the owner says to nobody in particular is for everyone.
export const inView = (m) => !chat.view || m.sender === chat.view || m.to.includes(chat.view) || m.to.includes("all") || m.sender === "owner" && !m.to.length;
// What names no agent is for the owner, also where the hub sends no notification for it.
export const isForOwner = (m) => m.sender !== "owner" && (m.news || !m.to.length);
export let newFrom = null; // the first message that came while the owner was away
export const newSince = () => newFrom;
export const markNew = (id) => (newFrom = id);
// What came while nobody looked, in this view.
export const newOnes = () => (newFrom === null ? [] : chat.messages.filter((m) => m.news && m.id >= newFrom && inView(m)));

export function blocks() {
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
export const holds = (b, id) => b.m?.id === id || Boolean(b.list?.some((m) => m.id === id));
export const idOf = (b) => b?.m?.id ?? b?.list?.[0].id;
// What goes on before the first loaded message is not whole yet: blocks count from the one after the first that ends all talks.
export const firstWhole = (all) => (chat.more ? Math.max(0, Math.min(all.length - 1, all.findIndex((b, i) => i > 0 && !b.list && b.kind !== "new") + 1)) : 0);

/* How it stands with what the owner wrote: by message, [text, whether the owner has to do something] */
const LONG_AWAY = t("not called, as it was away for days. Call it by name", "며칠째 안 와서 @all로는 안 불렀어요. 이름으로 부르면 와요");
const NOT_HERE = (a) => (isGuest(a.name) ? t("not here. It gets this when it is back", "지금 없어요. 돌아오면 받아요")
  : isShut(a) ? t(`closed. Open the conversation again in Codex${onPhone ? " on your Mac" : ""}, and it gets this`, `닫혀 있어요. ${onPhone ? "Mac의 " : ""}Codex에서 이 대화를 다시 열면 받아요`)
  : t(`not here. Say “join the chat” in its ${PROGRAMS[a.kind]}${onPhone ? " on your Mac" : ""}, and it gets this`, `지금 없어요. ${onPhone ? "Mac의 " : ""}그 ${PROGRAMS[a.kind]}에서 “채팅 들어가”라고 하면 받아요`));
const CALLS_FOR = 6e5; // so long the hub calls the others for what somebody has answered already (TALK_MINUTES)
export function receipts() {
  const out = new Map(), told = new Set(), inChat = chat.agents.filter((a) => !a.out);
  // Whether an AI told the owner something later without naming a message, and whether one has answered what they said to everyone later.
  let reported = false, hasGoneOn = false;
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
    const stands = (a) => (a.out ? read(a) ? [t("removed from the chat, so no answer will come", "내보내서 답이 오지 않아요")] : [t("removed from the chat. It gets this once you bring it back", "내보낸 AI예요. 다시 부르면 받아요"), true]
      : read(a) ? a.state !== "working" && isLate && owes(a) ? [waits, true] : [t("read", "읽음")]
      : a.note ? [noteText(a.note), true] : a.state === "away" && !a.opens ? [NOT_HERE(a), true] : m.to.includes("all") && isGone(a) && !a.waits ? [LONG_AWAY, true]
      : isSlow(a) && a.state === "listening" ? [t("comes within 5 minutes", "5분 안에 와요")] : [t("not read yet", "아직 안 읽음")]);
    if (!m.to.length) {
      // For everyone. Once somebody has answered, it says only whether the others come as well.
      const hasAnswer = chat.answers.has(m.id), isAnswered = hasAnswer || hasGoneOn && !inChat.some(owes);
      hasGoneOn ||= hasAnswer;
      if (!m.asks || age > (isAnswered ? CALLS_FOR : 864e5) || reported) continue;
      const took = inChat.filter((a) => read(a) && m.id > a.began || owes(a)), those = inChat.filter((a) => took.includes(a) || a.state !== "away" && m.id > a.began);
      const isRead = took.length < those.length ? [t(`read by ${took.length} of ${those.length}`, `${those.length}명 중 ${took.length}명 읽음`)] : [t("read", "읽음")];
      if (isAnswered && took.length === those.length) continue;
      out.set(m.id, [took.length ? isAnswered || !isLate || took.some((a) => a.state === "working") ? isRead : [waits + t(". Ask one of them by name", ". 한\u00a0명을 이름으로 불러 보세요"), true]
        : inChat.some((a) => a.state !== "away") ? [t("not read yet", "아직 안 읽음")]
        : inChat.some((a) => a.opens) ? [t("Their windows are closed. Call one of them by name", "창이 닫혀 있어요. 한\u00a0명을 이름으로 불러 보세요"), true]
        : [t("No AI is here now. The next one that joins gets this", "지금 AI가 없어요. 들어오면 받아요"), true]]);
      continue;
    }
    const all = m.to.includes("all"), asked = (all ? inChat : chat.agents).filter((a) => (all || m.to.includes(a.name)) && (m.id > a.began || !all && !read(a) || owes(a)));
    // What somebody has not read says so under each message; what it has read, only under the latest that waits for it.
    const open = asked.filter((a) => (!read(a) || !told.has(a.name) && (owes(a) || !done(a))) && (age < 864e5 || !read(a) || owes(a)));
    open.forEach((a) => told.add(a.name));
    if (open.length > 3) out.set(m.id, [[t(`read by ${asked.filter(read).length} of ${asked.length}`, `${asked.length}명 중 ${asked.filter(read).length}명 읽음`)]]);
    else out.set(m.id, open.map((a) => (asked.length > 1 ? [`${a.name}: ${stands(a)[0]}`, stands(a)[1]] : stands(a))));
  }
  return out;
}
