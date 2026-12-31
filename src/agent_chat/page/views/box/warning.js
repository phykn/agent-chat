// What the owner hears before a text goes out that is too long, or names somebody who is not there.
import { onPhone, t } from "../../shared/base.js";
import { chat, isGuest, KINDS, PROGRAMS } from "../../shared/chat.js";
import { known, MENTION, QUOTED } from "../../shared/text.js";
import { toWhom } from "../log/items.js";
import { whom } from "./whom.js";

let warned = ""; // the text that the owner has been warned of: sent again as it is, it goes
// How many letters lie between two words.
function apart(a, b) {
  let row = [...Array(b.length + 1).keys()];
  for (let i = 1; i <= a.length; i++) row = row.reduce((next, up, j) => [...next, j ? Math.min(next[j - 1] + 1, up + 1, row[j - 1] + (a[i - 1] !== b[j - 1])) : i], []);
  return row.at(-1);
}
const CALLED = { pickle: /^(pickle|피클)/, muse: /^(muse|뮤즈)/, claude: /^(claude|클로드)/, codex: /^(codex|코덱스)/ };
export function warning(text) {
  const most = 20000;
  if (text.length > most) return t(`Too long: ${text.length.toLocaleString()} characters. One message takes ${most.toLocaleString()}, so split it.`,
    `너무 길어요. 지금 ${text.length.toLocaleString()}자인데, 한 번에 ${most.toLocaleString()}자까지 돼요. 나눠서 보내세요.`);
  // Before the chat is there, no name is known.
  if (warned === text || !chat.loaded) return "";
  const said = text.replace(QUOTED, " "), nicks = Object.keys(chat.nicknames).map((nick) => nick.toLowerCase()), to = whom();
  const names = [...said.matchAll(MENTION)].map((m) => m[1].toLowerCase()).filter((name) => !known.has(name) && !nicks.includes(name) && name !== "owner");
  const korean = [...said.matchAll(/(?<![\p{L}\p{N}_./])@(?=[가-힣])([\p{L}\p{N}_-]+)/gu)].map((m) => m[1]).filter((name) => !nicks.some((nick) => name.startsWith(nick)));
  const unknown = [...new Set([...names, ...korean])];
  if (!unknown.length) return "";
  const kind = KINDS.find((kind) => CALLED[kind].test(unknown[0])), program = PROGRAMS[kind];
  // What names only a Muse or a Pickle that is not connected would reach nobody.
  const isLost = isGuest(kind) && !to.length;
  if (!isLost) warned = text;
  const again = isLost ? "" : t(` If you send it again as it is, it goes ${toWhom(to)}.`, ` 그대로 한 번 더 보내면 ${toWhom(to)} 가요.`);
  if (isGuest(kind)) return t(`${program} is not connected. Connect it ${onPhone ? "on your Mac" : "in Settings"}, or take its name out.`, `${program}: 연결돼 있지 않아요. ${onPhone ? "Mac" : "설정"}에서 연결하거나, 이름을 빼고 보내세요.`) + again;
  if (kind) return t(`No ${program} is in the chat. Say “join the chat” there${onPhone ? " on your Mac" : ""}, or take the name out.`, `${program}: 채팅에 없어요. ${onPhone ? "Mac의 " : ""}거기서 “채팅 들어가”라고 하거나, 이름을 빼고 보내세요.`) + again;
  const [meant] = [...chat.agents.map((a) => a.name), ...nicks].filter((name) => apart(unknown[0], name) <= (name.length > 4 ? 2 : 1)).sort((a, b) => apart(unknown[0], a) - apart(unknown[0], b));
  return t(`Nobody here is named ${unknown.map((name) => "@" + name).join(", ")}.${meant ? ` Did you mean @${meant}?` : ""}`,
    `${unknown.map((name) => "@" + name).join(", ")}: 이런 이름은 없어요.${meant ? ` 혹시 @${meant}인가요?` : ""}`) + again;
}
