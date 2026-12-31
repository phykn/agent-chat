// The microphone: what the owner says is written into the box while they speak. The app around the page listens and turns it into
// text by itself, without the internet. Nothing is sent by itself.
import { $, canListen, icon, KO, named, onPhone, t, tell } from "../../shared/base.js";
import { chat } from "../../shared/chat.js";
import { drawBox, now, tellOwner, write } from "./box.js";

const box = $("text"), button = $("speak"), unsay = $("unsay"), wave = $("wave");
const LONGEST = 30000; // so long the microphone stays on while nobody speaks
let count = 0;
// What is being heard: its number, the view, what stood in the box (had) and on both sides of the cursor, what stands there by now
// (last), and isOn: the app listens.
let heard = null;
export const isListening = () => Boolean(heard?.isOn);

const WHY = {
  denied: onPhone ? t("Agent Chat may not use the microphone. Allow it in the phone's settings, under Apps › Agent Chat › Permissions.", "마이크를 쓸 수 없어요. 핸드폰 설정의 앱 › Agent Chat › 권한에서 마이크를 허용해 주세요.")
    : t("Agent Chat may not listen. Allow it in System Settings › Privacy & Security, under Microphone and under Speech Recognition.", "말을 들을 수 없어요. 시스템 설정 › 개인정보 보호 및 보안의 마이크와 음성 인식에서 Agent Chat을 허용해 주세요."),
  none: t("This Mac has no microphone. Connect one, or earphones that have one, and try again.", "Mac에 마이크가 없어요. 마이크나, 마이크가 있는 이어폰을 연결하고 다시 눌러 주세요."),
  off: t("Dictation is off. Turn it on in System Settings › Keyboard, and try again.", "받아쓰기가 꺼져 있어요. 시스템 설정 › 키보드에서 받아쓰기를 켜고 다시 눌러 주세요."),
  language: onPhone ? t("This phone cannot turn speech in your language into text by itself. The microphone of your keyboard may do it.", "이 핸드폰은 말을 스스로 글로 바꾸지 못해요. 키보드에 있는 마이크를 써 보세요.")
    : t("This Mac cannot turn speech in your language into text by itself yet. Add the language in System Settings › Keyboard › Dictation, and try again.", "이 Mac은 아직 말을 스스로 글로 바꾸지 못해요. 시스템 설정 › 키보드 › 받아쓰기에서 언어를 추가하고 다시 눌러 주세요."),
  model: t("The phone first has to download speech recognition for your language. Try again in a few minutes.", "핸드폰이 음성 인식에 필요한 파일을 먼저 받아야 해요. 몇 분 뒤에 다시 눌러 주세요."),
  failed: t("That could not be heard. Try again.", "말을 듣지 못했어요. 다시 눌러 주세요."),
};

/* How loud the owner speaks: a bar for each moment, the latest at the right. Drawn only when the app tells of one. */
const BAR = 3, STEP = 6; // how wide a bar is, and how far it is to the next one
let bars = [];
function drawWave() {
  const { clientWidth: wide, clientHeight: high } = wave, sharp = devicePixelRatio, pen = wave.getContext("2d");
  if (!wide) return;
  wave.width = Math.round(wide * sharp);
  wave.height = Math.round(high * sharp);
  pen.scale(sharp, sharp);
  pen.fillStyle = getComputedStyle(wave).color;
  const most = Math.floor((wide + STEP - BAR) / STEP);
  bars = bars.slice(-most);
  pen.beginPath();
  for (let i = 0; i < most; i++) {
    const tall = BAR + (bars.at(-1 - i) || 0) * (high - 4 - BAR);
    pen.roundRect(wide - BAR - i * STEP, (high - tall) / 2, BAR, tall, BAR / 2);
  }
  pen.fill();
}
new ResizeObserver(drawWave).observe(wave);
// What the app calls some ten times a second. level: from 0, silence, to 1.
export function loud(id, level) {
  if (heard?.id !== id || !heard.isOn || heard.isEnding) return;
  bars.push(Math.min(1, Math.max(0, level)));
  drawWave();
}

function draw() {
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
  bars = [];
  const from = box.selectionStart, to = box.selectionEnd;
  heard = { id: ++count, view: chat.view, had: box.value, last: box.value, before: box.value.slice(0, from), after: box.value.slice(to), from };
  tell({ listen: { id: heard.id, language: KO ? "ko-KR" : navigator.language } });
  draw();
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
  tell({ listen: false });
  draw();
  return true;
}
// The owner goes on without it: nothing more is written into the box.
export function hush() {
  if (!heard) return;
  stopVoice();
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
  const { before, after, had, from } = heard;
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
  if (how !== "on") {
    clearTimeout(heard.timer);
    heard = null;
    if (how) tellOwner(WHY[how] || WHY.failed);
  }
  draw();
  drawBox();
}

button.hidden = !canListen;
// The cursor stays in the box, and the keyboard of the phone as it is.
button.onmousedown = (e) => e.preventDefault();
button.onclick = () => (heard ? stopVoice() : begin());
unsay.onmousedown = button.onmousedown;
unsay.onclick = takeBack;
unsay.title = unsay.ariaLabel = t("Take Back What You Said", "말한 것 지우고 그만두기");
unsay.append(icon("x"));
draw();
