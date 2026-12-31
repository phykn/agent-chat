// Connecting the owner's phone.
import { ask, el, noteText, press, t, words } from "../../shared/base.js";
import { OVER_CLOUDFLARE, overCloudflare } from "./cloudflare.js";
import { connecting, wrong } from "./connecting.js";
import { CONNECTING } from "./pickle.js";
import { sure } from "./sheet.js";

/* The owner's phone */
export const phoneStands = (link) => (link.here ? t("Your phone is connected.", "핸드폰이 연결돼 있어요.") : link.problem ? noteText(link.problem) + "."
  : link.came ? t("Your phone isn't connected. Open the app on it to reconnect.", "핸드폰이 연결 안 돼 있어요. 앱을 열면 연결돼요.") : t("Waiting for your phone.", "핸드폰을 기다리고 있어요."));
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
    if (!await sure(t("Make a new code?", "새 코드를 만들까요?"), t("The phone connected now will be disconnected right away.", "지금 연결된 핸드폰은 바로 끊겨요."), t("New Code", "새 코드"))) return;
    await ask("/api/phone", { renew: true });
    await show();
  };
  const leave = async () => {
    if (!await sure(t("Disconnect the phone?", "핸드폰 연결을 끊을까요?"), isUp ? t("Your phone won't be able to read the chat anymore.", "이제 핸드폰에서 채팅을 못 봐요.")
      : t("This Mac has no internet right now. Your phone will be disconnected once the Mac is back online.", "지금은 Mac에 인터넷이 안 돼요. 인터넷이 다시 되면 핸드폰 연결이 끊겨요."), t("Disconnect", "연결 끊기"))) return;
    code = null;
    hasApp = false;
    first.stop();
    await ask("/api/phone", { disconnect: true });
  };
  connecting({
    path: "/api/phone",
    title: t("Use It on Your Phone", "핸드폰에서 쓰기"),
    lead: t("This Mac has to be on. Messages go through Cloudflare, an internet service, but only your phone and this Mac can read them.",
      "이 Mac이 켜져 있어야 해요. 글은 인터넷 서비스인 Cloudflare를 거치지만, 내 핸드폰과 이 Mac에서만 읽을 수 있어요."),
    names: [OVER_CLOUDFLARE, t("Install the app on your phone", "핸드폰에 앱 설치하기"), t("Scan the code with the app", "앱으로 코드 찍기")],
    async now(link_, act) {
      link_ = await first.begin(link_);
      // One code at a time: a camera that sees two takes the wrong one.
      if (link_.came) hasApp = undefined;
      isUp = link_.connected;
      const at = !link_.set_up ? 0 : link_.came ? 3 : hasApp ?? link_.left ? 2 : 1;
      if ((at === 1 || at === 2) && !code) await show().catch(() => {});
      const body = at === 0 ? [link_.owed && el("p", "", ...words(t("Your old phone will be disconnected once this Mac is back online.", "이 Mac이 인터넷에 다시 연결되면 전에 쓰던 핸드폰이 끊겨요."))), ...first.body(link_, act)]
        : at === 1 ? [el("p", "", ...words(t("Scan this code with the camera of your Android phone (10 or later) and install the app.", "안드로이드 핸드폰(10 이상) 카메라로 이 코드를 찍어서 앱을 설치하세요."))),
          code && square(code.app, t("The app", "앱 받는 코드")),
          el("small", "", ...words(t("If a Samsung phone blocks it, turn off Auto Blocker for a moment, under Settings › Security and privacy.", "삼성 핸드폰이 설치를 막으면, 설정 › 보안 및 개인정보 보호에서 ‘보안 위험 자동 차단’을 잠깐 꺼 주세요."))),
          press("btn go", "", act(async () => (hasApp = true)), t("It Is Installed", "설치했어요"))]
        // This code works only once the connection stands.
        : !link_.connected ? [link_.problem ? wrong(noteText(link_.problem) + ".") : el("p", "", ...words(CONNECTING))]
        : [el("p", "", ...words(t("In the app, press “Scan the Code” and scan this one. Anyone with this code can see your chat, so don't show it to others.", "앱에서 “코드 찍기”를 누르고 이 코드를 찍으세요. 이 코드가 있으면 내 채팅을 볼 수 있으니, 다른 사람에게 보여 주지 마세요."))),
          code && square(code.squares, t("The key to this chat", "연결하는 코드")), press("more", "", act(async () => (hasApp = false)), t("Show the App’s Code", "앱 받는 코드 보기"))];
      const anew = at === 3 && !link_.here && !link_.problem ? " " + t("If you disconnected it there or installed the app anew, make a new code.", "핸드폰에서 끊었거나 앱을 새로 깔았으면 ‘새 코드’를 누르세요.") : "";
      const says = phoneStands(link_) + anew;
      return { at, look: [link_, drawn], body: body.filter(Boolean), after: [el("p", "", ...words(says))],
        left: [link_.set_up && press("btn bad left", "", act(leave), t("Disconnect", "연결 끊기")), at === 3 && press("btn", "", act(renew), t("New Code…", "새 코드…"))].filter(Boolean) };
    },
  });
}
