// The microphone: what the owner says is written into the box while they speak. The app around the page listens and turns it into
// text by itself, without the internet. Nothing is sent by itself.
import { $, canListen, el, icon, KO, named, onPhone, t, tell } from "../../shared/base.js";
import { chat } from "../../shared/chat.js";
import { drawBox, now, send, tellOwner, write } from "./box.js";

const box = $("text"), button = $("speak"), unsay = $("unsay"), wave = $("wave");
const LONGEST = 30000; // so long the microphone stays on while nobody speaks
const LAST = 6000; // the last words come sooner, unless the app is stuck
let count = 0;
// What is being heard: its number, the view, what stood in the box (had) and on both sides of the cursor, what stands there by now
// (last), isOn: the app listens, isEnding: only the last words are still to come, and sends: then it goes out.
let heard = null;
export const isListening = () => Boolean(heard?.isOn);
export const isSending = () => Boolean(heard?.sends);

const WHY = {
  denied: onPhone ? t("Agent Chat doesn't have permission to use the microphone. Allow it in the phone's settings, under Apps › Agent Chat › Permissions.", "마이크 권한이 없어요. 핸드폰 설정의 앱 › Agent Chat › 권한에서 허용해 주세요.")
    : t("Agent Chat needs permission to use the microphone and speech recognition. Allow both in System Settings › Privacy & Security.", "마이크나 음성 인식 권한이 없어요. 시스템 설정 › 개인정보 보호 및 보안에서 둘 다 허용해 주세요."),
  none: t("This Mac has no microphone. Connect one, or earphones that have one.", "Mac에 마이크가 없어요. 마이크나 마이크가 있는 이어폰을 연결해 주세요."),
  off: t("Dictation is off. Turn it on in System Settings › Keyboard.", "받아쓰기가 꺼져 있어요. 시스템 설정 › 키보드에서 켜 주세요."),
  language: onPhone ? t("Speech recognition doesn't work in your language on this phone. Try the microphone of your keyboard.", "이 핸드폰에서는 음성 인식이 안 돼요. 키보드에 있는 마이크를 써 보세요.")
    : t("Speech recognition isn't set up for your language on this Mac. Add it in System Settings › Keyboard › Dictation.", "이 Mac에서는 아직 음성 인식이 안 돼요. 시스템 설정 › 키보드 › 받아쓰기에서 언어를 추가해 주세요."),
  model: t("Your phone is downloading speech recognition for your language. Try again in a few minutes.", "핸드폰이 음성 인식 파일을 받고 있어요. 몇 분 뒤에 다시 눌러 주세요."),
  failed: t("Didn't catch that. Try again.", "잘 못 들었어요. 다시 눌러 주세요."),
};

/* How loud the owner speaks: bars that go to the left, the latest at the right. The app tells it unevenly, some ten to forty times a
   second, so the picture goes by its own clock, and only while the microphone is on. */
const BAR = 3, STEP = 6, EACH = 50; // how wide a bar is, how far it is to the next one, and how many milliseconds it stands for
let bars = [], level = 0, told = 0, toldAt = 0, begun = 0, last = 0, running = 0, color = "";
function drawWave(time) {
  running = heard ? requestAnimationFrame(drawWave) : 0;
  const { clientWidth: wide, clientHeight: high } = wave, sharp = devicePixelRatio, pen = wave.getContext("2d");
  if (!running || !wide) return;
  begun ||= time;
  // It rises at once and falls more slowly, as the ear hears it. Nothing told for a while is silence.
  const aim = time - toldAt > 250 ? 0 : told, by = Math.min(100, time - (last || time));
  last = time;
  level += (aim - level) * (1 - Math.exp(-by / (aim > level ? 25 : 90)));
  const at = (time - begun) / EACH, count = Math.floor(at) + 1;
  while (bars.length < count) bars.push(0);
  bars[count - 1] = Math.max(bars[count - 1], level);
  const size = [Math.round(wide * sharp), Math.round(high * sharp)];
  if (wave.width !== size[0] || wave.height !== size[1]) [wave.width, wave.height] = size;
  color ||= getComputedStyle(wave).color;
  pen.setTransform(sharp, 0, 0, sharp, 0, 0);
  pen.clearRect(0, 0, wide, high);
  pen.fillStyle = color;
  pen.beginPath();
  for (let i = 0, x = wide - (at % 1) * STEP; x > -BAR; i++, x -= STEP) {
    const tall = BAR + (bars[count - 1 - i] || 0) * (high - 4 - BAR);
    pen.roundRect(x, (high - tall) / 2, BAR, tall, BAR / 2);
  }
  pen.fill();
}
function startWave() {
  bars = [];
  level = told = begun = last = 0;
  color = "";
  running ||= requestAnimationFrame(drawWave);
}
// What the app calls. level: from 0, silence, to 1.
export function loud(id, now) {
  if (heard?.id !== id || !heard.isOn) return;
  told = Math.min(1, Math.max(0, now));
  toldAt = performance.now();
}

