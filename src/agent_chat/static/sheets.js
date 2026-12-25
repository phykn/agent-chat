// Sheets: how to use it, the settings, connecting Muse and Pickle, and what asks before something is lost.
// All of it is written for somebody who sees it for the first time.
import { $, ask, calm, copyText, el, icon, inApp, logo, noteText, press, ring, t, tell, words } from "./base.js";
import { type } from "./box.js";
import { agent, chat, isGuest, KINDS, PROGRAMS, refresh, setting } from "./chat.js";
import { face } from "./list.js";
import { closeOver } from "./search.js";

const isOpen = () => Boolean(document.querySelector("dialog[open]"));
function sheet(cls, title, ...kids) {
  const node = el("dialog", cls, el("h2", "", title), ...kids);
  node.ariaLabel = title;
  node.addEventListener("close", () => {
    node.remove();
    tell({ sheet: isOpen() });
    if (document.activeElement === document.body) $("text").focus();
  });
  // A click beside it closes it, unless something is being typed into it.
  node.onmousedown = (e) => {
    const box = node.getBoundingClientRect();
    if (e.target === node && !node.querySelector(".key") && (e.clientX < box.left || e.clientX > box.right || e.clientY < box.top || e.clientY > box.bottom)) fade(node);
  };
  node.oncancel = (e) => {
    e.preventDefault();
    fade(node);
  };
  // The sheet itself takes the focus, so that no button looks chosen; Enter presses the blue one.
  node.tabIndex = -1;
  node.onkeydown = (e) => { if (e.key === "Enter" && e.target === node) node.querySelector(".foot .go")?.click(); };
  document.body.append(node);
  node.showModal();
  node.focus();
  tell({ sheet: true });
  return node;
}
const closeAll = () => document.querySelectorAll("dialog[open]").forEach((node) => node.close());
// How the owner closes one: it fades away.
function fade(node, answer) {
  if (calm.matches) return node.close(answer);
  node.classList.add("closing");
  setTimeout(() => node.close(answer), 150);
}
const closing = (e) => fade(e.currentTarget.closest("dialog"));
const foot = (...kids) => el("div", "foot", ...kids);
const done = () => press("btn go", "", closing, t("Done", "완료"));

// Asks before something is lost. Stands on another sheet if one is open.
export function sure(title, text, word) {
  return new Promise((answer) => {
    const node = sheet("sure", title, el("p", "lead", ...words(text)), foot(press("btn", "", closing, t("Cancel", "취소")), press("btn bad", "", () => fade(node, "yes"), word)));
    node.addEventListener("close", () => answer(node.returnValue === "yes"));
  });
}

/* The four AIs, each in the same way: what it is or how it stands, and one button for the next step */
const JOIN = t("join the chat", "채팅 들어가");
const ASKS = t("If it asks for permission, choose “don't ask again”.", "허락을 물으면 “don't ask again”을 고르세요.");
const WHAT = {
  pickle: t("An AI for errands such as bookings. Connect it once, with a free Cloudflare account.", "예약 같은 심부름을 하는 AI예요. 무료 Cloudflare 계정으로 한\u00a0번만 연결하면 돼요."),
  muse: t("Meta's AI, which also draws. Connect it once, with your phone.", "Meta의 AI예요. 그림도 그려요. 휴대폰으로 한\u00a0번만 연결하면 돼요."),
  claude: t(`Anthropic's AI for code. Open it and write “${JOIN}”. ${ASKS}`, `코드를 짜는 Anthropic의 AI예요. 열어서 “${JOIN}”라고 쓰세요. ${ASKS}`),
  codex: t(`OpenAI's AI for code. Open it and write “${JOIN}”. ${ASKS}`, `코드를 짜는 OpenAI의 AI예요. 열어서 “${JOIN}”라고 쓰세요. ${ASKS}`),
};
// How a Muse or a Pickle that is connected stands.
const stands = (a) => (a.note ? noteText(a.note) + "." : a.name === "pickle" ? t("Connected. Write to it, and it comes within 5 minutes.", "연결됐어요. 글을 쓰면 5분 안에 와요.")
  : t("Connected. Write to it, and it comes right away.", "연결됐어요. 글을 쓰면 바로 와요."));
