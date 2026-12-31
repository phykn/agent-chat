// The question, or the message that is answered, as it stands above the box; and the buttons under an open question.
import { ago, el, icon, onPhone, press, t, words } from "../../shared/base.js";
import { chat, isOpen, kindOf } from "../../shared/chat.js";
import { plain, plainLines, question, shown } from "../../shared/text.js";
import { answer, drop } from "./box.js";
import { face } from "../list.js";
import { goAside } from "../log/log.js";
import { itemsOf, strip } from "../pictures/tiles.js";

const titleOf = (m) => (isOpen(m.id) ? t(`${m.sender} asks`, `${m.sender}의 질문`) : t(`Answering ${m.sender}`, `${m.sender}의 글에 답하기`));
export function lineTo(m) {
  const asked = isOpen(m.id) && question(shown(m))[1];
  return press("ask line-to", "", () => goAside(m.id), face(m.sender, isOpen(m.id) ? "asks" : "", kindOf(m.sender, m)),
    el("span", "", el("b", "", chat.view === m.sender && isOpen(m.id) ? t("Question", "질문") : titleOf(m)), " ", plain(asked ? { ...m, text: asked, to: ["-"] } : m)), icon("right"));
}
export function about(m, isAim, others) {
  const asks = isOpen(m.id), [before, asked, after] = asks ? question(shown(m)) : ["", "", ""], part = (text) => ({ ...m, text, to: ["-"] });
  // The time changes by itself, which VoiceOver need not say.
  const time = el("span", "when", ago(m.at));
  time.ariaHidden = "true";
  const title = el("div", "title", el("b", "", titleOf(m)), time,
    others > 0 && asks && el("span", "", onPhone ? t(`${others} more`, `${others}개 더`) : t(`${others} more after this`, `질문이 ${others}개 더 있어요`)));
  const first = asked && plain(part([before, after].join("\n"))), lines = plainLines(asked ? part(asked) : m);
  const say = el("div", "words", title, ...(asks ? [first && el("p", "", ...words(first)), el("div", "q", ...(lines.length ? lines : [plain(m)]).map((line) => el("p", "", ...words(line))))]
    : [el("p", "", ...words(plain(m)))]));
  say.title = t("Show in Chat", "대화에서 보기");
  say.onclick = () => getSelection().isCollapsed && goAside(m.id);
  return el("div", "ask" + (asks ? "" : " quote"), face(m.sender, asks ? "asks" : "", kindOf(m.sender, m)),
    el("div", "", say, asks && strip(itemsOf([m]), { high: 72, most: 7 }), asks && choices(m, isAim)));
}
// What can be done with an open question: the same in the chat and above the box. isAim: the box answers it already.
export function choices(m, isAim) {
  // The Mac has its cursor in the box already. On a phone this brings up the keyboard. The second click of two would meet the next
  // question.
  return el("div", "quick", (!isAim || onPhone) && press("btn to-answer", "", () => answer(m), t("Answer", "답하기")),
    press("btn quiet", t("Takes the question away without an answer", "답하지 않고 질문을 치워요"), (e) => e.detail < 2 && drop(m), t("No Answer", "답 안 하기")));
}
