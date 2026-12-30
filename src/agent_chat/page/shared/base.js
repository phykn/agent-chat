// What every part of the page uses: the language, new nodes, marks, times, and calls to the hub.
export const $ = (id) => document.getElementById(id);
export const KO = navigator.language.toLowerCase().startsWith("ko");
export const t = (en, ko) => (KO ? ko : en);
export const many = (n, one) => `${n} ${one}${n === 1 ? "" : "s"}`; // in English; Korean has one form
export const calm = matchMedia("(prefers-reduced-motion: reduce)");
// The app around this page, on the Mac or on the owner's phone; in a browser there is none.
const phone = window.agentPhone;
const app = window.webkit?.messageHandlers?.chat || phone && { postMessage: (message) => phone.tell(JSON.stringify(message)) };
export const inApp = Boolean(app);
export const onPhone = Boolean(phone);
export const tell = (message) => app?.postMessage(message);
// Whether the app can write down what is said. That of a phone may be older than this page.
export const canListen = onPhone ? typeof phone.canListen === "function" && phone.canListen() : inApp;

export function el(tag, cls, ...kids) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  node.append(...kids.filter((kid) => kid || kid === 0));
  return node;
}

// Without its key, which a phone does not have.
export const named = (label) => (onPhone ? label.replace(/ \([^()]*(⌘|Esc|Enter|←|→)[^()]*\)$/, "") : label);
export function press(cls, label, act, ...kids) {
  const node = el("button", cls, ...kids);
  node.type = "button";
  if (label) node.title = node.ariaLabel = named(label);
  if (act) node.onclick = act;
  return node;
}

function svg(box, inner, cls) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  node.setAttribute("viewBox", box);
  node.setAttribute("aria-hidden", "true");
  if (cls) node.setAttribute("class", cls);
  node.innerHTML = inner; // our own constant shapes, never the text of a message
  return node;
}

// Icons: Lucide (ISC license, https://lucide.dev), inlined so the page needs no network. At 16 px a straight line is sharp on
// every screen if it lies at an odd multiple of .75.
const ICONS = {
  gear: '<path d="M9.671 4.136a2.34 2.34 0 0 1 4.659 0 2.34 2.34 0 0 0 3.319 1.915 2.34 2.34 0 0 1 2.33 4.033 2.34 2.34 0 0 0 0 3.831 2.34 2.34 0 0 1-2.33 4.033 2.34 2.34 0 0 0-3.319 1.915 2.34 2.34 0 0 1-4.659 0 2.34 2.34 0 0 0-3.32-1.915 2.34 2.34 0 0 1-2.33-4.033 2.34 2.34 0 0 0 0-3.831A2.34 2.34 0 0 1 6.35 6.051a2.34 2.34 0 0 0 3.319-1.915"/><circle cx="12" cy="12" r="3"/>',
  up: '<path d="m6 11 6-6 6 6"/><path d="M12 19V5"/>',
  down: '<path d="M12 5v14"/><path d="m18 13-6 6-6-6"/>',
  copy: '<rect width="13.5" height="13.5" x="8.25" y="8.25" rx="3"/><path d="M3.9 15.6a2.2 2.2 0 0 1-1.65-2.1V5.25a3 3 0 0 1 3-3h8.25a2.2 2.2 0 0 1 2.1 1.65"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  x: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
  leave: '<path d="M9 20.25H6A2.25 2.25 0 0 1 3.75 18V6A2.25 2.25 0 0 1 6 3.75h3"/><path d="m15.75 17 5-5-5-5"/><path d="M20.75 12H9"/>',
  enter: '<path d="M15 20.25h3A2.25 2.25 0 0 0 20.25 18V6A2.25 2.25 0 0 0 18 3.75h-3"/><path d="m10 17 5-5-5-5"/><path d="M15 12H3.25"/>',
  chat: '<path d="M7.9 20A9 9 0 1 0 4 16.1L2 22Z"/>',
  bot: '<path d="M12 8V4.5H8.5"/><rect width="16.5" height="12" x="3.75" y="8" rx="3"/><path d="M1.5 14h2.25"/><path d="M20.25 14h2.25"/><path d="M15 13v2"/><path d="M9 13v2"/>',
  help: '<circle cx="12" cy="12" r="9.5"/><path d="M9.2 9.2a2.9 2.9 0 0 1 5.6 1c0 1.9-2.8 2.8-2.8 2.8"/><path d="M12 16.8h.01"/>',
  side: '<rect width="19.5" height="16.5" x="2.25" y="3.75" rx="3.5"/><path d="M8.25 3.75v16.5"/>',
  find: '<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/>',
  photo: '<rect width="19.5" height="16.5" x="2.25" y="3.75" rx="3.5"/><circle cx="8" cy="9.25" r="1.5"/><path d="m21.75 15.75-4.6-4.3a2 2 0 0 0-2.8 0L5.4 19.9"/>',
  reply: '<path d="M9 16 4 11l5-5"/><path d="M4 11h10a6 6 0 0 1 6 6v1"/>',
  chev: '<path d="m6 9 6 6 6-6"/>',
  mic: '<rect width="6" height="12.5" x="9" y="2.5" rx="3"/><path d="M18.5 10.5v1a6.5 6.5 0 0 1-13 0v-1"/><path d="M12 18v3.5"/>',
  stop: '<rect width="10" height="10" x="7" y="7" rx="2" fill="currentColor"/>',
  left: '<path d="m15 18-6-6 6-6"/>',
  right: '<path d="m9 18 6-6-6-6"/>',
  alert: '<circle cx="12" cy="12" r="9.5"/><path d="M12 7.5V13"/><path d="M12 16.5h.01"/>',
  bang: '<path d="M12 5.5v7.5"/><path d="M12 18h.01"/>',
};
export const icon = (name) => svg("0 0 24 24", ICONS[name], "icon");

