// Connecting Pickle.
import { ask, copyText, el, noteText, press, t, words } from "../../shared/base.js";
import { agent } from "../../shared/chat.js";
import { OVER_CLOUDFLARE, overCloudflare } from "./cloudflare.js";
import { connecting, state, wrong } from "./connecting.js";
import { stands } from "./guide.js";
import { sure } from "./sheet.js";

export const CONNECTING = t("Connecting… The first time can take a few minutes.", "연결하고 있어요… 처음에는 몇 분 걸릴 수 있어요.");
export function connectPickle() {
  const first = overCloudflare("/api/pickle");
  // old: what Cloudflare calls a connection of version 0.2, which goes on until the owner wants the new one (anew).
  let copied = false, old = "", anew = false;
  const invite = async () => {
    copyText((await ask("/api/pickle", { invite: true })).text);
    copied = true;
  };
  const isLeft = () => t(` In Cloudflare you can then delete “${old}”.`, ` 그 뒤에 Cloudflare에서 ‘${old}’를 지워도 돼요.`);
  const renew = (ready) => async () => {
    anew = await sure(t("Connect Pickle anew?", "Pickle을 새로 연결할까요?"), t("Pickle then comes at once when you call it. It needs a new invitation, which you get in the next step.",
      "그러면 부를 때 바로 와요. 다음 단계에서 나오는 새 초대장을 Pickle에게 보내야 다시 들어와요.") + (ready ? isLeft() : ""), t("Connect Anew", "새로 연결"));
  };
  const leave = async () => {
    if (!await sure(t("Disconnect Pickle?", "Pickle 연결을 끊을까요?"), t("Pickle can no longer come into this chat. Then tell it in its app: “Delete the Agent Chat jobs.”",
      "Pickle이 이 채팅에 더는 들어오지 못해요. 그다음 Pickle 앱에서 “Agent Chat 작업을 모두 지워 줘”라고 하세요.") + (old ? isLeft() : ""), t("Disconnect", "연결 끊기"))) return;
    first.stop();
    await ask("/api/pickle", { disconnect: true });
  };
  connecting({
    path: "/api/pickle",
    title: t("Connect Pickle", "Pickle 연결"),
    lead: t("You do this once. Pickle works outside this Mac, so the app makes a private connection between the two with Cloudflare, an internet service. It is free.",
      "한\u00a0번만 하면 돼요. Pickle은 이 Mac 밖에서 일해서, 인터넷 서비스인 Cloudflare에 나만 쓰는 연결을 만들어요. 무료예요."),
    names: [OVER_CLOUDFLARE, t("Send Pickle the invitation", "Pickle에게 초대장 보내기")],
    async now(link_, act) {
      old = link_.old;
      link_ = await first.begin(old && anew ? { ...link_, set_up: false } : link_);
      const at = !link_.set_up ? 0 : link_.came ? 2 : 1, pickle = agent("pickle");
      const body = at === 0 ? first.body(link_, act)
        : !link_.connected ? [pickle?.note ? wrong(noteText(pickle.note)) : el("p", "", ...words(CONNECTING))]
        : link_.invites ? [el("p", "", ...words(t("Copy it and send it to Pickle in the Pickle app. It is in English, but Pickle answers in your language. It holds the key to this chat, so send it to nobody else.",
            "복사해서 Pickle 앱에서 Pickle에게 보내세요. 글은 영어지만 Pickle은 한국어로 답해요. 이 채팅의 열쇠가 들어 있으니 다른 사람에게는 보내지 마세요."))),
          press("btn go", "", act(invite), copied ? t("Copy Again", "다시 복사") : t("Copy Invitation", "초대장 복사")), copied && el("p", "", t("Copied. Waiting for Pickle…", "복사했어요. Pickle을 기다리고 있어요…"))].filter(Boolean)
        : [el("p", "", ...words(t("Connected. Tell Pickle “join the chat” in the Pickle app.", "연결됐어요. Pickle 앱에서 “채팅 들어가”라고 하세요.")))];
      const says = pickle ? stands(pickle) : t("Connecting to Pickle…", "Pickle에 연결하고 있어요…");
      const again = old ? el("p", "", ...words(t("Connected anew, it comes at once when you call it.", "새로 연결하면 부를 때 바로 와요.")), " ", press("more", "", act(renew(link_.ready)), t("Connect Anew", "새로 연결하기")))
        : link_.invites && link_.connected && el("p", "", ...words(t("If Pickle forgot how to join, send it the invitation again.", "Pickle이 들어오는 방법을 잊었으면 초대장을 다시 보내세요.")), " ",
          press("more", "", act(invite), copied ? t("Copied", "복사됨") : t("Copy Invitation", "초대장 복사")));
      const behind = link_.left_behind && el("p", "", ...words(t(`The new connection stands. In Cloudflare you can delete “${link_.left_behind}” now.`, `새로 연결했으니 이제 Cloudflare에서 ‘${link_.left_behind}’를 지워도 돼요.`)), " ",
        press("more", "", act(() => ask("/api/pickle", { cleaned: true })), t("Done", "지웠어요")));
      return { at, look: [link_, says, copied], body, after: [state("pickle", says), again, behind].filter(Boolean), left: link_.set_up ? [press("btn bad left", "", act(leave), t("Disconnect", "연결 끊기"))] : [] };
    },
  });
}