function row(kind) {
  const [a] = chat.agents.filter((a) => a.kind === kind), names = chat.agents.filter((a) => a.kind === kind && a.state !== "away").map((a) => a.name).join(", ");
  if (!isGuest(kind)) return [kind, names ? t(`Here now: ${names}. For another, write “${JOIN}” in its window.`, `지금 있어요: ${names}. 더 부르려면 다른 창에도 “${JOIN}”라고 쓰세요.`) : WHAT[kind], t("Copy", "복사")];
  return [kind, a && (kind !== "muse" || a.paired) ? stands(a) : WHAT[kind], !a || kind === "muse" && !a.paired ? t("Connect", "연결") : kind === "pickle" && !a.seen ? t("Show Invitation", "초대장 보기") : t("Connection", "연결 보기")];
}
function copyJoin(e) {
  const button = e.currentTarget;
  copyText(JOIN);
  button.textContent = t("Copied", "복사됨");
  setTimeout(() => (button.textContent = t("Copy", "복사")), 1500);
}
function drawRows(list) {
  const rows = KINDS.map(row), look = JSON.stringify(rows);
  if (list.dataset.look === look) return;
  list.dataset.look = look;
  const line = (name, mark, title, text, word, act) => el("li", name, el("span", "tile", mark), el("span", "", el("b", "", title), el("small", "", ...words(text))), press("btn", "", act, word));
  const say = line("", ring("", { dot: true }), t("Say something", "말 걸기"), t("Write in the box below, and everyone gets it. For just one, click its name on the left.", "아래 칸에 쓰면 모두가 받아요. 한\u00a0명에게만 쓰려면 왼쪽에서 이름을 누르세요."), t("Try It", "써 보기"), () => {
    closeAll();
    $("text").focus();
    if (!$("text").value) type(t("Hello! What are you working on?", "안녕하세요! 지금 무슨 일을 하고 있나요?"));
  });
  list.replaceChildren(...rows.map(([kind, text, word]) => line(kind, (kind === "claude" || kind === "muse") && logo(kind), PROGRAMS[kind], text, word, { pickle: connectPickle, muse: connectMuse }[kind] || copyJoin)),
    ...(list.classList.contains("guide") ? [say] : []));
}
const rows = (cls = "") => {
  const list = el("ul", "set ais " + cls);
  drawRows(list);
  return list;
};

/* How to use it: in the empty chat, and in a sheet later */
export function openGuide() {
  closeAll();
  sheet("", t("How to Use", "사용법"), rows("guide"), foot(done()));
}
// What stands where no message does.
export function drawNothing() {
  const box = $("nothing");
  if (box.hidden) return;
  if (chat.view || chat.messages.length) {
    const say = t(`No messages with ${chat.view} yet.`, `${chat.view}: 아직 나눈 글이 없어요.`);
    if (box.textContent !== say) box.replaceChildren(el("p", "none", say));
  } else if (!box.querySelector(".guide")) {
    box.replaceChildren(el("div", "start", ring("gather", { dot: true }), el("h1", "", t("Bring your AIs into one room", "내 AI들을 한 채팅방에 모으세요")),
      el("p", "lead", el("span", "", t("Write here, and they read it and do the work.", "여기에 쓰면 AI들이 읽고 일해요.")), " ", el("span", "", t("You also see all they tell each other.", "AI끼리 나눈 이야기도 모두 보여요."))), rows("guide")));
  }
}

