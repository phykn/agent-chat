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
  const atLogin = toggle(t("Open at Login", "로그인할 때 열기"), (on) => tell({ login: on }));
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
  const problem = el("p", "problem"), phoneSay = el("small", "", t("The same chat on an Android phone, also away from home.", "안드로이드 핸드폰에서 같은 채팅을 해요. 집 밖에서도 돼요."));
  ask("/api/phone").then((link) => link.set_up && phoneSay.replaceChildren(...words(phoneStands(link))), () => {});
  drawSettings = () => {
    // Only the app can open itself at login.
    atLogin.box.disabled = !inApp || login === undefined;
    atLogin.box.checked = Boolean(login);
    atLogin.say.textContent = t("Agent Chat starts together with your Mac.", "Mac을 켜면 Agent Chat도 같이 열려요.");
    notify.box.disabled = blocked;
    notify.box.checked = !blocked && chat.settings.notify !== false;
    notify.say.textContent = blocked ? t("macOS blocks them. Allow them in System Settings › Notifications › Agent Chat.", "macOS가 막고 있어요. 시스템 설정 › 알림 › Agent Chat에서 허용하세요.")
      : t("When something comes for you while you use another app.", "다른 앱을 쓰는 동안 나에게 온 글을 알려 줘요.");
    newOne.hidden = !updates?.newest;
    if (!updates) return;
    // It changes by itself while nobody needs the chat, so mostly there is nothing to do here.
    own.textContent = `Agent Chat ${updates.own}`;
    what.textContent = t(`New Version ${updates.newest}`, `새 버전 ${updates.newest}`);
    how.textContent = updates.failed ? t("Its chat did not start last time, so the app went back to this version. Try it again.", "지난번에는 채팅이 켜지지 않아서 지금 버전으로 돌아왔어요. 다시 해 보세요.")
      : t("The app closes for a moment and opens again. The chat and the connections stay.", "앱이 잠깐 닫혔다가 다시 열려요. 대화와 연결은 그대로 있어요.");
    take.disabled = updates.busy;
    take.textContent = updates.busy ? t("Getting It…", "받는 중…") : t("Update", "업데이트");
  };
  // What is used most stands first, and what loses something last.
  const node = sheet("", t("Settings", "설정"), el("ul", "set", newOne, notify.li, size, atLogin.li),
    el("ul", "set", line(t("Your AIs", "AI 연결"), el("small", "", KINDS.map((kind) => PROGRAMS[kind]).join(", ")), opens(openAIs)),
      line(t("Use It on Your Phone", "핸드폰에서 쓰기"), phoneSay, opens(connectPhone))),
    el("ul", "set", line(t("Clear Chat History", "대화 기록 지우기"), el("small", "", t("This can't be undone. Your picture files stay on the Mac.", "되돌릴 수 없어요. 그림 파일은 Mac에 그대로 남아요.")),
      press("btn bad", "", clear, t("Clear…", "지우기…")))),
    problem, foot(own, done()));
  drawSheets();
  node.addEventListener("close", () => (drawSettings = null));
  async function clear() {
    if (!await sure(t("Clear the whole chat history?", "대화 기록을 모두 지울까요?"), t("You can't bring it back.", "지우면 되돌릴 수 없어요."), t("Clear", "지우기"))) return;
    try {
      await ask("/api/clear", {});
      node.close();
    } catch (e) { problem.textContent = t("Not cleared. ", "지우지 못했어요. ") + e.message; }
  }
}
// Whatever is open shows how things stand now.
export function drawSheets() {
  document.querySelectorAll(".ais").forEach(drawRows);
  document.querySelectorAll(".percent").forEach((node) => (node.textContent = `${document.documentElement.dataset.zoom * 10}%`));
  drawSettings?.();
  drawNothing();
}
