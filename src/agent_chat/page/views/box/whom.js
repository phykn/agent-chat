// Whom a text goes to: the names that it calls, the message that it answers, or the view that it is written in.
import { $ } from "../../shared/base.js";
import { chat } from "../../shared/chat.js";
import { known, MENTION, QUOTED } from "../../shared/text.js";
import { now } from "./box.js";

const box = $("text");
const safe = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
// The names in a text, read as the hub reads them. A nickname may mean several, and some call somebody without @ too if they
// open the text.
export function namesIn(text, mayOpen = true) {
  const said = text.replace(QUOTED, " "), out = new Set([...said.matchAll(MENTION)].map((m) => m[1].toLowerCase()).filter((name) => known.has(name)));
  mayOpen &&= !out.size;
  for (const [nick, { who, opens }] of Object.entries(chat.nicknames)) {
    const end = /[\x00-\x7f]$/.test(nick) ? "(?![a-z0-9_-])" : "";
    if (new RegExp(`(?<![\\p{L}\\p{N}_@])@${safe(nick)}${end}`, "iu").test(said)
      || mayOpen && opens && new RegExp(`^\\s*${safe(nick)}[야아님]?(?![\\p{L}\\p{N}_'’-]|\\.[\\p{L}\\p{N}_])`, "iu").test(said)) who.forEach((name) => out.add(name));
  }
  return [...out];
}
// The message that is answered, if it is one.
export const answered = () => chat.byId.get(now().re);
// Whom the text goes to; empty: everyone.
export function whom() {
  const named = namesIn(box.value), re = answered();
  if (named.includes("all")) return ["all"];
  // Aimed at a question only by itself, it goes to another as soon as the owner names one.
  if (re && !(now().auto && named.length && !named.includes(re.sender))) return [...new Set([re.sender, ...named])];
  return chat.view ? [...new Set([chat.view, ...named])] : named;
}
