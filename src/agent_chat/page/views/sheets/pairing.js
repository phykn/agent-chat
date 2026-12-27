// Connecting the owner's phone.
import { ask, el, noteText, press, t, words } from "../../shared/base.js";
import { OVER_CLOUDFLARE, overCloudflare } from "./cloudflare.js";
import { connecting, wrong } from "./connecting.js";
import { CONNECTING } from "./pickle.js";
import { sure } from "./sheet.js";

/* The owner's phone */
export const phoneStands = (link) => (link.here ? t("Your phone is connected.", "핸드폰이 연결돼 있어요.") : link.problem ? noteText(link.problem) + "."
  : link.came ? t("Your phone is not connected right now. It comes back by itself.", "지금은 핸드폰과 연결돼 있지 않아요. 앱을 열면 다시 이어져요.") : t("Waiting for your phone.", "핸드폰을 기다리고 있어요."));
// One path for all dark squares. White around it, or no camera finds it in a dark window.
function square(rows, name) {
  const size = rows.length, node = el("div", "qr");
  const path = rows.flatMap((row, y) => [...row].map((dark, x) => (dark === "1" ? `M${x} ${y}h1v1h-1z` : ""))).join("");
  const image = document.createElementNS("http://www.w3.org/2000/svg", "svg"), dots = document.createElementNS("http://www.w3.org/2000/svg", "path");
  image.setAttribute("viewBox", `0 0 ${size} ${size}`);
  image.setAttribute("role", "img");
  image.setAttribute("aria-label", name);
  dots.setAttribute("d", path);
  image.append(dots);
  node.append(image);
  return node;
}
export function connectPhone() {
  const first = overCloudflare("/api/phone");
  // hasApp: what the owner has said last; before that, a phone that was disconnected there has it.
  let code = null, drawn = 0, isUp = true, hasApp;
  const show = async () => {
    code = await ask("/api/phone", { code: true });
    drawn++;
  };
  const renew = async () => {
    if (!await sure(t("Make a new code?", "새 코드를 만들까요?"), t("The phone that is connected now is cut off at once. Do this if you lost it, or to use another one.", "지금 연결된 핸드폰은 바로 끊겨요. 잃어버렸거나 다른 핸드폰으로 바꿀 때 하세요."), t("New Code", "새 코드"))) return;
    await ask("/api/phone", { renew: true });
    await show();
  };
  const leave = async () => {
    if (!await sure(t("Disconnect the phone?", "핸드폰 연결을 끊을까요?"), isUp ? t("The phone is cut off at once and can no longer read the chat.", "핸드폰이 바로 끊기고, 채팅을 더는 볼 수 없어요.")
      : t("This Mac has no internet right now. The phone gets no new messages, and is cut off as soon as the Mac is online again.", "지금 이 Mac은 인터넷에 연결돼 있지 않아요. 핸드폰은 새 글을 못 받고, Mac이 다시 연결되면 바로 끊겨요."), t("Disconnect", "연결 끊기"))) return;
    code = null;
    hasApp = false;
    first.stop();
    await ask("/api/phone", { disconnect: true });
  };
  connecting({
    path: "/api/phone",
    title: t("Use It on Your Phone", "핸드폰에서 쓰기"),
    lead: t("You do this once. This Mac has to be on. All goes through Cloudflare, an internet service, but only your phone and this Mac can read it.",
      "한\u00a0번만 하면 돼요. 이 Mac은 켜져 있어야 해요. 글은 인터넷 서비스인 Cloudflare를 지나가지만, 내 핸드폰과 이 Mac만 읽을 수 있어요."),
    names: [OVER_CLOUDFLARE, t("Install the app on your phone", "핸드폰에 앱 설치하기"), t("Scan the code with the app", "앱으로 코드 찍기")],
    async now(link_, act) {
      link_ = await first.begin(link_);
      // One code at a time: a camera that sees two takes the wrong one.
      if (link_.came) hasApp = undefined;
      isUp = link_.connected;
      const at = !link_.set_up ? 0 : link_.came ? 3 : hasApp ?? link_.left ? 2 : 1;
      if ((at === 1 || at === 2) && !code) await show().catch(() => {});
      const body = at === 0 ? [link_.owed && el("p", "", ...words(t("The phone before is cut off as soon as this Mac is online again.", "이 Mac이 인터넷에 다시 연결되면 전에 쓰던 핸드폰이 끊겨요."))), ...first.body(link_, act)]
        : at === 1 ? [el("p", "", ...words(t("Scan this code with the camera of your Android phone, get the app there and install it. It needs Android 10 or later.", "안드로이드 핸드폰의 카메라로 이 코드를 찍고, 앱을 받아 설치하세요. 안드로이드 10 이상이면 돼요."))),
          code && square(code.app, t("The app", "앱 받는 코드")),
          el("small", "", ...words(t("If a Samsung phone blocks it, turn off Auto Blocker for a moment, under Settings › Security and privacy.", "삼성 핸드폰이 설치를 막으면, 핸드폰의 설정 › 보안 및 개인정보 보호에서 ‘보안 위험 자동 차단’을 잠깐 끄세요."))),
          press("btn go", "", act(async () => (hasApp = true)), t("It Is Installed", "설치했어요"))]
        // This code works only once the connection stands.
        : !link_.connected ? [link_.problem ? wrong(noteText(link_.problem) + ".") : el("p", "", ...words(CONNECTING))]
        : [el("p", "", ...words(t("Open the app, press “Scan the Code” and scan this one. It is the key to this chat, so show it to nobody else.", "앱을 열고 “코드 찍기”를 눌러 이 코드를 찍으세요. 이 채팅의 열쇠이니 다른 사람에게는 보여 주지 마세요."))),
          code && square(code.squares, t("The key to this chat", "연결하는 코드")), press("more", "", act(async () => (hasApp = false)), t("Show the App’s Code", "앱 받는 코드 보기"))];
      const anew = at === 3 && !link_.here && !link_.problem ? " " + t("If you disconnected it there or installed the app anew, make a new code.", "핸드폰에서 끊었거나 앱을 새로 깔았으면 ‘새 코드’를 누르세요.") : "";
      const says = phoneStands(link_) + anew;
      return { at, look: [link_, drawn], body: body.filter(Boolean), after: [el("p", "", ...words(says))],
        left: [link_.set_up && press("btn bad left", "", act(leave), t("Disconnect", "연결 끊기")), at === 3 && press("btn", "", act(renew), t("New Code…", "새 코드…"))].filter(Boolean) };
    },
  });
}
