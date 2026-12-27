// Sheets: how to use it, the settings, connecting Muse and Pickle, and what asks before something is lost.
// All of it is written for somebody who sees it for the first time.
import { $, ask, calm, copyText, el, icon, inApp, logo, noteText, onPhone, press, ring, t, tell, words } from "../shared/base.js";
import { letGo, type } from "./box.js";
import { agent, chat, isGuest, KINDS, PROGRAMS, refresh, setting, setView } from "../shared/chat.js";
import { face, isSlow } from "./list.js";
import { closeOver } from "./search.js";

// The app around the page darkens its edges along with it.
const isOpen = () => Boolean(document.querySelector("dialog[open]:not(.closing)"));
const sayOpen = () => tell({ sheet: isOpen(), shade: isOpen() ? "sheet" : "" });
function sheet(cls, title, ...kids) {
  const node = el("dialog", cls, el("h2", "", title), ...kids);
  node.ariaLabel = title;
  node.addEventListener("close", () => {
    node.remove();
    sayOpen();
    if (!onPhone && document.activeElement === document.body) $("text").focus();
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
  node.scrollTop = 0; // showModal goes to the first button, which may stand at the end
  sayOpen();
  return node;
}
const closeAll = () => document.querySelectorAll("dialog[open]").forEach((node) => node.close());
// How the owner closes one: it fades away.
function fade(node, answer) {
  if (calm.matches) return node.close(answer);
  node.classList.add("closing");
  sayOpen();
  setTimeout(() => node.close(answer), 150);
}
const closing = (e) => fade(e.currentTarget.closest("dialog"));
const foot = (...kids) => el("div", "foot", ...kids);
const done = () => press("btn go", "", closing, t("Done", "완료"));

// Asks before something is lost. Stands on another sheet if one is open.
export function sure(title, text, word) {
  return new Promise((answer) => {
    // On the phone the button that loses something may come up right under the finger, and the second tap of two is no answer.
    const since = Date.now(), yes = () => (onPhone && Date.now() - since < 500 ? undefined : fade(node, "yes"));
    const node = sheet("sure", title, el("p", "lead", ...words(text)), foot(press("btn", "", closing, t("Cancel", "취소")), press("btn bad", "", yes, word)));
    node.addEventListener("close", () => answer(node.returnValue === "yes"));
  });
}

/* The four AIs, each in the same way: what it is or how it stands, and one button for the next step */
const JOIN = t("join the chat", "채팅 들어가"), SHOWN = JOIN.replaceAll(" ", "\u00a0"); // in one piece where it is read
const ASKS = t("If it asks for permission, choose “don't ask again”.", "허락을 물으면 “don't ask again”을 고르세요.");
const ON_MAC = onPhone ? [" on your Mac", "Mac에서 "] : ["", ""];
const WHAT = {
  pickle: t("An AI for errands such as bookings. Connect it once, with a free Cloudflare account.", "예약 같은 심부름을 하는 AI예요. 무료 Cloudflare 계정으로 한\u00a0번만 연결하면 돼요."),
  muse: t("Meta's AI, which also draws. Connect it once, with your phone.", "Meta의 AI예요. 그림도 그려요. 핸드폰으로 한\u00a0번만 연결하면 돼요."),
  claude: t(`Anthropic's AI for code. Open it${ON_MAC[0]} and write “${SHOWN}”. ${ASKS}`, `코드를 짜는 Anthropic의 AI예요. ${ON_MAC[1]}열어서 “${SHOWN}”라고 쓰세요. ${ASKS}`),
  codex: t(`OpenAI's AI for code. Open it${ON_MAC[0]} and write “${SHOWN}”. ${ASKS}`, `코드를 짜는 OpenAI의 AI예요. ${ON_MAC[1]}열어서 “${SHOWN}”라고 쓰세요. ${ASKS}`),
};
// How a Muse or a Pickle that is connected stands.
const stands = (a) => (a.note ? noteText(a.note) + "." : isSlow(a) ? t("Connected. Write to it, and it comes within 5 minutes.", "연결됐어요. 글을 쓰면 5분 안에 와요.")
  : t("Connected. Write to it, and it comes right away.", "연결됐어요. 글을 쓰면 바로 와요."));
function row(kind) {
  const [a] = chat.agents.filter((a) => a.kind === kind), names = chat.agents.filter((a) => a.kind === kind && a.state !== "away").map((a) => a.name).join(", ");
  if (!isGuest(kind)) return [kind, names ? t(`Here now: ${names}. For another, write “${SHOWN}” in its window.`, `지금 있어요: ${names}. 더 부르려면 ${onPhone ? "Mac의 " : ""}다른 창에도 “${SHOWN}”라고 쓰세요.`) : WHAT[kind], t("Copy", "복사")];
  return [kind, a && (kind !== "muse" || a.paired) ? stands(a) : WHAT[kind] + (onPhone ? t(" Do that on your Mac.", " 연결은 Mac에서 해요.") : ""), !a || kind === "muse" && !a.paired ? t("Connect", "연결") : kind === "pickle" && !a.seen ? t("Show Invitation", "초대장 보기") : t("Connection", "연결 보기")];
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
  const line = (name, mark, title, text, word, act) => el("li", name, el("span", "tile", mark), el("span", "", el("b", "", title), el("small", "", ...words(text))), act && press("btn", "", act, word));
  const say = line("", ring("", { dot: true }), t("Say something", "말 걸기"), t("Write in the box below the chat, and everyone gets it. For just one, " + (onPhone ? "tap its name under “AIs”." : "click its name on the left."), "대화 아래 칸에 쓰면 모두가 받아요. 한\u00a0명에게만 쓰려면 " + (onPhone ? "AI 메뉴" : "왼쪽") + "에서 이름을 누르세요."), t("Try It", "써 보기"), () => {
    closeAll();
    closeOver();
    setView(null);
    // It is no answer to a question that is open.
    while (letGo()) continue;
    $("text").focus();
    if (!$("text").value) type(t("Hello! What are you working on?", "안녕하세요! 지금 무슨 일을 하고 있나요?"));
  });
  list.replaceChildren(...rows.map(([kind, text, word]) => line(kind, (kind === "claude" || kind === "muse") && logo(kind), PROGRAMS[kind], text, word, !onPhone && ({ pickle: connectPickle, muse: connectMuse }[kind] || copyJoin))),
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
// The same four, to see how they are connected.
function openAIs() {
  closeAll();
  sheet("", t("Your AIs", "AI 연결"), rows(), foot(done()));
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
    const what = link && await now(link, act);
    if (!node.open) return;
    if (what) {
      const { at, look: how, body = [], after = [], left = [] } = what;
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
    timer = setTimeout(look, what ? 1200 : 2500);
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
  waiting: [t("Waiting for your phone…", "핸드폰을 기다리고 있어요…")],
  phone: [t("Your phone found this Mac. Finish in the Muse app.", "핸드폰이 이 Mac을 찾았어요. Muse 앱에서 마저 진행하세요.")],
  off: [t("Bluetooth is off. Turn it on in Control Center or System Settings, and this goes on by itself.", "Bluetooth가 꺼져 있어요. 제어 센터나 시스템 설정에서 켜면 바로 이어서 연결해요."), true],
  denied: [t("Agent Chat may not use Bluetooth. Allow it in System Settings › Privacy & Security › Bluetooth, then try again.",
             "Agent Chat이 Bluetooth를 쓸 수 없어요. 시스템 설정 › 개인정보 보호 및 보안 › Bluetooth에서 허용하고 다시 시도하세요."), true],
  failed: [t("It did not work. Try again, or enter another key.", "연결하지 못했어요. 다시 시도하거나 키를 바꿔 보세요."), true],
  expired: [t("Ten minutes passed without your phone. Put it next to this Mac, turn on its Bluetooth and try again.",
              "10분 동안 핸드폰이 연결되지 않아서 멈췄어요. 핸드폰을 Mac 옆에 두고 Bluetooth를 켠 뒤 다시 시도하세요."), true],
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

// Pickle and the phone reach this Mac through Cloudflare. The token is needed once for the two.
// Cloudflare opens its form with the permissions already filled in.
const TOKEN_PAGE = "https://dash.cloudflare.com/profile/api-tokens?permissionGroupKeys=" + encodeURIComponent(JSON.stringify(
  [{ key: "workers_scripts", type: "edit" }, { key: "account_settings", type: "read" }])) + "&accountId=%2A&zoneId=all&name=Agent%20Chat";
const OVER_CLOUDFLARE = t("Connect with Cloudflare", "Cloudflare에 연결하기");
// The first step of both: body(link, act) draws it. Where the other one is connected already, begin(link) takes it at once.
function overCloudflare(path) {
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
const CONNECTING = t("Connecting… The first time can take a few minutes.", "연결하고 있어요… 처음에는 몇 분 걸릴 수 있어요.");
function connectPickle() {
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

/* The owner's phone */
const phoneStands = (link) => (link.here ? t("Your phone is connected.", "핸드폰이 연결돼 있어요.") : link.problem ? noteText(link.problem) + "."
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
function connectPhone() {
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
