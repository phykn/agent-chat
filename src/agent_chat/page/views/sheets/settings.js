// The settings.
import { ask, el, inApp, onPhone, press, t, tell, words } from "../../shared/base.js";
import { chat, KINDS, PROGRAMS, setting } from "../../shared/chat.js";
import { closeOver } from "../search.js";
import { drawNothing, drawRows, openAIs } from "./guide.js";
import { connectPhone, phoneStands } from "./pairing.js";
import { closeAll, done, foot, sheet, sure } from "./sheet.js";

/* Settings */
let login, updates, blocked = false; // what the app says of macOS and of its own versions: undefined until it did
export const setLogin = (on) => (login = Boolean(on), drawSheets());
export const setBlocked = (on) => (blocked = Boolean(on), drawSheets());
export const setUpdates = (how) => (updates = how, drawSheets());
export function toggle(name, act) {
  const box = el("input");
  box.type = "checkbox";
  box.setAttribute("role", "switch");
  box.ariaLabel = name;
  box.onchange = () => act(box.checked);
  const say = el("small", ""), li = el("li", "", el("span", "", el("b", "", name), say), el("label", "switch", box, el("i")));
  // As in the settings of the phone, all of the line is the switch.
  if (onPhone) li.onclick = (e) => e.target.closest("label") || box.click();
  return { box, say, li };
}
let drawSettings = null;
export function openSettings() {
  if (drawSettings) return;
  closeAll();
  closeOver();
  const atLogin = toggle(t("Open at Login", "Mac 켤 때 같이 열기"), (on) => tell({ login: on }));
  const notify = toggle(t("Notifications", "알림"), (on) => setting({ notify: on }).catch((e) => (problem.textContent = e.message)).finally(drawSheets));
  // One presses it several times, so it stays under the pointer while the sheet grows around it.
  let lower = 0;
  const bigger = (by, name, sign) => press("round", name, (e) => {
    const button = e.currentTarget, was = button.getBoundingClientRect().top;
    window.agentChat.zoom(by);
    const { top, bottom } = node.getBoundingClientRect();
    lower += Math.max(16 - top, Math.min(innerHeight - 16 - bottom, was - button.getBoundingClientRect().top));
    node.style.translate = `0 ${lower}px`;
  }, sign);
  const size = el("li", "", el("span", "", el("b", "", t("Text Size", "글자 크기")), el("small", "percent")),
    el("span", "sizes", bigger(-1, t("Smaller (⌘-)", "작게 (⌘-)"), "−"), bigger(1, t("Bigger (⌘+)", "크게 (⌘+)"), "+")));
  const line = (name, say, button) => el("li", "", el("span", "", el("b", "", name), say), button), opens = (act) => press("btn", "", act, t("Open", "열기"));
  const what = el("b", ""), how = el("small", ""), take = press("btn go", "", () => tell({ update: true }));
  const newOne = el("li", "", el("span", "", what, how), take), own = el("small", "left version");
  const problem = el("p", "problem"), phoneSay = el("small", "", t("The same chat on Android, also away from home.", "안드로이드 핸드폰이면 밖에서도 채팅할 수 있어요."));
  ask("/api/phone").then((link) => link.set_up && phoneSay.replaceChildren(...words(phoneStands(link))), () => {});
  drawSettings = () => {
    // Only the app can open itself at login.
    atLogin.box.disabled = !inApp || login === undefined;
    atLogin.box.checked = Boolean(login);
    notify.box.disabled = blocked;
    notify.box.checked = !blocked && chat.settings.notify !== false;
    notify.say.textContent = blocked ? t("Notifications are off in macOS. Turn them on in System Settings › Notifications › Agent Chat.", "macOS에서 알림이 꺼져 있어요. 시스템 설정 › 알림 › Agent Chat에서 켜 주세요.")
      : t("For messages to you while you use another app.", "다른 앱을 쓸 때 나에게 온 글을 알려 줘요.");
    newOne.hidden = !updates?.newest;
    if (!updates) return;
    // It changes by itself while nobody needs the chat, so mostly there is nothing to do here.
    own.textContent = `Agent Chat ${updates.own}`;
    what.textContent = t(`New Version ${updates.newest}`, `새 버전 ${updates.newest}`);
    how.textContent = updates.failed ? t("The new version didn't start last time, so the app went back to this one.", "지난번에 새 버전이 안 켜져서 지금 버전으로 돌아왔어요.")
      : t("The app will restart. You'll keep your chat and connections.", "앱이 꺼졌다가 다시 켜져요. 대화와 연결은 그대로예요.");
    take.disabled = updates.busy;
    take.textContent = updates.busy ? t("Downloading…", "받는 중…") : t("Update", "업데이트");
  };
  // What is used most stands first, and what loses something last.
  const node = sheet("", t("Settings", "설정"), el("ul", "set", newOne, notify.li, size, atLogin.li),
    el("ul", "set", line(t("Your AIs", "AI 연결"), el("small", "", KINDS.map((kind) => PROGRAMS[kind]).join(", ")), opens(openAIs)),
      line(t("Use It on Your Phone", "핸드폰에서 쓰기"), phoneSay, opens(connectPhone))),
    el("ul", "set", line(t("Clear Chat History", "대화 기록 지우기"), el("small", "", t("Your picture files will stay on the Mac.", "그림 파일은 Mac에 남아요.")),
      press("btn bad", "", clear, t("Clear…", "지우기…")))),
    problem, foot(own, done()));
  drawSheets();
  node.addEventListener("close", () => (drawSettings = null));
  async function clear() {
    if (!await sure(t("Clear the whole chat history?", "대화 기록을 모두 지울까요?"), t("This can't be undone.", "되돌릴 수 없어요."), t("Clear", "지우기"))) return;
    try {
      await ask("/api/clear", {});
      node.close();
    } catch (e) { problem.textContent = t("Couldn't clear it. ", "못 지웠어요. ") + e.message; }
  }
}
// Whatever is open shows how things stand now.
export function drawSheets() {
  document.querySelectorAll(".ais").forEach(drawRows);
  document.querySelectorAll(".percent").forEach((node) => (node.textContent = `${document.documentElement.dataset.zoom * 10}%`));
  drawSettings?.();
  drawNothing();
}
