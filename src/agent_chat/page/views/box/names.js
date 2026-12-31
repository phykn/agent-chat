// The names that @ offers in the message box.
import { $, el, onPhone, t } from "../../shared/base.js";
import { chat, here, KINDS, PROGRAMS } from "../../shared/chat.js";
import { drawBox, keep, now, openHere, type } from "./box.js";
import { answered } from "./whom.js";
import { face, faceState, stateOf } from "../list.js";

/* What @ offers: each AI by its name, and with the @ those that call several: all of one kind, and everyone. The button that says who
   gets the text offers the same, and nobody in particular. */
const box = $("text"), form = $("form");
let isChoosing = false; // whether the list came with that button
function offers() {
  const nicksOf = (who) => Object.keys(chat.nicknames).filter((nick) => who.every((name) => chat.nicknames[nick].who.includes(name)));
  const several = KINDS.filter((kind) => chat.nicknames[kind]?.who.length > 1);
  return [...(isChoosing && !chat.view ? [{ name: "", nicks: [], title: t("Everyone", "모두"), face: () => face("all"), say: t("All answer, one does the work", "다 같이 답하고, 일은 한\u00a0명이 맡아요") }] : []),
    ...here().map((a) => ({ name: a.name, nicks: [...a.aliases, ...nicksOf([a.name])], face: () => face(a.name, faceState(a)), // That one comes when it is called is nothing to say of each.
      say: a.state === "listening" && !a.note ? "" : stateOf(a).split(/[,.]/)[0] })),
    ...several.map((kind) => ({ name: kind, isMany: true, nicks: nicksOf(chat.nicknames[kind].who), face: () => face(kind, "", kind), say: t(`All ${chat.nicknames[kind].who.length} of ${PROGRAMS[kind]}`, `${PROGRAMS[kind]} ${chat.nicknames[kind].who.length}명 모두`) })),
    { name: "all", isMany: true, nicks: [t("everyone", "모두")], face: () => face("all"), say: t("Each of them has to answer", "한\u00a0명도 빠짐없이 답해요") }];
}
let picked = 0;
const wordAt = () => box.value.slice(0, box.selectionStart).match(/(?:^|\s)@([\p{L}\p{N}_-]*)$/u)?.[1];
function suggest() {
  const word = isChoosing ? "" : wordAt()?.toLowerCase(), list = $("suggest");
  const found = word === undefined ? [] : offers().filter((one) => [one.name, ...one.nicks].some((name) => name.toLowerCase().startsWith(word)));
  list.hidden = !found.length;
  picked = 0;
  list.replaceChildren(...found.map((one, i) => {
    const li = el("li", "", one.face(), el("b", "", one.title || (one.isMany ? "@" : "") + one.name), el("span", "", one.say));
    li.id = "pick-" + one.name;
    li.setAttribute("role", "option");
    li.ariaSelected = String(!i);
    li.onmousedown = (e) => {
      e.preventDefault();
      pick(one.name);
    };
    return li;
  }));
  list.scrollTop = 0;
  // On the phone it lies over the question, right above the text, and is as high as there is room.
  if (onPhone) {
    list.style.setProperty("--over", form.offsetHeight + 8 + "px");
    list.style.setProperty("--free", form.getBoundingClientRect().top - 12 + "px");
  }
  if (found.length) box.setAttribute("aria-activedescendant", "pick-" + found[0].name); else box.removeAttribute("aria-activedescendant");
}
// Whoever types names somebody with @ again, whatever the button was for.
export function typed() {
  isChoosing = false;
  suggest();
}
export function closeList() {
  isChoosing = false;
  $("suggest").hidden = true;
}
// With the button the name goes in front, in the place of those that the text calls there so far.
function choose(name) {
  const isAnswer = Boolean(name) && answered()?.sender === name, put = !name || isAnswer || name === chat.view ? "" : `@${name} `;
  const [called] = box.value.match(/^(?:\s*@[\p{L}\p{N}_-]+[,:]?(?:\s+|$))*/u), at = put.length + Math.max(0, box.selectionStart - called.length);
  closeList();
  if (!isAnswer) Object.assign(now(), { re: null, waits: null, left: openHere().map((q) => q.id) });
  box.focus();
  box.setSelectionRange(0, called.length);
  if (put) type(put); else if (called) document.execCommand("delete");
  box.setSelectionRange(at, at);
  keep();
  drawBox();
}
function pick(name) {
  if (isChoosing) return choose(name);
  const word = wordAt();
  if (word === undefined) return;
  // The whole word goes, also what stands after the cursor.
  const rest = box.value.slice(box.selectionStart).match(/^[\p{L}\p{N}_-]*/u)[0];
  box.setSelectionRange(box.selectionStart - word.length - 1, box.selectionStart + rest.length);
  type(`@${name} `);
  closeList();
}
document.addEventListener("selectionchange", () => { if (!$("suggest").hidden && !isChoosing) suggest(); });
box.onblur = closeList;

$("aim").onmousedown = (e) => e.preventDefault();
$("aim").onclick = () => {
  if (!$("suggest").hidden) return closeList();
  box.focus();
  isChoosing = true;
  suggest();
};
// A key that is for the list, while it is open. Returns whether it was.
export function keyInNames(e) {
  const list = $("suggest"), all = [...list.children];
  if (!list.hidden) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      picked = (picked + (e.key === "ArrowDown" ? 1 : all.length - 1)) % all.length;
      all.forEach((li, i) => (li.ariaSelected = String(i === picked)));
      all[picked].scrollIntoView({ block: "nearest" });
      box.setAttribute("aria-activedescendant", all[picked].id);
      return true;
    }
    if (e.key === "Enter" || e.key === "Tab") {
      e.preventDefault();
      pick(all[picked].id.slice(5));
      return true;
    }
    if (e.key === "Escape") {
      e.stopPropagation();
      closeList();
      return true;
    }
  }
  return false;
}
