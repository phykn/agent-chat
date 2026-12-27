// Connecting Muse.
import { ask, el, press, t, words } from "../../shared/base.js";
import { agent } from "../../shared/chat.js";
import { connecting, link, numbered, secret, state, wrong } from "./connecting.js";
import { stands } from "./guide.js";
import { sure } from "./sheet.js";

const PAIRING = {
  waiting: [t("Waiting for your phone…", "핸드폰을 기다리고 있어요…")],
  phone: [t("Your phone found this Mac. Finish in the Muse app.", "핸드폰이 이 Mac을 찾았어요. Muse 앱에서 마저 진행하세요.")],
  off: [t("Bluetooth is off. Turn it on in Control Center or System Settings, and this goes on by itself.", "Bluetooth가 꺼져 있어요. 제어 센터나 시스템 설정에서 켜면 바로 이어서 연결해요."), true],
  denied: [t("Agent Chat may not use Bluetooth. Allow it in System Settings › Privacy & Security › Bluetooth, then try again.",
             "Agent Chat이 Bluetooth를 쓸 수 없어요. 시스템 설정 › 개인정보 보호 및 보안 › Bluetooth에서 허용하고 다시 시도하세요."), true],
  failed: [t("It did not work. Try again, or enter another key.", "연결하지 못했어요. 다시 시도하거나 키를 바꿔 보세요."), true],
  expired: [t("Ten minutes passed without your phone. Put it next to this Mac, turn on its Bluetooth and try again.",
              "10분 동안 핸드폰이 연결되지 않아서 멈췄어요. 핸드폰을 Mac 옆에 두고 Bluetooth를 켠 뒤 다시 시도하세요."), true],
};
export function connectMuse() {
  const key = secret(t("Muse connection key (mgst_…)", "Muse 연결 키 (mgst_…)"));
  let started = false; // once a visit, the Mac shows itself to the phone without a click
  let row, device = "Agent Chat";
  const leave = async () => {
    if (!await sure(t("Disconnect Muse?", "Muse 연결을 끊을까요?"), t(`This Mac forgets the key. Also remove ${device} in the Muse app, under Settings\u00a0› Devices.`,
      `이 Mac에서 연결 키를 지워요. Muse 앱의 Settings\u00a0› Devices에서도 ${device} 항목을 지우세요.`), t("Disconnect", "연결 끊기"))) return;
    await ask("/api/muse", { disconnect: true });
  };
  connecting({
    path: "/api/muse",
    title: t("Connect Muse", "Muse 연결"),
    lead: t("You do this once. Keep the phone with your Muse app next to the Mac. Muse can read everything in this chat.",
      "한\u00a0번만 하면 돼요. Muse 앱이 있는 핸드폰을 Mac 옆에 두세요. Muse는 이 채팅의 글을 모두 볼 수 있어요."),
    names: [t("Get a key for Muse", "Muse 연결 키 받기"), t("Add this Mac in the Muse app", "핸드폰의 Muse 앱에 이 Mac 추가하기")],
    closed: () => ask("/api/muse", { cancel: true }).catch(() => {}), // the Mac stops showing itself over Bluetooth
    now(link_, act) {
      const at = link_.paired ? 2 : link_.key ? 1 : 0, muse = agent("muse");
      device = link_.name || device;
      // Made once: what is typed must stay while the sheet looks again and again.
      row ||= el("div", "key", key, press("btn go", "", act(async () => {
        try { await ask("/api/muse", { key: key.value }); } catch (e) {
          throw e.silent ? e : new Error(t("This is not a Muse key. Copy all of it again.", "Muse 연결 키가 아니에요. 처음부터 끝까지 다시 복사하세요."));
        }
        key.value = "";
      }), t("Save", "저장")));
      if (at === 1 && !link_.step && link_.available && !started) {
        started = true;
        ask("/api/muse", { pair: true }).catch(() => {});
      }
      const isOn = ["waiting", "phone", "off"].includes(link_.step), [say, need] = PAIRING[link_.step] || [];
      const body = at === 0 ? [
        numbered([t("Open the ", ""), link("https://gadgets.muse.ai/settings/sdk-tokens", t("Muse key page", "Muse 키 페이지")), t(" and sign in.", "를 열고 로그인하세요.")],
          t("Make an SDK token and copy it. It starts with mgst_.", "SDK 토큰을 만들어 복사하세요. mgst_로 시작해요."), t("Paste it here. It stays on this Mac.", "여기에 붙여 넣으세요. 이 Mac에만 보관해요.")),
        row]
        : at === 1 ? [say && (need ? wrong(say) : el("p", "", ...words(say))), (!link_.step || isOn && link_.step !== "off") && numbered(
          t("In the Muse app, open “Settings\u00a0› Devices\u00a0› Developer\u00a0mode” and turn on “Allow community devices”.",
            "Muse 앱에서 “Settings\u00a0› Devices\u00a0› Developer\u00a0mode”를 열고 “Allow community devices”를 켜세요."),
          t(`In “Devices”, press + and choose ${link_.name}. That is this Mac, so go on when Muse warns you.`, `“Devices”에서 +를 누르고 ${link_.name} 항목을 고르세요. 이 Mac이에요. 경고가 나와도 계속하세요.`),
          t("If it asks for Wi-Fi, choose “Use\u00a0current\u00a0connection”.", "Wi-Fi를 물으면 “Use\u00a0current\u00a0connection”을 고르세요.")), !isOn && press("btn go", "", act(() => ask("/api/muse", { pair: true })), link_.step ? t("Try Again", "다시 시도") : t("Start", "시작"))].filter(Boolean) : [];
      const says = muse && (link_.connected || muse.note) ? stands(muse) : t("Connecting to Muse…", "Muse에 연결하고 있어요…");
      return { at, look: [link_.step, link_.available, link_.name, says, Boolean(muse)], body, after: [state("muse", says)],
        left: [(link_.paired || muse) && press("btn bad left", "", act(leave), t("Disconnect", "연결 끊기")), at === 1 && press("btn", "", act(() => ask("/api/muse", { forget_key: true })), t("Change Key", "키 바꾸기"))].filter(Boolean) };
    },
  });
}
