// The text of a message: Markdown to nodes, always as text and never as HTML, and what is read from it.
import { copyButton, el, icon, press, t, words } from "./base.js";

export const known = new Set(["all"]); // the names that call somebody

const IMAGE = /\.(png|jpe?g|gif|webp|avif)(\?\S*)?$/i;
// Text in code or quotes asks nobody and names nobody.
export const QUOTED = /```[\s\S]*?(?:```|$(?![\s\S]))|~~~[\s\S]*?(?:~~~|$(?![\s\S]))|`[^`\n]*`|^[ \t]*>[^\n]*/gm;
export const MENTION = /(?<![A-Za-z0-9_./])@([a-z0-9_-]+)/gi;
// The names that a message opens with: "@muse draw a cat". The AIs call the owner like this when they ask something; on the
// owner's own page it says nothing.
const OPENING = /^\s*(?:@[a-z0-9_-]+[,:]?(?:[ \t]*\n|[ \t]+))+/i;
const TO_OWNER = /^\s*@owner[,:]?(?:[ \t]*\n|[ \t]+)/i;
// A question mark after a word, not the one inside a web address.
const ASKS = /[?\uff1f](?![A-Za-z0-9_/=&%-])/g;

// A bare address ends before Hangul, since Korean writes particles right after it, and before closing punctuation.
const ADDRESS = String.raw`https?:\/\/(?:[^\s<>"()\u3131-\u318E\uAC00-\uD7A3]|\([^\s<>"()]*\))*(?:[^\s<>"().,;:!?\]\u3131-\u318E\uAC00-\uD7A3]|\([^\s<>"()]*\))`;
const INLINE = new RegExp([
  // Stands for a picture that came with the message: its number.
  /\uE000(\d+)\uE001/,
  /(`+)([^`]+?)\2/,
  // Marks that are part of file names stay as they are: __init__.py, *.ts, src/**/*.js. So do those within Korean words.
  /\*\*(?![\s/])((?:`[^`]*`|\*(?!\*)|\*(?=\*\*(?!\*))|[^*`])+?)(?<!\s)\*\*(?!\*)/,
  /(?<![\p{L}\p{N}_/])__(?=[^_]*[^\w])([^_]+?)__(?![\p{L}\p{N}_/]|\.\w)/u,
  /(?<![\p{L}\p{N}_*])\*([^*\s.](?:[^*]*[^*\s])?)\*(?!\w|\.\w)/u,
  /(?<![\p{L}\p{N}_/])_([^_\s][^_]*?)_(?![\p{L}\p{N}_/])/u,
  /~~([^~]+?)~~/,
  /!?\[([^\]]*)\]\(((?:[^\s()]|\([^\s()]*\))+)(?:\s+"[^"]*")?\)/,
  { source: `(${ADDRESS})` },
  /(?<![A-Za-z0-9_.])@([a-z0-9_-]+)/,
].map((part) => part.source).join("|"), "giu");
// Past these a text is shown as it is: nobody reads marks there, and looking for them takes ever longer.
const LONGEST = 5000, DEEPEST = 8;

function link(url, label) {
  if (!URL.canParse(url)) return document.createTextNode(label);
  const a = el("a", "", label);
  a.href = a.title = url;
  a.target = "_blank";
  a.rel = "noreferrer";
  return a;
}

const inFull = (text, with_) => text.replace(/\uE000(\d+)\uE001/g, (_, n) => with_.pictures?.[n]?.path || "");

// Marks within a line. with.pictures: those of the message; with.onPicture opens one; links to pictures are put into with.images.
function inline(text, with_) {
  if (text.length > LONGEST) return [text];
  const out = [];
  let last = 0;
  for (const m of text.matchAll(INLINE)) {
    const [all, picture, , code, bold, bold2, slant, slant2, gone, label, target, url, name] = m;
    let node;
    if (picture !== undefined) {
      const p = with_.pictures?.[picture];
      if (!p) continue;
      node = with_.onPicture ? press("file", "", () => with_.onPicture(p), nameOf(p)) : el("span", "", nameOf(p));
      node.title = p.path;
    } else if (code !== undefined) node = el("code", "", ...words(inFull(code, with_)));
    else if (bold ?? bold2) node = el("strong", "", ...inline(bold ?? bold2, with_));
    else if (slant ?? slant2) node = el("em", "", ...inline(slant ?? slant2, with_));
    else if (gone !== undefined) node = el("del", "", ...inline(gone, with_));
    else if (target !== undefined && !/^https?:/i.test(target)) {
      // A file in the project: its label, with the path in the tooltip. Not code such as a[0](x).
      if (!label || !/[./#]/.test(target) || /\w/.test(text[m.index - 1] || "")) continue;
      node = el("code", "", label.replaceAll("`", ""));
      node.title = target;
    } else if (target !== undefined) {
      node = link(target, label || target);
      if (all.startsWith("!") || IMAGE.test(target)) with_.images?.push(target);
    } else if (url !== undefined) {
      node = link(url, url);
      if (IMAGE.test(url)) with_.images?.push(url);
    } else if (known.has(name?.toLowerCase())) node = el("span", "mention", all);
    else continue;
    const end = m.index + all.length;
    // The signs around <https://…> are marks too.
    const angled = url && text[m.index - 1] === "<" && text[end] === ">" ? 1 : 0;
    out.push(...words(text.slice(last, m.index - angled)), node);
    last = end + angled;
  }
  out.push(...words(text.slice(last)));
  return out;
}

const FENCE = /^\s*(`{3,}|~{3,})[^`]*$/;
const HEAD = /^(#{1,6})\s+(.*)$/;
const RULE = /^\s*([-*_])(\s*\1){2,}\s*$/;
const QUOTE = /^\s*>/;
// Not a date, which Korean writes "12. 24.".
const ITEM = /^(\s*)([-*+]|(?!\d+\.\s+\d{1,2}\.(?:\s|$))\d{1,3}[.)])\s+(.*)$/;
const DIVIDER = /^\s*\|?(\s*:?-+:?\s*\|)+\s*(:?-+:?\s*)?$/; // the row under a table's head
const isTable = (lines, i) => lines[i].includes("|") && DIVIDER.test(lines[i + 1] || "");
// A | inside code, or after a backslash, does not end a cell.
const cells = (row) => row.trim().replace(/^\||(?<!\\)\|$/g, "").split(/(?<!\\)\|(?=(?:[^`]*`[^`]*`)*[^`]*$)/)
  .map((cell) => cell.trim().replaceAll("\\|", "|"));
const indent = (line) => line.match(/^\s*/)[0].length;
const dedent = (line, by) => line.slice(Math.min(by, indent(line)));

// A list. What is indented under an item belongs to it: more text, a code block, another list.
function listBlock(lines, i, with_, depth) {
  const [, lead, mark] = lines[i].match(ITEM);
  const ordered = /\d/.test(mark);
  const list = el(ordered ? "ol" : "ul");
  let expected = parseInt(mark, 10);
  if (ordered) list.start = expected;
  let loose = false;
  while (i < lines.length) {
    const item = lines[i].match(ITEM);
    if (!item || item[1].length < lead.length || /\d/.test(item[2]) !== ordered) break;
    const own = [];
    let by = Infinity;
    for (i++; i < lines.length; i++) {
      let next = i;
      while (next < lines.length && !lines[next].trim()) next++;
      if (next === lines.length || indent(lines[next]) < lead.length + 2) break;
      while (i < next) own.push(lines[i++]);
      by = Math.min(by, indent(lines[i]));
      own.push(lines[i]);
      const fence = lines[i].match(FENCE)?.[1];
      if (fence) while (++i < lines.length) { own.push(lines[i]); if (lines[i].trim().startsWith(fence)) break; }
    }
    // Bullets right under a step belong to it too, indented or not, when the steps go on after them.
    const kind = (line) => line?.match(ITEM)?.[2];
    if (ordered && /^[-*+]$/.test(kind(lines[i]))) {
      let end = i;
      while (end < lines.length && lines[end].trim() && !/\d/.test(kind(lines[end]))) end++;
      let next = end;
      while (next < lines.length && !lines[next].trim()) next++;
      loose ||= parseInt(kind(lines[next]), 10) > parseInt(item[2], 10);
      if (loose) {
        by = Math.min(by, indent(lines[i]));
        own.push(...lines.slice(i, end));
        i = end;
      }
    }
    const li = el("li");
    if (ordered) {
      // 1. 1. 1. counts on; a number that was left out on purpose stays out.
      const number = parseInt(item[2], 10);
      if (number > expected) li.value = expected = number;
      expected++;
    }
    const task = item[3].match(/^\[([ xX])\]\s+(.*)$/);
    if (task) {
      const done = task[1] !== " ", box = el("span", "check" + (done ? " on" : ""), done && icon("check"));
      box.setAttribute("role", "img");
      box.ariaLabel = done ? t("Done", "완료") : t("To do", "할 일");
      li.className = "task";
      li.append(box);
    }
    const parts = markdown([task ? task[2] : item[3], ...own.map((line) => dedent(line, by))].join("\n"), with_, depth + 1);
    if (parts[0]?.tagName === "P") parts.splice(0, 1, ...parts[0].childNodes);
    li.append(...parts);
    list.append(li);
    // Blank lines between items do not end the list.
    let next = i;
    while (next < lines.length && !lines[next].trim()) next++;
    if (next < lines.length && ITEM.test(lines[next])) i = next;
  }
  return [list, i];
}

// The blocks of a text: fences, headings, lists, quotes, tables, rules, paragraphs.
export function markdown(text, with_ = {}, depth = 0) {
  if (depth > DEEPEST) return [el("p", "", text)];
  const out = [], lines = text.replace(/\r\n?/g, "\n").split("\n");
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    let m;
    if ((m = line.match(FENCE))) {
      const code = [];
      for (i++; i < lines.length && !lines[i].trim().startsWith(m[1]); i++) code.push(dedent(lines[i], indent(line)));
      i++;
      if (!code.some((line) => line.trim())) continue;
      const pre = el("pre", "", el("code", "", inFull(code.join("\n"), with_)));
      out.push(el("div", "code", pre, copyButton(() => pre.textContent)));
    } else if (!line.trim()) {
      i++;
    } else if ((m = line.match(HEAD))) {
      out.push(el(`h${Math.min(m[1].length + 2, 5)}`, "", ...inline(m[2], with_)));
      i++;
    } else if (RULE.test(line)) {
      out.push(el("hr"));
      i++;
    } else if (QUOTE.test(line)) {
      const quote = [];
      while (i < lines.length && QUOTE.test(lines[i])) quote.push(lines[i++].replace(/^\s*>\s?/, ""));
      out.push(el("blockquote", "", ...markdown(quote.join("\n"), with_, depth + 1)));
    } else if (isTable(lines, i)) {
      const table = el("table"), sides = cells(lines[i + 1]).map((c) => (/:\s*$/.test(c) ? (/^\s*:/.test(c) ? "center" : "right") : ""));
      const row = (tag, line) => el("tr", "", ...cells(line).map((c, n) => {
        const cell = el(tag, tag === "td" && c.length > 24 ? "text" : "", ...inline(c, with_));
        cell.style.textAlign = sides[n] || "";
        return cell;
      }));
      table.append(row("th", line));
      for (i += 2; i < lines.length && lines[i].trim() && lines[i].includes("|"); i++) table.append(row("td", lines[i]));
      out.push(table);
    } else if (ITEM.test(line)) {
      const [list, next] = listBlock(lines, i, with_, depth);
      out.push(list);
      i = next;
    } else {
      const starts = (next) => FENCE.test(next) || HEAD.test(next) || QUOTE.test(next) || ITEM.test(next) || RULE.test(next);
      const p = el("p", "", ...inline(line, with_));
      for (i++; i < lines.length && lines[i].trim() && !starts(lines[i]) && !isTable(lines, i); i++) p.append(el("br"), ...inline(lines[i], with_));
      out.push(p);
    }
  }
  return out;
}

export const nameOf = (picture) => picture.path.split("/").at(-1);

// The text without the names it opens with, which stand beside it. What is nobody's name stays: "@media print …".
export const said = (msg) => msg.text.replace(OPENING, (names) => (
  [...names.matchAll(MENTION)].every(([, name]) => [...known, "owner", ...msg.to].includes(name.toLowerCase())) ? "" : names));
// The text as it is shown. The pictures stand under it, so a line that is only a path goes, and within a sentence the file's
// name stands for it.
export function shown(msg) {
  let text = said(msg);
  (msg.pictures || []).forEach((picture, n) => {
    const paths = [picture.path, picture.path.replace(/^\/Users\/[^/]+/, "~")].map((path) => path.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|");
    const alone = `(?:!?\\[[^\\]\\n]*\\]\\(<?(?:${paths})>?\\)|[\`"'<]?(?:${paths})[\`"'>]?)`;
    text = text.replace(new RegExp(`^[ \\t]*(?:[-*+][ \\t]+|\\d{1,3}[.)][ \\t]+)?${alone}[ \\t]*(?:\\n|$(?![\\s\\S]))`, "gm"), "")
      .replace(new RegExp(alone, "g"), `\uE000${n}\uE001`);
  });
  return text.trim();
}

// The same without marks, in one line or in lines of its own.
const BLOCKS = /```[\s\S]*?(```|$(?![\s\S]))/g;
const flat = (text, msg) => named(text, msg).split("\n").filter((line) => !DIVIDER.test(line) && !RULE.test(line)).join("\n")
  .replace(/!?\[([^\]]*)\]\([^)\s]*\)/g, "$1").replace(/^\s*(?:[-+*]|#{1,6}|>)\s+(?:\[[ x]\]\s+)?/gim, "").replace(/[*`|]|~~/g, "").replace(/\s+/g, " ").trim();
export const named = (text, msg) => text.replace(/\uE000(\d+)\uE001/g, (_, n) => nameOf(msg.pictures[n]));
export const plain = (msg) => flat(shown(msg).replace(BLOCKS, " "), msg) || (msg.pictures || []).map(nameOf).join(", ")
  || shown(msg).split("\n").find((line) => line.trim() && !FENCE.test(line)) || "";
export const plainLines = (msg) => shown(msg).replace(BLOCKS, " ").split("\n").map((line) => flat(line, msg)).filter(Boolean);
// What stands of it where there is little room: what it asks comes first then, since that is mostly its end.
export function inShort(msg, room) {
  const all = plain(msg), [before, asked, after] = question(shown(msg));
  return all.length <= room || !asked ? all : [asked, before, after].filter(Boolean).map((text) => plain({ ...msg, text })).join(" ");
}

const END = /[.!?…。？！]["'”’)\]]*(?=\s|$(?![\s\S]))/g;
export function firstSentence(text) {
  END.lastIndex = 0;
  const end = END.exec(text);
  return (end ? text.slice(0, END.lastIndex) : text).trim();
}
// What a text is about: its first sentence, but not a greeting or a short exclamation before it.
export function gist(text) {
  const first = firstSentence(text), rest = text.slice(first.length).trim();
  return rest && wide(first) < 14 && (NODS.test(first) || first.endsWith("!")) ? gist(rest) : first;
}
// Whether the marks in it are complete, so that it can stand alone.
const isWhole = (text) => ["**", "`", "__", "~~"].every((mark) => text.split(mark).length % 2) && text.split("[").length === text.split("]").length;
const wide = (text) => [...text].reduce((sum, c) => sum + (c > "\u2e7f" ? 1 : 0.56), 0);
const PLAIN_LINE = (line) => line.trim() && ![FENCE, HEAD, QUOTE, ITEM, RULE].some((mark) => mark.test(line)) && !line.includes("|");
// Not "네 번째" (the fourth), "예쁜" or "응답".
const NODS = /^(?:알겠|확인|좋아요|감사|고마|안녕|(?:네(?!\s?(?:번|개|장|명|가지|시|달|곳|줄))|예|넵|응|ok|okay|yes|yep|sure|got it|thanks|thank you|hello|hi|understood)(?![a-z가-힣]))/i;

// What a report opens with, if that is a short sentence and more than one paragraph comes after it: [sentence, rest]. What is only
// said, in a line or two, has no such headline: some would have one and others not, for no reason that one can see.
export function lead(text) {
  const line = text.split("\n")[0], first = firstSentence(line);
  const rest = text.slice(text.indexOf(first) + first.length).trim();
  const ends = new RegExp(END.source + "$").test(first) || first === line.trim() && /^\s*\n\s*\n/.test(text.slice(line.length));
  return first && rest.includes("\n") && ends && wide(first) <= 60 && PLAIN_LINE(line) && isWhole(first) && !NODS.test(first) ? [first, rest] : ["", text];
}

// The question in a text, with what stands before and after it: its last sentence that asks, or the whole list that asks.
export function question(text) {
  const quoted = [...text.matchAll(QUOTED)].map((q) => [q.index, q.index + q[0].length]);
  const marks = [...text.matchAll(ASKS)].filter((m) => !quoted.some(([from, to]) => m.index >= from && m.index < to));
  if (!marks.length) return ["", "", text];
  const end = marks.at(-1).index + 1, line = text.lastIndexOf("\n", end - 2) + 1;
  const lines = text.split("\n"), at = text.slice(0, line).split("\n").length - 1, isItem = (line) => ITEM.test(line) || /^\s/.test(line) || !line;
  if (ITEM.test(lines[at])) {
    let first = at, last = at;
    while (first && isItem(lines[first - 1])) first--;
    while (last < lines.length - 1 && isItem(lines[last + 1])) last++;
    return [lines.slice(0, first), lines.slice(first, last + 1), lines.slice(last + 1)].map((part) => part.join("\n").replace(/^\n+|\s+$/g, ""));
  }
  let from = line;
  END.lastIndex = line;
  for (let m; (m = END.exec(text)) && END.lastIndex < end;) from = END.lastIndex;
  const asked = text.slice(from, end).replace(TO_OWNER, "").trim();
  if (!PLAIN_LINE(text.slice(line).split("\n")[0]) || !isWhole(asked)) return ["", "", text];
  return [text.slice(0, from).trim(), asked, text.slice(end).trim()];
}

// What there is to choose from, if it asks for a choice and a short list stands right after it; or right before it, if it asks which.
export function picks(text) {
  const [before, asked, after] = question(text), first = (lines) => {
    const end = lines.findIndex((line) => line.trim() && !ITEM.test(line));
    return lines.slice(0, end < 0 ? lines.length : end).filter((line) => line.trim());
  };
  if (!asked || asked.includes("\n") || isYesNo(asked)) return [];
  let list = first(after.split("\n"));
  if (!list.length && /어느|어떤|중에|골라|\bwhich\b/i.test(asked)) list = first(before.split("\n").reverse()).reverse();
  const all = list.map((line) => plain({ text: line.match(ITEM)[3], to: ["-"] }));
  return all.length > 1 && all.length < 6 && all.every((pick) => pick && wide(pick) <= 36) ? all : [];
}
// Whether "yes" answers it: it asks for a go-ahead, and for no choice.
export const isYesNo = (asked) => !asked.includes("\n") && (/(까요|될까|할까|괜찮아요|괜찮을까요|되나요|돼요)\s*[?？]$/.test(asked) || /^(shall|should|may|can|could|do you want|is it ok|ok)\b/i.test(asked))
  && !/아니면|또는|혹은|어느|어떤|어떻게|무엇|무슨|뭐|뭘|언제|어디|누구|누가|몇|얼마|왜|까요.*까요|\b(or|which|what|when|where|who|how|why)\b/i.test(asked);
