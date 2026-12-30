// The one place on the internet where the chat on the owner's Mac meets those who cannot reach the Mac: Pickle, which runs on
// its maker's computers, and the owner's phone. It runs in the owner's own Cloudflare account. The Mac holds a line open to it
// for each of the two. What is said there is passed on, neither stored nor logged. All that stays is a hash of the key that the
// Mac gave to each, so that the owner can take it back at any time.
import { DurableObject } from "cloudflare:workers";

// What Pickle may ask of the Mac.
const ROUTES = new Set(["GET waiting", "GET read", "POST post"]);
// 20,000 characters, the longest message, with each one escaped as JSON.
const LONGEST_BODY = 250_000;
// Longer than the Mac lets Pickle wait for a message.
const PATIENCE = 60_000;
// The Mac says "ping" every 20 seconds. After this long without one it sleeps, though its line still stands.
const SILENCE = 50_000;
// The Mac's line breaks now and then and is back within seconds. So long a question of Pickle's waits for that, and how often it looks.
const COMES_BACK = 8_000, PAUSE = 2_000;
const NO_MAC = "The owner's Mac is not connected. Stop here and tell the owner to open Agent Chat.";

const failed = (status, error) => Response.json({ error }, { status });
async function hash(text) {
  const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(bytes)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}
const keyOf = (request) => hash(request.headers.get("authorization")?.match(/^Bearer (\S+)$/i)?.[1] ?? "");

export default {
  async fetch(request, env) {
    const { pathname, searchParams } = new URL(request.url), [, who, what] = pathname.split("/");
    const line = { pickle: env.PICKLE, phone: env.PHONE }[who]?.getByName("line"), isMac = what === "mac";
    if (who === "pickle" && ROUTES.has(`${request.method} ${what}`)) return askMac(line, request, { command: what, wait: searchParams.get("wait") });
    if (!line || !isMac && pathname !== "/phone") return failed(404, "There is nothing here.");
    if (isMac && await keyOf(request) !== await hash(env.MAC_KEY)) return failed(401, "Wrong or missing key.");
    if (request.headers.get("upgrade") !== "websocket") return failed(426, "This takes a WebSocket.");
    return line.fetch(request);
  },
};

// Asks once more if the line broke. That is safe: the Mac hands out again what did not arrive, and posts the same text only once.
async function askMac(line, request, question) {
  const body = await request.text(), began = Date.now();
  if (body.length > LONGEST_BODY) return failed(413, "Too long.");
  let broke;
  while (!request.signal.aborted) {
    // Pickle does not wait longer because of it.
    const wait = question.wait && `${Math.max(question.wait - Math.ceil((Date.now() - began) / 1000), 0)}`;
    const answer = await askOnce(line, request, { ...question, wait, body });
    if (answer.status !== 503 || Date.now() - (broke ??= Date.now()) >= COMES_BACK) return Response.json(answer.body, { status: answer.status });
    await new Promise((done) => setTimeout(done, PAUSE));
  }
  return failed(499, "You hung up.");
}

// Pickle waits here most of the time. It is this Worker that waits with it, over a socket, while the object sleeps: only the time
// that an object is awake counts, and a free account has some hours of that a day.
async function askOnce(line, request, question) {
  const opened = await line.fetch(request.url, { headers: { upgrade: "websocket", authorization: request.headers.get("authorization") ?? "" } });
  const ws = opened.webSocket;
  if (!ws) return { status: opened.status, body: await opened.json() };
  const answer = await new Promise((resolve) => {
    const fail = (status, error) => resolve({ status, body: { error } });
    ws.addEventListener("message", ({ data }) => resolve(JSON.parse(data)));
    ws.addEventListener("close", () => fail(503, "The connection to the owner's Mac broke. Try again."));
    // Who has hung up must not be handed anything any more; the Mac hears of it.
    request.signal.addEventListener("abort", () => {
      shut(ws);
      fail(499, "You hung up.");
    });
    // What was to be posted may have arrived all the same.
    setTimeout(fail, PATIENCE, 504, "The owner's Mac did not answer." + (request.method === "GET" ? " Try again." : ""));
    ws.accept();
    ws.send(JSON.stringify(question));
  });
  shut(ws);
  return answer;
}