/* Settings */
let login, blocked = false; // what the app says of macOS: undefined until it did
export const setLogin = (on) => (login = Boolean(on), drawSheets());
export const setBlocked = (on) => (blocked = Boolean(on), drawSheets());
function toggle(name, act) {
  const box = el("input");
  box.type = "checkbox";
  box.setAttribute("role", "switch");
  box.ariaLabel = name;
  box.onchange = () => act(box.checked);
  const say = el("small", "");
  return { box, say, li: el("li", "", el("span", "", el("b", "", name), say), el("label", "switch", box, el("i"))) };
}
let drawSettings = null;
export function openSettings() {
  if (drawSettings) return;
  closeAll();
  closeOver();
  const atLogin = toggle(t("Open at Login", "로그인할 때 열기"), (on) => tell({ login: on }));
  const notify = toggle(t("Notifications", "알림"), (on) => setting({ notify: on }).catch((e) => (problem.textContent = e.message)).finally(drawSheets));
  const page = document.documentElement, size = el("small", ""), problem = el("p", "problem");
  const bigger = (by, name, sign) => press("round", name, () => {
    window.agentChat.zoom(by);
    drawSheets();
  }, sign);
  drawSettings = () => {
    // Only the app can open itself at login.
    atLogin.box.disabled = !inApp || login === undefined;
    atLogin.box.checked = Boolean(login);
    atLogin.say.textContent = t("Agent Chat starts together with your Mac.", "Mac을 켜면 Agent Chat도 같이 열려요.");
    notify.box.disabled = blocked;
    notify.box.checked = !blocked && chat.settings.notify !== false;
    notify.say.textContent = blocked ? t("macOS blocks them. Allow them in System Settings › Notifications › Agent Chat.", "macOS가 막고 있어요. 시스템 설정 › 알림 › Agent Chat에서 허용하세요.")
      : t("When something comes for you while you use another app.", "다른 앱을 쓰는 동안 나에게 온 글을 알려 줘요.");
    size.textContent = `${Math.round(parseFloat(page.style.fontSize || 10) * 10)}%`;
  };
  drawSettings();
  const node = sheet("", t("Settings", "설정"), el("ul", "set", atLogin.li, notify.li,
    el("li", "", el("span", "", el("b", "", t("Text Size", "글자 크기")), size), el("span", "sizes", bigger(-1, t("Smaller (⌘-)", "작게 (⌘-)"), "−"), bigger(1, t("Bigger (⌘+)", "크게 (⌘+)"), "+")))),
    rows(), el("ul", "set", el("li", "", el("span", "", el("b", "", t("Clear Chat History", "대화 기록 지우기")), el("small", "", t("This can't be undone. Your picture files stay on the Mac.", "되돌릴 수 없어요. 그림 파일은 Mac에 그대로 남아요."))), press("btn bad", "", clear, t("Clear…", "지우기…")))),
    problem, foot(done()));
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
  drawSettings?.();
  drawNothing();
}

/* Connecting Muse or Pickle. It takes two steps, and the hub knows which is done: the sheet looks there again and again and goes
   on by itself. now(link) says where it stands: at (the step), look (changes when it has to be drawn anew), and what to draw. */
function connecting({ path, title, lead, names, now, closed }) {
  const problem = el("p", "problem"), list = el("ol", "way", ...names.map((name) => el("li", "", el("b", "", name), el("div", "do"))));
  const end = el("div", "end"), buttons = foot();
  closeAll();
  const node = sheet("", title, el("p", "lead", ...words(lead)), list, end, buttons);
  let timer, drawn;
  const look = async () => {
    clearTimeout(timer);
    let link;
    try { [link] = await Promise.all([ask(path), refresh()]); } catch {}
    if (!node.open) return;
    if (link) {
      const { at, look: how, body = [], after = [], left = [] } = now(link, act);
      const key = JSON.stringify([at, how]);
      if (key !== drawn) {
        drawn = key;
        const isDone = at === names.length, had = document.activeElement;
        [...list.children].forEach((li, i) => {
          li.className = i < at ? "ok" : i === at ? "now" : "";
          li.lastChild.replaceChildren(...(i === at ? [problem, ...body] : []));
        });
        end.replaceChildren(...(isDone ? [problem, ...after] : []));
        buttons.replaceChildren(...left, isDone ? done() : press("btn", "", closing, t("Close", "닫기")));
        if (had?.isConnected && node.contains(had)) had.focus();
      }
    }
    clearTimeout(timer);
    timer = setTimeout(look, link ? 1200 : 2500);
  };
  // Does what a button stands for, then looks where that led.
  const act = (work, during) => async (e) => {
    const button = e.currentTarget, word = button.textContent;
    clearTimeout(timer);
    button.disabled = true;
    if (during) button.textContent = during;
    problem.replaceChildren();
    try { await work(); } catch (error) { problem.replaceChildren(icon("alert"), el("span", "", ...words(error.message))); }
    button.disabled = false;
    button.textContent = word;
    if (node.open) look();
  };
  node.addEventListener("close", () => {
    clearTimeout(timer);
    closed?.();
    refresh().catch(() => {});
  });
  look();
  return node;
}
function secret(name) {
  const box = el("input");
  box.type = "password";
  box.placeholder = box.ariaLabel = name;
  box.autocomplete = "off";
  box.spellcheck = false;
  box.onkeydown = (e) => { if (e.key === "Enter") box.nextElementSibling.click(); };
  return box;
}
const link = (url, name) => {
  const a = el("a", "", name);
  a.href = url;
  a.target = "_blank";
  a.rel = "noreferrer";
  return a;
};
const numbered = (...lines) => el("ol", "", ...lines.map((line) => el("li", "", ...[line].flat().flatMap((part) => (typeof part === "string" ? words(part) : part)))));
const state = (name, text) => el("p", "state", face(name), el("span", "", ...words(text)));
const wrong = (text) => el("p", "problem", icon("alert"), el("span", "", ...words(text)));

