// The step that Pickle and the phone share: a connection in the owner's own Cloudflare account.
import { ask, el, press, t, words } from "../../shared/base.js";
import { link, numbered, secret } from "./connecting.js";
import { sure } from "./sheet.js";

// Pickle and the phone reach this Mac through Cloudflare. The token is needed once for the two.
// Cloudflare opens its form with the permissions already filled in.
const TOKEN_PAGE = "https://dash.cloudflare.com/profile/api-tokens?permissionGroupKeys=" + encodeURIComponent(JSON.stringify(
  [{ key: "workers_scripts", type: "edit" }, { key: "account_settings", type: "read" }])) + "&accountId=%2A&zoneId=all&name=Agent%20Chat";
export const OVER_CLOUDFLARE = t("Connect with Cloudflare", "Cloudflare에 연결하기");
// The first step of both: body(link, act) draws it. Where the other one is connected already, begin(link) takes it at once.
export function overCloudflare(path) {
  const token = secret(t("Cloudflare token", "Cloudflare 토큰")), during = t("Connecting…", "연결하는 중…"), word = t("Connect", "연결");
  let row, started = false;
  const connect = async () => {
    const send = (replace) => ask(path, { connect: true, token: token.value, replace }, 120);
    try { await send(false); } catch (e) {
      if (e.status !== 409) throw e;
      if (!await sure(t("Connect this Mac instead?", "이 Mac으로 바꿀까요?"), t("This Cloudflare account has a connection of Agent Chat already. If another Mac uses it, that Mac loses it.",
        "이 Cloudflare 계정에는 Agent Chat 연결이 이미 있어요. 다른 Mac에서 쓰고 있다면 그 연결은 끊겨요."), t("Connect This Mac", "이 Mac 연결"))) return;
      await send(true);
    }
    token.value = "";
  };
  return {
    async begin(link_) {
      if (started || link_.set_up || !link_.ready) return link_;
      started = true;
      return connect().then(() => ask(path), () => link_);
    },
    // Not by itself again, once the owner has taken the connection away.
    stop: () => (started = true),
    body(link_, act) {
      if (link_.ready) {
        return [el("p", "", ...words(t("This Mac is connected with Cloudflare already, so one press is enough.", "이 Mac은 Cloudflare에 이미 연결해 뒀어요. 버튼만 누르면 돼요."))), press("btn go", "", act(connect, during), word)];
      }
      // Made once: what is typed must stay while the sheet looks again and again.
      row ||= el("div", "key", token, press("btn go", "", act(connect, during), word));
      return [numbered([t("Open the ", ""), link(TOKEN_PAGE, t("Cloudflare token page", "Cloudflare 토큰 페이지")), t(" and sign in. A new account is free.", "를 열고 로그인하세요. 처음이면 무료로 가입하세요.")],
        t("Under “Account Resources”, choose your account.", "“Account Resources”에서 내 계정을 고르세요."),
        t("Press “Continue to summary”, then “Create Token”. The long text that comes is the token: copy all of it.", "“Continue to summary”와 “Create Token”을 차례로 누르세요. 나온 긴 글자가 토큰이에요. 끝까지 복사하세요."),
        t("Paste it here. The app uses it once and does not keep it.", "여기에 붙여 넣으세요. 앱이 한\u00a0번만 쓰고 저장하지 않아요.")), row];
    },
  };
}