function shut(ws, code = 1000, why = "") {
  try { ws.close(code, why); } catch {} // closed already
}

// One line: the Mac at the one end, and at the other whoever has the key that the Mac gave out.
class Line extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    // Answered without waking the object.
    ctx.setWebSocketAutoResponse(new WebSocketRequestResponsePair("ping", "pong"));
  }

  open(tag) {
    return this.ctx.getWebSockets(tag).filter((ws) => ws.readyState === WebSocket.OPEN);
  }

  // The Mac, if it is awake.
  mac() {
    return this.open("mac").find((ws) => Date.now() - (this.ctx.getWebSocketAutoResponseTimestamp(ws)?.getTime() ?? ws.deserializeAttachment()) < SILENCE);
  }

  async fetch(request) {
    const isMac = new URL(request.url).pathname.endsWith("/mac");
    if (!isMac) {
      const key = await this.ctx.storage.get("key");
      // The Mac has not been here yet, so nobody can say whether this one is right.
      if (key === undefined) return failed(503, "The Mac is not here yet.");
      if (await keyOf(request) !== key) return failed(401, "Wrong or missing key.");
    }
    const { 0: theirs, 1: ours } = new WebSocketPair();
    if (isMac) {
      // One that died without a word gives no sign of closing.
      for (const old of this.open("mac")) shut(old, 4000, "Another one is here.");
      this.ctx.acceptWebSocket(ours, ["mac"]);
      ours.serializeAttachment(Date.now());
      this.macCame();
    } else {
      this.guestCame();
      this.ctx.acceptWebSocket(ours, ["guest", crypto.randomUUID()]);
    }
    return new Response(null, { status: 101, webSocket: theirs });
  }

  async webSocketMessage(ws, said) {
    const [side, id] = this.ctx.getTags(ws);
    if (side === "guest") return this.guestSays(ws, said, id);
    const text = typeof said === "string" ? JSON.parse(said) : {};
    if (!("key" in text)) return this.macSays(said, text.id);
    if (text.key === await this.ctx.storage.get("key")) return;
    await this.ctx.storage.put("key", text.key);
    // Who came with the old key has no business here any more.
    for (const guest of this.open("guest")) shut(guest, 4001, "This key is no longer valid.");
  }

  webSocketClose(ws) {
    const [side, id] = this.ctx.getTags(ws);
    shut(ws);
    if (side === "guest") this.guestLeft(id);
    // Unless another line of the Mac has taken its place.
    else if (!this.open("mac").length) this.macLeft();
  }

  webSocketError(ws) {
    this.webSocketClose(ws);
  }
}

// Each question of Pickle's comes on a socket of its own, from the Worker, and ends with the answer.
export class Pickle extends Line {
  guestCame() {}

  guestSays(ws, said, id) {
    const mac = this.mac();
    if (mac) mac.send(JSON.stringify({ id, ...JSON.parse(said) }));
    else ws.send(JSON.stringify({ status: 503, body: { error: NO_MAC } }));
  }

  guestLeft(id) {
    this.mac()?.send(JSON.stringify({ id, gone: true }));
  }

  macSays(said, id) {
    for (const guest of this.open(id)) guest.send(said);
  }

  macCame() {
    this.macLeft();
  }

  macLeft() {
    for (const guest of this.open("guest")) shut(guest);
  }
}

// The phone stays and hears when the Mac comes and goes: asking again and again would cost its battery. The two encrypt what they
// say with a key that is only in the QR code, so nothing can be read here: bytes are theirs, text is this Worker's own.
export class Phone extends Line {
  // One phone at a time.
  guestCame() {
    for (const old of this.open("guest")) shut(old, 4000, "Another one is here.");
  }

  guestSays(ws, said) {
    if (typeof said === "string") return;
    const mac = this.mac();
    if (mac) mac.send(said);
    else ws.send("no mac");
  }

  guestLeft() {
    if (!this.open("guest").length) this.mac()?.send("gone");
  }

  macSays(said) {
    if (typeof said !== "string") for (const phone of this.open("guest")) phone.send(said);
  }

  // What a phone had agreed on with the Mac before is over: it begins anew.
  macCame() {
    for (const phone of this.open("guest")) phone.send("mac");
  }

  macLeft() {
    for (const phone of this.open("guest")) phone.send("no mac");
  }
}