/* What is heard, in gray over the box. New letters come one after the other, but all within a moment. */
const over = $("unsure");
let shown = "";
function place() {
  if (over.hidden) return;
  const look = getComputedStyle(box);
  for (const what of ["fontFamily", "fontSize", "fontWeight", "lineHeight", "letterSpacing", "wordBreak", "overflowWrap", "lineBreak", "textAlign", "paddingTop", "paddingBottom", "paddingLeft", "paddingRight"]) over.style[what] = look[what];
  Object.assign(over.style, { left: box.offsetLeft + "px", top: box.offsetTop + "px", width: box.clientWidth + "px", height: box.clientHeight + "px" });
  over.scrollTop = box.scrollTop;
}
function showUnsure(front, text, rest) {
  over.hidden = !text;
  $("form").classList.toggle("unsure", Boolean(text));
  if (!text) return void (shown = "");
  const old = text.slice(0, shown.length), more = [...text.slice(shown.length)];
  if (text !== shown) over.replaceChildren(front, el("span", "doubt", old, ...more.map((letter, i) => {
    const node = el("span", "letter", letter);
    node.style.animationDelay = Math.min(25, 200 / more.length) * i + "ms";
    return node;
  })), rest + "\u200b"); // so that an empty last line has its height as in the box
  shown = text;
  place();
}
new ResizeObserver(place).observe(box);
box.addEventListener("scroll", place);

function draw() {
  if (!heard) showUnsure("", "", "");
  unsay.hidden = wave.hidden = !heard;
  $("form").classList.toggle("hearing", Boolean(heard));
  const isOn = Boolean(heard) && !heard.isEnding;
  button.classList.toggle("on", isOn);
  button.classList.toggle("waits", Boolean(heard) && (heard.isEnding || !heard.isOn));
  button.ariaPressed = String(isOn);
  button.title = button.ariaLabel = named(isOn ? t("Stop Listening (Esc)", "그만 듣기 (Esc)") : t("Speak Instead of Typing", "말로 쓰기"));
  button.replaceChildren(icon(isOn ? "stop" : "mic"));
}
function begin() {
  tellOwner(null);
  const from = box.selectionStart, to = box.selectionEnd;
  heard = { id: ++count, view: chat.view, had: box.value, last: box.value, text: "", before: box.value.slice(0, from), after: box.value.slice(to), from };
  tell({ listen: { id: heard.id, language: KO ? "ko-KR" : navigator.language } });
  draw();
  startWave();
}
function wait() {
  clearTimeout(heard.timer);
  heard.timer = setTimeout(stopVoice, LONGEST);
}
// No more is said. What was said last may still come. Returns whether the app was listening.
export function stopVoice() {
  if (!heard || heard.isEnding) return false;
  heard.isEnding = true;
  clearTimeout(heard.timer);
  const { id } = heard;
  heard.timer = setTimeout(() => heard?.id === id && hears(id, heard.text, ""), LAST);
  tell({ listen: false });
  draw();
  return true;
}
// The owner sends while they speak: the last words go along, so it waits for them. Returns whether it does.
export function sendsLater() {
  if (!heard) return false;
  stopVoice();
  heard.sends = true;
  drawBox();
  return true;
}
// The owner goes on without it: nothing more is written into the box.
export function hush() {
  if (!heard) return;
  stopVoice();
  clearTimeout(heard.timer);
  heard = null;
  draw();
}
// Takes back all that was said since the button was pressed.
function takeBack() {
  if (!heard) return;
  const { had, from } = heard;
  hush();
  write(had, from);
}
// The box shows something else by now, as when the owner has gone to another view.
export function check() {
  if (heard && (heard.view !== chat.view || now().text !== heard.last)) hush();
}
// What the app calls. text: all that it has heard since the button was pressed. how: "on" while it listens, "" when it is over, or
// why it does not work.
export function hears(id, text, how) {
  check();
  if (heard?.id !== id) return;
  const { before, after, had, from, sends } = heard;
  heard.text = text;
  if (how === "on") {
    heard.isOn = true;
    if (!heard.isEnding) wait();
  }
  const front = before + (before && !/\s$/.test(before) ? " " : "") + text, whole = front + (after && !/^\s/.test(after) ? " " : "") + after;
  const next = text ? whole : had;
  if (next !== heard.last) {
    heard.last = next;
    write(next, text ? front.length : from);
  }
  showUnsure(front.slice(0, front.length - text.length), text, text ? whole.slice(front.length) : "");
  if (how !== "on") {
    clearTimeout(heard.timer);
    heard = null;
    if (how) tellOwner(WHY[how] || WHY.failed);
  }
  draw();
  drawBox();
  if (sends && !how) send();
}

button.hidden = !canListen;
// The cursor stays in the box, and the keyboard of the phone as it is.
button.onmousedown = (e) => e.preventDefault();
button.onclick = () => (heard ? stopVoice() : begin());
unsay.onmousedown = button.onmousedown;
unsay.onclick = takeBack;
unsay.title = unsay.ariaLabel = t("Take Back What You Said", "말한 것 지우기");
unsay.append(icon("x"));
draw();