const PAIRING = {
  waiting: [t("Waiting for your phone…", "휴대폰을 기다리고 있어요…")],
  phone: [t("Your phone found this Mac. Finish in the Muse app.", "휴대폰이 이 Mac을 찾았어요. Muse 앱에서 마저 진행하세요.")],
  off: [t("Bluetooth is off. Turn it on in Control Center or System Settings, and this goes on by itself.", "Bluetooth가 꺼져 있어요. 제어 센터나 시스템 설정에서 켜면 바로 이어서 연결해요."), true],
  denied: [t("Agent Chat may not use Bluetooth. Allow it in System Settings › Privacy & Security › Bluetooth, then try again.",
             "Agent Chat이 Bluetooth를 쓸 수 없어요. 시스템 설정 › 개인정보 보호 및 보안 › Bluetooth에서 허용하고 다시 시도하세요."), true],
  failed: [t("It did not work. Try again, or enter another key.", "연결하지 못했어요. 다시 시도하거나 키를 바꿔 보세요."), true],
  expired: [t("Ten minutes passed without your phone. Put it next to this Mac, turn on its Bluetooth and try again.",
              "10분 동안 휴대폰이 연결되지 않아서 멈췄어요. 휴대폰을 Mac 옆에 두고 Bluetooth를 켠 뒤 다시 시도하세요."), true],
};
function connectMuse() {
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
      "한\u00a0번만 하면 돼요. Muse 앱이 있는 휴대폰을 Mac 옆에 두세요. Muse는 이 채팅의 글을 모두 볼 수 있어요."),
    names: [t("Get a key for Muse", "Muse 연결 키 받기"), t("Add this Mac in the Muse app", "휴대폰의 Muse 앱에 이 Mac 추가하기")],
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

// Cloudflare opens its form with the permissions already filled in.
const TOKEN_PAGE = "https://dash.cloudflare.com/profile/api-tokens?permissionGroupKeys=" + encodeURIComponent(JSON.stringify(
  [{ key: "workers_scripts", type: "edit" }, { key: "account_settings", type: "read" }])) + "&accountId=%2A&zoneId=all&name=Agent%20Chat";