// The three arcs of the app icon: thin around a face, else thick as in the icon, where the dot is the owner.
export function ring(cls = "", { thin, dot } = {}) {
  const [r, width] = thin ? [44, 9] : [32, 17];
  const arc = (color, from) => `<circle class="${color}" cx="50" cy="50" r="${r}" stroke-width="${width}" pathLength="360" stroke-dasharray="82 278" stroke-dashoffset="${-from}"/>`;
  return svg("0 0 100 100", arc("g", 169) + arc("o", 289) + arc("b", 49) + (dot ? '<circle class="dot" cx="50" cy="50" r="8"/>' : ""), "ring " + cls);
}

// Claude's and Muse's marks are those of their makers.
const MARKS = {
  claude: ["0 0 248 248", "M52.4285 162.873L98.7844 136.879L99.5485 134.602L98.7844 133.334H96.4921L88.7237 132.862L62.2346 132.153L39.3113 131.207L17.0249 130.026L11.4214 128.844L6.2 121.873L6.7094 118.447L11.4214 115.257L18.171 115.847L33.0711 116.911L55.485 118.447L71.6586 119.392L95.728 121.873H99.5485L100.058 120.337L98.7844 119.392L97.7656 118.447L74.5877 102.732L49.4995 86.1905L36.3823 76.62L29.3779 71.7757L25.8121 67.2858L24.2839 57.3608L30.6515 50.2716L39.3113 50.8623L41.4763 51.4531L50.2636 58.1879L68.9842 72.7209L93.4357 90.6804L97.0015 93.6343L98.4374 92.6652L98.6571 91.9801L97.0015 89.2625L83.757 65.2772L69.621 40.8192L63.2534 30.6579L61.5978 24.632C60.9565 22.1032 60.579 20.0111 60.579 17.4246L67.8381 7.49965L71.9133 6.19995L81.7193 7.49965L85.7946 11.0443L91.9074 24.9865L101.714 46.8451L116.996 76.62L121.453 85.4816L123.873 93.6343L124.764 96.1155H126.292V94.6976L127.566 77.9197L129.858 57.3608L132.15 30.8942L132.915 23.4505L136.608 14.4708L143.994 9.62643L149.725 12.344L154.437 19.0788L153.8 23.4505L150.998 41.6463L145.522 70.1215L141.957 89.2625H143.994L146.414 86.7813L156.093 74.0206L172.266 53.698L179.398 45.6635L187.803 36.802L193.152 32.5484H203.34L210.726 43.6549L207.415 55.1159L196.972 68.3492L188.312 79.5739L175.896 96.2095L168.191 109.585L168.882 110.689L170.738 110.53L198.755 104.504L213.91 101.787L231.994 98.7149L240.144 102.496L241.036 106.395L237.852 114.311L218.495 119.037L195.826 123.645L162.07 131.592L161.696 131.893L162.137 132.547L177.36 133.925L183.855 134.279H199.774L229.447 136.524L237.215 141.605L241.8 147.867L241.036 152.711L229.065 158.737L213.019 154.956L175.45 145.977L162.587 142.787H160.805V143.85L171.502 154.366L191.242 172.089L215.82 195.011L217.094 200.682L213.91 205.172L210.599 204.699L188.949 188.394L180.544 181.069L161.696 165.118H160.422V166.772L164.752 173.152L187.803 207.771L188.949 218.405L187.294 221.832L181.308 223.959L174.813 222.777L161.187 203.754L147.305 182.486L136.098 163.345L134.745 164.2L128.075 235.42L125.019 239.082L117.887 241.8L111.902 237.31L108.718 229.984L111.902 215.452L115.722 196.547L118.779 181.541L121.58 162.873L123.291 156.636L123.14 156.219L121.773 156.449L107.699 175.752L86.304 204.699L69.3663 222.777L65.291 224.431L58.2867 220.768L58.9235 214.27L62.8713 208.48L86.304 178.705L100.44 160.155L109.551 149.507L109.462 147.967L108.959 147.924L46.6977 188.512L35.6182 189.93L30.7788 185.44L31.4156 178.115L33.7079 175.752L52.4285 162.873Z"],
  muse: ["0 0 100 100", "M24.6257 16.1214C28.2365 16.1214 30.8187 18.9408 30.8187 23.3643C30.8185 27.7868 30.1055 31.7765 28.9225 40.2466C28.0743 46.1813 26.62 55.2418 26.0132 59.0088C27.1782 56.7815 29.9074 51.5757 30.3914 50.5982C36.1081 39.061 42.0657 28.7544 43.7826 26.0254C46.0594 22.382 48.062 20.9229 51.1597 20.9229C52.7685 20.923 54.6826 21.7357 55.6315 22.819C56.9178 24.2895 57.1859 26.6602 57.1411 29.244C57.0738 33.2073 56.5599 39.5264 55.8553 46.5698C55.5416 49.7057 54.9365 56.1066 54.5288 60.4004C58.1883 53.8532 64.9609 41.8109 67.6921 37.6058C70.0727 33.9402 72.466 31.5797 75.6836 31.5796C78.4595 31.5796 81.8809 33.5416 81.6772 38.7573C81.3774 46.4556 80.2673 63.2232 79.7607 70.7479C83.1662 65.7913 87.6377 58.4543 89.3148 55.6966C91.0104 52.908 92.75 50.6542 95.3898 50.5778C98.0987 50.4995 99.913 52.341 99.9959 55.1839C100.078 58.0277 98.3835 61.2256 96.1344 64.856C93.6937 68.7957 90.9621 73.0123 87.6383 76.9491C84.3148 80.8856 81.2604 83.8782 76.5991 83.8786C72.4243 83.8786 69.4869 81.1043 69.283 76.0254C69.1768 73.364 69.6804 67.6405 70.0602 63.1673C70.5 57.9875 71.0315 52.9861 71.403 49.6786C67.7337 56.3979 60.0101 70.4676 56.5348 75.9603C53.1343 81.3339 51.4774 83.2269 47.8882 83.2275C44.2977 83.2275 42.7226 80.6416 42.6717 76.7497C42.6142 72.5285 45.7852 47.1821 46.8587 38.737C45.1183 42.4616 40.839 51.6056 38.1551 57.0435C35.5587 62.3055 31.204 71.3978 28.0436 76.6357C25.7668 80.4094 23.2092 83.2273 19.4173 83.2275C15.6252 83.2275 13.4847 80.6784 13.4847 76.5788C13.4847 72.4794 14.6716 65.6492 15.9465 57.1777C16.5839 53.0781 17.3108 48.6133 18.1315 43.8761C18.7324 40.448 19.7764 34.4169 20.4183 30.7129C17.502 35.2539 12.2536 43.4278 10.6567 45.8903C8.88113 48.6291 7.28747 50.626 4.64681 50.6266C1.7329 50.6266 0.000532901 48.3522 0 45.7113C0 43.0703 1.34323 41.0344 3.52376 37.4512C6.32403 32.8465 11.3578 26.57 14.1154 23.2747C17.3656 19.3912 20.6139 16.1219 24.6257 16.1214Z"],
};
export const logo = (name) => svg(MARKS[name][0], `<path fill="currentColor" d="${MARKS[name][1]}"/>`, "logo");

