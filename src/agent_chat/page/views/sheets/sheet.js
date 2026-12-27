// A sheet over the page: how it opens and closes, and the one that asks before something is lost.
import { $, calm, el, onPhone, press, t, tell, words } from "../../shared/base.js";

// The app around the page darkens its edges along with it.
const isOpen = () => Boolean(document.querySelector("dialog[open]:not(.closing)"));
const sayOpen = () => tell({ sheet: isOpen(), shade: isOpen() ? "sheet" : "" });
export function sheet(cls, title, ...kids) {
  const node = el("dialog", cls, el("h2", "", title), ...kids);
  node.ariaLabel = title;
  node.addEventListener("close", () => {
    node.remove();
    sayOpen();
    if (!onPhone && document.activeElement === document.body) $("text").focus();
  });
  // A click beside it closes it, unless something is being typed into it.
  node.onmousedown = (e) => {
    const box = node.getBoundingClientRect();
    if (e.target === node && !node.querySelector(".key") && (e.clientX < box.left || e.clientX > box.right || e.clientY < box.top || e.clientY > box.bottom)) fade(node);
  };
  node.oncancel = (e) => {
    e.preventDefault();
    fade(node);
  };
  // The sheet itself takes the focus, so that no button looks chosen; Enter presses the blue one.
  node.tabIndex = -1;
  node.onkeydown = (e) => { if (e.key === "Enter" && e.target === node) node.querySelector(".foot .go")?.click(); };
  document.body.append(node);
  node.showModal();
  node.focus();
  node.scrollTop = 0; // showModal goes to the first button, which may stand at the end
  sayOpen();
  return node;
}
export const closeAll = () => document.querySelectorAll("dialog[open]").forEach((node) => node.close());
// How the owner closes one: it fades away.
function fade(node, answer) {
  if (calm.matches) return node.close(answer);
  node.classList.add("closing");
  sayOpen();
  setTimeout(() => node.close(answer), 150);
}
export const closing = (e) => fade(e.currentTarget.closest("dialog"));
export const foot = (...kids) => el("div", "foot", ...kids);
export const done = () => press("btn go", "", closing, t("Done", "완료"));

// Asks before something is lost. Stands on another sheet if one is open.
export function sure(title, text, word) {
  return new Promise((answer) => {
    // On the phone the button that loses something may come up right under the finger, and the second tap of two is no answer.
    const since = Date.now(), yes = () => (onPhone && Date.now() - since < 500 ? undefined : fade(node, "yes"));
    const node = sheet("sure", title, el("p", "lead", ...words(text)), foot(press("btn", "", closing, t("Cancel", "취소")), press("btn bad", "", yes, word)));
    node.addEventListener("close", () => answer(node.returnValue === "yes"));
  });
}

/* The four AIs, each in the same way: what it is or how it stands, and one button for the next step */