function connectPickle() {
  const token = secret(t("Cloudflare token", "Cloudflare 토큰"));
  let copied = false, row;
  const invite = async () => {
    copyText((await ask("/api/pickle", { invite: true })).text);
    copied = true;
  };
  const leave = async () => {
    if (!await sure(t("Disconnect Pickle?", "Pickle 연결을 끊을까요?"), t("This Mac forgets the connection. Then tell Pickle in its app: “Delete the job that checks Agent Chat.” And in Cloudflare, under Workers, delete what starts with agent-chat-.",
      "이 Mac에서 연결을 지워요. 그다음 Pickle 앱에서 “Agent Chat을 확인하는 작업을 지워 줘”라고 하세요. Cloudflare의 Workers에서 agent-chat-으로 시작하는 항목도 지우세요."), t("Disconnect", "연결 끊기"))) return;
    await ask("/api/pickle", { disconnect: true });
  };
  connecting({
    path: "/api/pickle",
    title: t("Connect Pickle", "Pickle 연결"),
    lead: t("You do this once. Pickle works outside this Mac, so the app makes a private connection between the two with Cloudflare, an internet service. It is free.",
      "한\u00a0번만 하면 돼요. Pickle은 이 Mac 밖에서 일해서, 인터넷 서비스인 Cloudflare에 둘만 쓰는 연결을 만들어요. 무료예요."),
    names: [t("Get a token from Cloudflare", "Cloudflare에서 토큰 받기"), t("Send Pickle the invitation", "Pickle에게 초대장 보내기")],
    now(link_, act) {
      const at = !link_.set_up ? 0 : link_.came ? 2 : 1, pickle = agent("pickle");
      // Made once: what is typed must stay while the sheet looks again and again.
      row ||= el("div", "key", token, press("btn go", "", act(async () => {
        await ask("/api/pickle", { token: token.value }, 120);
        token.value = "";
      }, t("Connecting…", "연결하는 중…")), t("Connect", "연결")));
      const body = at === 0 ? [
        numbered([t("Open the ", ""), link(TOKEN_PAGE, t("Cloudflare token page", "Cloudflare 토큰 페이지")), t(" and sign in. A new account is free.", "를 열고 로그인하세요. 처음이면 무료로 가입하세요.")],
          t("Under “Account Resources”, choose your account.", "“Account Resources”에서 내 계정을 고르세요."),
          t("Press “Continue to summary”, then “Create Token”. The long text that comes is the token: copy all of it.", "“Continue to summary”와 “Create Token”을 차례로 누르세요. 나온 긴 글자가 토큰이에요. 끝까지 복사하세요."),
          t("Paste it here. The app uses it once and does not keep it.", "여기에 붙여 넣으세요. 앱이 한\u00a0번만 쓰고 저장하지 않아요.")),
        row]
        : !link_.connected ? [pickle?.note ? wrong(noteText(pickle.note)) : el("p", "", ...words(t("Connecting… The first time can take a few minutes.", "연결하고 있어요… 처음에는 몇 분 걸릴 수 있어요.")))]
        : link_.invites ? [el("p", "", ...words(t("Copy it and send it to Pickle in the Pickle app. It is in English, but Pickle answers in your language. It holds the key to this chat, so send it to nobody else.",
            "복사해서 Pickle 앱에서 Pickle에게 보내세요. 글은 영어지만 Pickle은 한국어로 답해요. 이 채팅의 열쇠가 들어 있으니 다른 사람에게는 보내지 마세요."))),
          press("btn go", "", act(invite), copied ? t("Copy Again", "다시 복사") : t("Copy Invitation", "초대장 복사")), copied && el("p", "", t("Copied. Waiting for Pickle…", "복사했어요. Pickle을 기다리고 있어요…"))].filter(Boolean)
        : [el("p", "", ...words(t("Connected. Tell Pickle “join the chat” in the Pickle app.", "연결됐어요. Pickle 앱에서 “채팅 들어가”라고 하세요.")))];
      const says = pickle ? stands(pickle) : t("Connecting to Pickle…", "Pickle에 연결하고 있어요…");
      const again = link_.invites && link_.connected && el("p", "", ...words(t("If Pickle forgot how to join, send it the invitation again.", "Pickle이 들어오는 방법을 잊었으면 초대장을 다시 보내세요.")), " ",
        press("more", "", act(invite), copied ? t("Copied", "복사됨") : t("Copy Invitation", "초대장 복사")));
      return { at, look: [link_, says, copied], body, after: [state("pickle", says), again].filter(Boolean), left: link_.set_up ? [press("btn bad left", "", act(leave), t("Disconnect", "연결 끊기"))] : [] };
    },
  });
}