// Short words stay whole where keep-all would still break them: "(1024x1536)", "config.toml".
export function words(text) {
  return text.split(/(?<!\S)(?=\S{0,22}[^\s\p{L}\p{N}][\p{L}\p{N}])(\S{2,24})(?!\S)/u)
    .map((part, i) => (i % 2 ? el("span", "whole", part) : part));
}

/* Times. The day stands on a line of its own, so a message shows only the hour. */
export const ms = (at) => new Date(at).getTime();
const CLOCK = new Intl.DateTimeFormat([], { hour: "numeric", minute: "2-digit" });
export const timeOf = (at) => CLOCK.format(new Date(at));
// From the one to the other: "오후 2:10~3:05".
export const timesOf = (from, to) => (timeOf(from) === timeOf(to) ? timeOf(to) : CLOCK.formatRange(new Date(from), new Date(to)));
export const dayKey = (at) => new Date(at).toDateString();
// Making such a format takes longer than using it, and the bar asks for the day while the chat scrolls.
const DAY = { month: "long", day: "numeric" }, WHOLE_DAY = { ...DAY, weekday: "long" }, WITH_YEAR = { ...WHOLE_DAY, year: "numeric" }, formats = new Map();
const written = (day, how) => (formats.get(how) || formats.set(how, new Intl.DateTimeFormat([], how)).get(how)).format(day);
export function dayOf(at, isShort) {
  const day = new Date(at), today = new Date();
  if (dayKey(day) === dayKey(today)) return t("Today", "오늘");
  if (dayKey(day) === dayKey(new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1))) return t("Yesterday", "어제");
  return written(day, isShort ? DAY : day.getFullYear() === today.getFullYear() ? WHOLE_DAY : WITH_YEAR);
}
// How long since then: "2분", in English "2 min".
export function span(at) {
  const minutes = Math.floor((Date.now() - ms(at)) / 60000);
  return minutes < 1 ? t("now", "방금") : minutes < 60 ? t(`${minutes} min`, `${minutes}분`) : minutes < 1440 ? t(`${Math.floor(minutes / 60)} h`, `${Math.floor(minutes / 60)}시간`)
    : t(`${Math.floor(minutes / 1440)} d`, `${Math.floor(minutes / 1440)}일`);
}
export const isNow = (at) => Date.now() - ms(at) < 60000;
export const ago = (at) => (isNow(at) ? t("just now", "방금") : t(`${span(at)} ago`, `${span(at)} 전`));
export const lasting = (at) => t(`for ${span(at)}`, `${span(at)}째`);
export const atWork = (at) => (isNow(at) ? t("at work", "작업 중") : t(`at work ${lasting(at)}`, `${lasting(at)} 작업 중`));

