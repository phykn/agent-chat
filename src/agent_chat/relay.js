// The way between Pickle, which runs on its maker's computers, and the chat on the owner's Mac. The Mac holds a WebSocket
// open to this Worker; what Pickle asks goes through it to the Mac, and the Mac's answer back. Nothing is stored or logged.
import { DurableObject } from "cloudflare:workers";

const ROUTES = new Set(["GET /waiting", "GET /read", "POST /post"]);
// 20,000 characters, the longest message, with each one escaped as JSON.
const LONGEST_BODY = 250_000;
// Longer than the Mac lets Pickle wait for a message.
const PATIENCE = 55_000;

const failed = (status, error) => Response.json({ error }, { status });
const hash = (text) => crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));

async function holds(request, key) {
  const given = request.headers.get("authorization")?.match(/^Bearer (\S+)$/i)?.[1];
  return !!key && !!given && crypto.subtle.timingSafeEqual(await hash(given), await hash(key));
}

export default {
  async fetch(request, env) {
    const { pathname } = new URL(request.url);
    const isMac = pathname === "/mac";
    if (!await holds(request, isMac ? env.MAC_KEY : env.PICKLE_KEY)) return failed(401, "Wrong or missing key.");
    if (isMac ? request.headers.get("upgrade") !== "websocket" : !ROUTES.has(`${request.method} ${pathname}`)) {
      return failed(404, "There is only GET /waiting, GET /read and POST /post.");
    }
    return env.LINE.getByName("line").fetch(request);
  },
};

export class Line extends DurableObject {
  asked = new Map();

  async fetch(request) {
    const { pathname, searchParams } = new URL(request.url);
    if (pathname === "/mac") {
      // A line that died without a word gives no sign of closing, so whoever waits on it is told here.
      for (const old of this.ctx.getWebSockets()) this.webSocketClose(old);
      const { 0: theirs, 1: ours } = new WebSocketPair();
      this.ctx.acceptWebSocket(ours);
      return new Response(null, { status: 101, webSocket: theirs });
    }
    const body = await request.text();
    if (body.length > LONGEST_BODY) return failed(413, "Too long.");
    const mac = this.ctx.getWebSockets().find((ws) => ws.readyState === WebSocket.OPEN);
    if (!mac) return failed(503, "The owner's Mac is not connected. Stop here and tell the owner to open Agent Chat.");
    const id = crypto.randomUUID();
    const { promise, resolve } = Promise.withResolvers();
    // What was to be posted may have arrived all the same.
    const late = "The owner's Mac did not answer." + (request.method === "GET" ? " Try again." : "");
    const timer = setTimeout(() => resolve({ status: 504, body: { error: late } }), PATIENCE);
    this.asked.set(id, { mac, resolve });
    try {
      mac.send(JSON.stringify({ id, command: pathname.slice(1), wait: searchParams.get("wait"), body }));
      const answer = await promise;
      return Response.json(answer.body, { status: answer.status });
    } finally {
      clearTimeout(timer);
      this.asked.delete(id);
    }
  }

  webSocketMessage(ws, text) {
    const answer = JSON.parse(text);
    this.asked.get(answer.id)?.resolve(answer);
  }

  webSocketClose(ws) {
    try { ws.close(); } catch {} // closed already
    for (const { mac, resolve } of this.asked.values()) {
      if (mac === ws) resolve({ status: 503, body: { error: "The connection to the owner's Mac broke. Try again." } });
    }
  }

  webSocketError(ws) {
    this.webSocketClose(ws);
  }
}
