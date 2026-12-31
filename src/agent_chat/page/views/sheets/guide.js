// How to use it, and how the four AIs are connected. All sheets are written for somebody who sees this for the first time.
import { $, copyText, el, logo, noteText, onPhone, press, ring, t, words } from "../../shared/base.js";
import { chat, isGuest, KINDS, PROGRAMS, setView } from "../../shared/chat.js";
import { letGo, type } from "../box/box.js";
import { isSlow } from "../list.js";
import { closeOver } from "../search.js";
import { connectMuse } from "./muse.js";
import { connectPickle } from "./pickle.js";
import { closeAll, done, foot, sheet } from "./sheet.js";

const JOIN = t("join the chat", "채팅 들어가"), SHOWN = JOIN.replaceAll(" ", "\u00a0"); // in one piece where it is read
const ASKS = t("If it asks for permission, choose “don't ask again”.", "허락을 물으면 “don't ask again”을 고르세요.");
// Whether its window may be closed: that differs, and nobody would guess it.
const STAYS = {
  claude: t("You may close its window: call it by name, and it comes.", "창은 닫아도 돼요. 이름으로 부르면 와요."),
  codex: t("Keep it open: closed, it cannot answer.", "닫으면 답하지 못하니 열어 두세요."),
};
const ON_MAC = onPhone ? [" on your Mac", "Mac에서 "] : ["", ""];
const WHAT = {
  pickle: t("An AI for errands such as bookings. Connect it once, with a free Cloudflare account.", "예약 같은 심부름을 하는 AI예요. 무료 Cloudflare 계정으로 한\u00a0번만 연결하면 돼요."),
  muse: t("Meta's AI, which also draws. Connect it once, with your phone.", "Meta의 AI예요. 그림도 그려요. 핸드폰으로 한\u00a0번만 연결하면 돼요."),
  claude: t(`Anthropic's AI for code. Open it${ON_MAC[0]} and write “${SHOWN}”. ${ASKS} ${STAYS.claude}`, `코드를 짜는 Anthropic의 AI예요. ${ON_MAC[1]}열어서 “${SHOWN}”라고 쓰세요. ${ASKS} ${STAYS.claude}`),
  codex: t(`OpenAI's AI for code. Open it${ON_MAC[0]} and write “${SHOWN}”. ${ASKS} ${STAYS.codex}`, `코드를 짜는 OpenAI의 AI예요. ${ON_MAC[1]}열어서 “${SHOWN}”라고 쓰세요. ${ASKS} ${STAYS.codex}`),
};
// How a Muse or a Pickle that is connected stands.
export const stands = (a) => (a.out ? t("Connected, but not in the chat: you removed it. To bring it back, open “Not in the chat” at the end of the list.", "채팅에서 내보냈어요. 다시 부르려면 목록 맨 아래에서 “채팅에 없는 AI”를 누르세요.")
  : a.note ? noteText(a.note) + "." : isSlow(a) ? t("Connected. Write to it, and it comes within 5 minutes.", "연결됐어요. 글을 쓰면 5분 안에 와요.")
  : t("Connected. Write to it, and it comes right away.", "연결됐어요. 글을 쓰면 바로 와요."));
function row(kind) {
  const [a] = chat.agents.filter((a) => a.kind === kind), names = chat.agents.filter((a) => a.kind === kind && a.state !== "away").map((a) => a.name).join(", ");
  if (!isGuest(kind)) return [kind, names ? t(`Here now: ${names}. For another, write “${SHOWN}” in its window.`, `지금 있어요: ${names}. 더 부르려면 ${onPhone ? "Mac의 " : ""}다른 창에도 “${SHOWN}”라고 쓰세요.`) + " " + STAYS[kind] : WHAT[kind], t("Copy", "복사")];
  return [kind, a && (kind !== "muse" || a.paired) ? stands(a) : WHAT[kind] + (onPhone ? t(" Do that on your Mac.", " 연결은 Mac에서 해요.") : ""), !a || kind === "muse" && !a.paired ? t("Connect", "연결") : kind === "pickle" && !a.seen ? t("Show Invitation", "초대장 보기") : t("Connection", "연결 보기")];
}
function copyJoin(e) {
  const button = e.currentTarget;
  copyText(JOIN);
  button.textContent = t("Copied", "복사됨");
  setTimeout(() => (button.textContent = t("Copy", "복사")), 1500);
}
export function drawRows(list) {
  const rows = KINDS.map(row), look = JSON.stringify(rows);
  if (list.dataset.look === look) return;
  list.dataset.look = look;
  const line = (name, mark, title, text, word, act) => el("li", name, el("span", "tile", mark), el("span", "", el("b", "", title), el("small", "", ...words(text))), act && press("btn", "", act, word));
  const say = line("", ring("", { dot: true }), t("Say something", "말 걸기"), t("Write in the box below the chat, and everyone gets it. For just one, " + (onPhone ? "tap its name under “AIs”." : "click its name on the left."), "대화 아래 칸에 쓰면 모두가 받아요. 한\u00a0명에게만 쓰려면 " + (onPhone ? "AI 메뉴" : "왼쪽") + "에서 이름을 누르세요."), t("Try It", "써 보기"), () => {
    closeAll();
    closeOver();
    setView(null);
    // It is no answer to a question that is open.
    while (letGo()) continue;
    $("text").focus();
    if (!$("text").value) type(t("Hello! What are you working on?", "안녕하세요! 지금 무슨 일을 하고 있나요?"));
  });
  list.replaceChildren(...rows.map(([kind, text, word]) => line(kind, (kind === "claude" || kind === "muse") && logo(kind), PROGRAMS[kind], text, word, !onPhone && ({ pickle: connectPickle, muse: connectMuse }[kind] || copyJoin))),
    ...(list.classList.contains("guide") ? [say] : []));
}
const rows = (cls = "") => {
  const list = el("ul", "set ais " + cls);
  drawRows(list);
  return list;
};

/* How to use it: in the empty chat, and in a sheet later */
export function openGuide() {
  closeAll();
  sheet("", t("How to Use", "사용법"), rows("guide"), foot(done()));
}
// The same four, to see how they are connected.
export function openAIs() {
  closeAll();
  sheet("", t("Your AIs", "AI 연결"), rows(), foot(done()));
}
// What stands where no message does.
export function drawNothing() {
  const box = $("nothing");
  if (box.hidden) return;
  if (chat.view || chat.messages.length) {
    const say = t(`No messages with ${chat.view} yet.`, `${chat.view}: 아직 나눈 글이 없어요.`);
    if (box.textContent !== say) box.replaceChildren(el("p", "none", say));
  } else if (!box.querySelector(".guide")) {
    box.replaceChildren(el("div", "start", ring("gather", { dot: true }), el("h1", "", t("Bring your AIs into one room", "내 AI들을 한 채팅방에 모으세요")),
      el("p", "lead", el("span", "", t("Write here, and they read it and do the work.", "여기에 쓰면 AI들이 읽고 일해요.")), " ", el("span", "", t("You also see all they tell each other.", "AI끼리 나눈 이야기도 모두 보여요."))), rows("guide")));
  }
}
