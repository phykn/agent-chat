// What all sheets that connect something have in common: steps, a field for a key, links, and what went wrong.
import { ask, el, icon, press, t, words } from "../../shared/base.js";
import { refresh } from "../../shared/chat.js";
import { face } from "../list.js";
import { closeAll, closing, done, foot, sheet } from "./sheet.js";

/* Connecting Muse or Pickle. It takes two steps, and the hub knows which is done: the sheet looks there again and again and goes
   on by itself. now(link) says where it stands: at (the step), look (changes when it has to be drawn anew), and what to draw. */
export function connecting({ path, title, lead, names, now, closed }) {
  const problem = el("p", "problem"), list = el("ol", "way", ...names.map((name) => el("li", "", el("b", "", name), el("div", "do"))));
  const end = el("div", "end"), buttons = foot();
  closeAll();
  const node = sheet("", title, el("p", "lead", ...words(lead)), list, end, buttons);
  let timer, drawn;
  const look = async () => {
    clearTimeout(timer);
    let link;
    try { [link] = await Promise.all([ask(path), refresh()]); } catch {}
    const what = link && await now(link, act);
    if (!node.open) return;
    if (what) {
      const { at, look: how, body = [], after = [], left = [] } = what;
      const key = JSON.stringify([at, how]);
      if (key !== drawn) {
        drawn = key;
        const isDone = at === names.length, had = document.activeElement;
        [...list.children].forEach((li, i) => {
          li.className = i < at ? "ok" : i === at ? "now" : "";
          li.lastChild.replaceChildren(...(i === at ? [problem, ...body] : []));
        });
        end.replaceChildren(...(isDone ? [problem, ...after] : []));
        buttons.replaceChildren(...left, isDone ? done() : press("btn", "", closing, t("Close", "닫기")));
        if (had?.isConnected && node.contains(had)) had.focus();
      }
    }
    clearTimeout(timer);
    timer = setTimeout(look, what ? 1200 : 2500);
  };
  // Does what a button stands for, then looks where that led.
  const act = (work, during) => async (e) => {
    const button = e.currentTarget, word = button.textContent;
    clearTimeout(timer);
    button.disabled = true;
    if (during) button.textContent = during;
    problem.replaceChildren();
    try { await work(); } catch (error) { problem.replaceChildren(icon("alert"), el("span", "", ...words(error.message))); }
    button.disabled = false;
    button.textContent = word;
    if (node.open) look();
  };
  node.addEventListener("close", () => {
    clearTimeout(timer);
    closed?.();
    refresh().catch(() => {});
  });
  look();
  return node;
}
export function secret(name) {
  const box = el("input");
  box.type = "password";
  box.placeholder = box.ariaLabel = name;
  box.autocomplete = "off";
  box.spellcheck = false;
  box.onkeydown = (e) => { if (e.key === "Enter") box.nextElementSibling.click(); };
  return box;
}
export const link = (url, name) => {
  const a = el("a", "", name);
  a.href = url;
  a.target = "_blank";
  a.rel = "noreferrer";
  return a;
};
export const numbered = (...lines) => el("ol", "", ...lines.map((line) => el("li", "", ...[line].flat().flatMap((part) => (typeof part === "string" ? words(part) : part)))));
export const state = (name, text) => el("p", "state", face(name), el("span", "", ...words(text)));
export const wrong = (text) => el("p", "problem", icon("alert"), el("span", "", ...words(text)));
