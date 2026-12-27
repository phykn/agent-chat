// What of the log is in view.
import { $ } from "../../shared/base.js";
import { newFrom } from "./blocks.js";
import { all, edge, first, flow, follow, isAtEnd, last, log, nodes, placeNow } from "./log.js";

/* What is in view, for the bar above, the box below and what counts as seen */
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
export const nodeOf = (id) => flow.querySelector(`li[data-id="${id}"]`) || nodes.get(id)?.node;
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