/* What the hub says by itself. {} is an agent's name; no Korean particle after it that would depend on how it sounds. */
const LINES = {
  "{} read this twice and did not answer. Ask again if you still need it.": "{}: 두 번 읽고도 답이 없어요. 아직 필요하면 다시 말해 주세요.",
  "{} left the chat without answering.": "{}: 답하지 않고 나갔어요.",
  "{} cannot come right now. It gets this when it is back.": "{}: 지금은 못 와요. 돌아오면 이 글을 받아요.",
  "{} was stopped before it answered this.": "{}: 답하기 전에 멈췄어요.",
  "The chat was cleared before {} answered this. Ask again if you still need it.": "{}의 답이 오기 전에 대화를 지웠어요. 아직 필요하면 다시 부탁하세요.",
  "These two asked each other too many questions, so they stop here. Only the owner can let them go on, by writing to one of them.": "둘이 서로 너무 많이 되물어서 여기서 멈췄어요. 이어서 하게 하려면 한쪽에 글을 쓰세요.",
  "Muse is not connected. Connect it in Settings": "Muse가 연결돼 있지 않아요. 설정에서 연결하세요",
  "Muse is asleep. Open the Muse app once": "Muse가 잠들었어요. Muse 앱을 한 번 열어 주세요",
  "No connection to Muse. Check the internet, then open the Muse app": "Muse에 연결되지 않아요. 인터넷을 확인하고 Muse 앱을 열어 보세요",
  "Did not come. Say “check the chat” in the Muse app": "불러도 안 와요. Muse 앱에서 “채팅 확인해”라고 해 주세요",
  "Did not come. Look at its window": "불러도 안 와요. 그 창을 확인해 주세요",
  "Stopped in its window. Write anything there, and it goes on": "그 창에서 멈췄어요. 거기에 아무 말이나 쓰면 이어서 해요",
  "It has reached its usage limit. It goes on after the reset": "사용 한도를 다 썼어요. 한도가 풀리면 이어서 해요",
  "Its last turn failed. Look at its window": "오류가 나서 멈췄어요. 그 창을 확인해 주세요",
  "It could not work with its window closed. Open the window and look there": "창이 닫힌 채로는 일하지 못했어요. 창을 열어 확인해 주세요",
  "Its window is open, but the app cannot reach it. Write “join the chat” there": "창은 열려 있는데 연결이 끊겼어요. 그 창에 “채팅 들어가”라고 써 주세요",
  "Pairing needs the Agent Chat app.": "Agent Chat 앱에서 연결하세요.",
  "Pickle has not come yet. Send it the invitation in Settings": "Pickle이 아직 안 왔어요. 설정에 있는 초대장을 보내 주세요",
  "Not here. Say “join the chat” in the Pickle app": "지금 없어요. Pickle 앱에서 “채팅 들어가”라고 해 주세요",
  "No connection to Pickle. Check the internet": "Pickle에 연결되지 않아요. 인터넷을 확인하세요",
  "The connection to Pickle is gone. Disconnect Pickle in Settings and connect it again": "Pickle과의 연결이 지워졌어요. 설정에서 연결을 끊고 다시 연결하세요",
  "Cloudflare has a problem, so Pickle cannot be reached. The app keeps trying": "Cloudflare에 문제가 생겨 Pickle과 연결되지 않아요. 앱이 계속 다시 시도해요",
  "Pickle is already being connected.": "이미 연결하는 중이에요.",
  "Cloudflare first wants your email address confirmed. Open the link it mailed you, then try again.": "Cloudflare 메일 인증이 아직 안 됐어요. 받은 메일의 링크를 누르고 다시 시도하세요.",
  "Cloudflare did not accept this token. Make a new one with the link below and copy all of it.": "이 토큰은 쓸 수 없어요. 아래 링크에서 새로 만들어 끝까지 복사하세요.",
  "This token is for several Cloudflare accounts. Make a new one and choose a single account under Account Resources.": "여러 Cloudflare 계정용 토큰이에요. Account Resources에서 계정을 하나만 골라 새로 만드세요.",
  "Cloudflare cannot be reached. Check the internet and try again.": "Cloudflare에 연결되지 않아요. 인터넷을 확인하고 다시 시도하세요.",
  "Cloudflare could not make the connection. Try again later.": "Cloudflare가 연결을 만들지 못했어요. 잠시 뒤 다시 시도하세요.",
  "The connection in Cloudflare is gone. Make a new token to connect again.": "Cloudflare에 있던 연결이 지워졌어요. 토큰을 새로 만들어 다시 연결하세요.",
  "This Cloudflare account has a connection of Agent Chat already.": "이 Cloudflare 계정에는 Agent Chat 연결이 이미 있어요.",
  "The disk with this picture is not connected.": "이 그림이 있는 디스크가 연결돼 있지 않아요.",
  "This picture is no longer there.": "그림 파일이 없어졌어요.",
  "Claude Code is not logged in. Open its window, or run “claude” in Terminal and log in": "Claude Code에 로그인이 안 돼 있어요. 창을 열거나, 터미널에서 claude를 실행해 로그인하세요",
  "Its window is closed, and its folder or its conversation is gone. So it cannot be opened": "창이 닫혀 있고, 일하던 폴더나 대화가 없어져서 열지 못해요",
  "Its window is closed, and the app cannot open it. Open it yourself": "창이 닫혀 있는데 앱이 열지 못해요. 직접 열어 주세요",
  "It is not at work any more.": "이미 일이 끝났어요.",
  "It is not in the chat any more.": "이미 채팅에서 나갔어요.",
  "It cannot be brought back any more.": "이제는 여기서 다시 부를 수 없어요.",
  "This question is settled by now.": "그사이 끝난 질문이에요.",
  // As earlier versions wrote them into the chat.
  "{} was stopped in its window before it answered this.": "{}: 답하기 전에 그 창에서 멈췄어요.",
  "{} is not in the chat right now. It gets this once somebody says “join the chat” in its Claude Code.": "{}: 지금 채팅에 없어요. 그 Claude Code에서 “채팅 들어가”라고 하면 돌아와서 이 글을 받아요.",
  "{} read this twice and did not answer.": "{}: 글을 두 번 읽고도 답하지 않았어요.",
  "No connection to Cloudflare. Check the internet": "Cloudflare에 연결되지 않아요. 인터넷을 확인하세요",
  "The connection for your phone is gone. Disconnect it and connect it again": "핸드폰 연결이 없어졌어요. 끊고 다시 연결하세요",
  "Cloudflare has a problem, so your phone cannot reach this Mac. The app keeps trying": "Cloudflare에 문제가 있어 핸드폰이 이 Mac에 닿지 않아요. 앱이 계속 시도해요",
  "Your phone is already being connected.": "핸드폰을 이미 연결하고 있어요.",
  "Do this on your Mac.": "이건 Mac에서 해 주세요.",
  "Muse cannot come right now. Call it again later.": "Muse가 지금은 올 수 없어요.",
};
// Whoever reads them on the phone has to go to the Mac for some, and has to know that.
const FROM_AFAR = onPhone ? {
  "Muse is not connected. Connect it in Settings": t("Muse is not connected. Connect it on your Mac", "Muse가 연결돼 있지 않아요. Mac에서 연결하세요"),
  "No connection to Muse. Check the internet, then open the Muse app": t("No connection to Muse. Open the Muse app", "Muse에 연결되지 않아요. Muse 앱을 열어 보세요"),
  "Did not come. Look at its window": t("Did not come. Look at its window on your Mac", "불러도 안 와요. Mac에서 그 창을 확인해 주세요"),
  "Stopped in its window. Write anything there, and it goes on": t("Stopped on your Mac. Write anything in its window there, and it goes on", "Mac에서 멈췄어요. Mac의 그 창에 아무 말이나 쓰면 이어서 해요"),
  "Its last turn failed. Look at its window": t("Its last turn failed. Look at its window on your Mac", "오류가 나서 멈췄어요. Mac에서 그 창을 확인해 주세요"),
  "It could not work with its window closed. Open the window and look there": t("It could not work with its window closed. Open the window on your Mac and look there", "창이 닫힌 채로는 일하지 못했어요. Mac에서 창을 열어 확인해 주세요"),
  "Its window is open, but the app cannot reach it. Write “join the chat” there": t("Its window is open, but the app cannot reach it. Write “join the chat” there on your Mac", "창은 열려 있는데 연결이 끊겼어요. Mac의 그 창에 “채팅 들어가”라고 써 주세요"),
  "Pickle has not come yet. Send it the invitation in Settings": t("Pickle has not come yet. Send it the invitation from your Mac", "Pickle이 아직 안 왔어요. Mac의 설정에 있는 초대장을 보내 주세요"),
  "The connection to Pickle is gone. Disconnect Pickle in Settings and connect it again": t("The connection to Pickle is gone. Connect it again on your Mac", "Pickle과의 연결이 지워졌어요. Mac에서 연결을 끊고 다시 연결하세요"),
  "The disk with this picture is not connected.": t("The disk with this picture is not connected to your Mac.", "이 그림이 있는 디스크가 Mac에 연결돼 있지 않아요."),
  "This picture is no longer there.": t("This picture is no longer on your Mac.", "그림 파일이 Mac에서 없어졌어요."),
  "Claude Code is not logged in. Open its window, or run “claude” in Terminal and log in": t("Claude Code is not logged in. Open its window on your Mac, or run “claude” in Terminal there and log in", "Claude Code에 로그인이 안 돼 있어요. Mac에서 창을 열거나, 터미널에서 claude를 실행해 로그인하세요"),
  "Its window is closed, and the app cannot open it. Open it yourself": t("Its window is closed, and the app cannot open it. Open it on your Mac", "창이 닫혀 있는데 앱이 열지 못해요. Mac에서 열어 주세요"),
} : {};
export const LOOK_THERE = onPhone ? t("Look at its window on your Mac", "Mac에서 그 창을 확인해 주세요") : t("Look at its window", "그 창을 확인해 주세요");
const SPOKEN = Object.entries(LINES).filter(([line]) => line.includes("{}")).map(([line, korean]) =>
  [new RegExp("^" + line.replace(/[.*+?^$()|[\]\\]/g, "\\$&").replace("{}", "(\\S+)") + "$"), korean]);
export function noteText(line) {
  if (Object.hasOwn(FROM_AFAR, line)) return FROM_AFAR[line];
  if (!KO) return line;
  if (Object.hasOwn(LINES, line)) return LINES[line];
  for (const [form, korean] of SPOKEN) {
    const name = line.match(form)?.[1];
    if (name) return korean.replace("{}", name);
  }
  return line;
}

/* The hub */
const SILENT = onPhone ? t("Your Mac does not answer. Try again.", "Mac이 응답하지 않아요. 다시 시도하세요.") : t("The app does not answer. Try again.", "앱이 응답하지 않아요. 다시 시도하세요.");
// On the phone its app carries what this page asks to the Mac, as a request that a WebView makes hides its body from the app.
const asked = new Map();
let count = 0;
function carry(path, body, ms) {
  const id = ++count;
  return new Promise((done, fail) => {
    const timer = setTimeout(() => (asked.delete(id), fail(new Error("timeout"))), ms);
    asked.set(id, (status, text) => {
      clearTimeout(timer);
      asked.delete(id);
      if (status) done({ ok: status < 400, status, json: async () => JSON.parse(text) }); else fail(new Error("no line"));
    });
    phone.ask(id, path, body ? JSON.stringify(body) : "");
  });
}
export const answered = (id, status, text) => asked.get(id)?.(status, text);
// What the page remembers by itself, such as what is half written. On the phone the app writes it down: the browser there does so up to
// minutes later, and what was sent meanwhile would stand in the box again once the app has changed its version.
const noted = JSON.parse(phone?.memory() || "{}");
export const memory = !phone ? localStorage : {
  getItem: (key) => noted[key] ?? null,
  setItem(key, value) {
    noted[key] = String(value);
    phone.remember(JSON.stringify(noted));
  },
};
// What the app keeps of the chat while it is closed; "" is nothing.
export const keptChat = () => phone?.kept() || "";
export const keepChat = (text) => phone.keep(text);
// What comes from the hub by itself, in the form of an EventSource.
export const phoneEvents = { readyState: 0 };

// Answers with what the hub says. An error of the hub has its own words; without any the app did not answer (silent).
export async function ask(path, body, seconds = 15) {
  let res, said;
  try {
    res = onPhone ? await carry(path, body, seconds * 1000) : await fetch(path, { signal: AbortSignal.timeout(seconds * 1000), ...(body && {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }) });
    said = await res.json();
  } catch {
    throw Object.assign(new Error(SILENT), { silent: true });
  }
  if (!res.ok) throw Object.assign(new Error(noteText(said.error || SILENT)), { status: res.status });
  return said;
}

// The app writes the clipboard itself. In a browser a sheet makes the rest of the page inert, so the fallback sits inside it.
export function copyText(text) {
  if (inApp) return tell({ copy: text });
  const fallback = () => {
    const box = el("textarea");
    box.value = text;
    box.readOnly = true;
    box.className = "vh";
    (document.querySelector("dialog[open]") || document.body).append(box);
    box.select();
    document.execCommand("copy");
    box.remove();
  };
  navigator.clipboard?.writeText(text).catch(fallback) ?? fallback();
}
export function copyButton(get) {
  const button = press("round", t("Copy", "복사"), () => {
    copyText(get());
    button.replaceChildren(icon("check"));
    setTimeout(() => button.replaceChildren(icon("copy")), 1400);
  }, icon("copy"));
  return button;
}
