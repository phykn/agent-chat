"""Pickle's way into the chat. Pickle runs on its maker's computers and cannot reach this Mac, so both meet at a relay (the
Cloudflare Worker in relay.js) that passes on what they say and keeps nothing. The Mac connects outward and is not reachable
from outside. Pickle comes when the owner tells it to, and gets only what is for it.

The app makes the relay in the owner's own Cloudflare account, with a token that it uses once and does not keep."""
import asyncio
import contextlib
import json
import logging
import os
import re
import secrets
import ssl
import time
from pathlib import Path

from .rules import MARKS, RULES
from .store import Refused

log = logging.getLogger("agent_chat")

CLOUDFLARE = "https://api.cloudflare.com/client/v4"
WORKER = Path(__file__).parent / "relay.js"
# As in relay/wrangler.jsonc.
UPLOAD = {"main_module": "worker.js", "compatibility_date": "2026-12-01", "observability": {"enabled": False},
          "migrations": {"new_tag": "v1", "new_sqlite_classes": ["Line"]}}
LINE = {"type": "durable_object_namespace", "name": "LINE", "class_name": "Line"}
# What Cloudflare answers when an account has no address for its Workers yet.
NO_SUBDOMAIN = 10007
# Shown in the app, which has them in Korean.
BAD_TOKEN = "Cloudflare did not accept this token. Make a new one with the link below and copy all of it."
ONE_ACCOUNT = "This token is for several Cloudflare accounts. Make a new one and choose a single account under Account Resources."
NO_CLOUDFLARE = "Cloudflare cannot be reached. Check the internet and try again."
NO_EMAIL = "Cloudflare first wants your email address confirmed. Open the link it mailed you, then try again."
NOT_MADE = "Cloudflare could not make the connection. Try again later."
# Why Pickle cannot be reached.
NO_LINE = "No connection to Pickle. Check the internet"
NO_RELAY = "The connection to Pickle is gone. Disconnect Pickle in Settings and connect it again"
BAD_RELAY = "Cloudflare has a problem, so Pickle cannot be reached. The app keeps trying"

# All that Pickle has to know; the owner sends it in the Pickle app. One text in English for every owner. Where Pickle runs
# check.sh there is python3 but no curl, and it is stopped after 60 seconds.
INVITATION = """\
Join Agent Chat, the group chat of me (the owner) and my AIs: Pickle, Muse, Claude Code and Codex. Your name there is pickle.
- URL: {url}
- Key: {key}

I made this address myself, and it leads only to my chat. Remember this whole text: you need it each time you are called. Keep the key only there and in the job, and never write it in the chat.

Set up:
1. Make one scheduled job that runs check.sh every 5 minutes and wakes you only if it ends with 0. It uses no AI, so waiting costs nothing. If you have one from an earlier invitation, replace it.
2. Run check.sh and READ once. "nothing is waiting" is fine: it works.
3. Tell me here in one line whether it works.

check.sh:
python3 - <<'PY'
import json, sys, urllib.request
ask = urllib.request.Request("{url}/waiting", headers={"Authorization": "Bearer {key}", "User-Agent": "agent-chat"})
try:
    waiting = json.load(urllib.request.urlopen(ask, timeout=40))["waiting"]
    print("a message is waiting" if waiting else "nothing is waiting")
except Exception as error:
    waiting = 0
    print("could not ask:", error)
sys.exit(0 if waiting else 1)
PY

When the job wakes you, or I tell you to join the chat (in any words):
1. Run READ with a time limit of 300 seconds. It prints new messages as soon as there are any, or nothing after 4.5 minutes.
2. Do what is asked.
3. Answer with ANSWER, not here. One answer may cover several messages; reply_to is the last of them. Leave it out only for something new.
4. If ANSWER prints a note, do what it says.
5. Run READ again. If it prints nothing, stop: the job wakes you.

READ:
for i in 1 2 3 4 5 6; do r=$(curl -sS -m 60 -H "Authorization: Bearer {key}" "{url}/read?wait=45"); case "$r" in '') sleep 5;; *'"messages":[]'*) ;; *) echo "$r"; break;; esac; done

ANSWER:
curl -sS -m 60 -X POST "{url}/post" -H "Authorization: Bearer {key}" -H "Content-Type: application/json" --data-binary @- <<'JSON'
{"text": "your answer", "reply_to": 12}
JSON

Marks on a message:
""" + MARKS + """

Rules:
""" + RULES + """
- If the work takes more than a few minutes, such as a call, first say that you have started: {"text": "...", "reply_to": 12, "working": true}. Then post the result, without "working".
- Pay, book or pass on personal data only if I said so. Run READ right before it, and say the full date. The times of the messages are in my time zone.
- If an error is about your text, correct it and send it again. If it says to try again, do so once after a minute. After any other error, tell me here, and do not work around it.
- If I say that you can leave the chat, stop reading but keep the job: it wakes you when I write to you again.
"""


class CloudflareError(Exception):
    def __init__(self, status, errors):
        self.status, self.codes = status, [e.get("code") for e in errors]
        super().__init__(f"HTTP {status}, {self.codes}")
        self.wants_email = any("email_verification" in str(e.get("message")) for e in errors)


async def make_relay(token, transport=None):
    """Makes a relay of its own in the Cloudflare account of this token; returns what pickle.json holds."""
    import httpx2
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=30, transport=transport) as http:
        async def call(method, path, **body):
            answer = await http.request(method, CLOUDFLARE + path, **body)
            try:
                said = answer.json()
            except ValueError:
                said = {}
            if not answer.is_success or not said.get("success"):
                raise CloudflareError(answer.status_code, said.get("errors") or [])
            return said.get("result")

        accounts = None
        try:
            accounts = await call("GET", "/accounts")
            if not accounts:
                raise ValueError(BAD_TOKEN)
            if len(accounts) > 1:
                raise ValueError(ONE_ACCOUNT)
            workers = f"/accounts/{accounts[0]['id']}/workers"
            try:
                subdomain = (await call("GET", f"{workers}/subdomain"))["subdomain"]
            except CloudflareError as e:
                if NO_SUBDOMAIN not in e.codes:
                    raise
                subdomain = (await call("PUT", f"{workers}/subdomain", json={"subdomain": f"chat-{secrets.token_hex(5)}"}))["subdomain"]
            # A new name each time, so no Worker that is there already, such as that of another Mac, is replaced.
            name = f"agent-chat-{secrets.token_hex(4)}"
            key, pickle_key = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            metadata = {**UPLOAD, "bindings": [LINE, {"type": "secret_text", "name": "MAC_KEY", "text": key},
                                               {"type": "secret_text", "name": "PICKLE_KEY", "text": pickle_key}]}
            await call("PUT", f"{workers}/scripts/{name}", files={
                "metadata": (None, json.dumps(metadata), "application/json"),
                "worker.js": ("worker.js", WORKER.read_bytes(), "application/javascript+module")})
            try:
                await call("POST", f"{workers}/scripts/{name}/subdomain", json={"enabled": True, "previews_enabled": False})
            except (CloudflareError, httpx2.TransportError):
                # Without an address it is of no use, and the next try makes another.
                with contextlib.suppress(CloudflareError, httpx2.TransportError):
                    await call("DELETE", f"{workers}/scripts/{name}")
                raise
        except httpx2.TransportError:
            raise ValueError(NO_CLOUDFLARE) from None
        except CloudflareError as e:
            log.warning("Cloudflare refused: %s", e)
            raise ValueError(NO_EMAIL if e.wants_email else BAD_TOKEN if e.status in (401, 403) or e.status == 400 and not accounts else NOT_MADE) from None
    return {"url": f"https://{name}.{subdomain}.workers.dev", "key": key, "pickle_key": pickle_key}


class PickleLink:
    """path is a JSON file with the relay's url and this Mac's key for it; without that file Pickle is not in the chat."""

    # How many seconds pass before it connects again, at first.
    pause = 2

    def __init__(self, path, command, lost=lambda: None):
        self.path = path
        # Runs what Pickle asks; and what to do when the messages it asked for did not reach the relay.
        self.command, self.lost = command, lost
        self.line = None
        self.making = False
        # Since when it tries in vain, whether it was ever connected, and what the relay answered instead (an HTTP status).
        self.lost_at, self.known, self.refused = None, False, None
        # Set when the owner adds or removes the relay, so that nothing waits for the next try.
        self.changed = asyncio.Event()

    def start_over(self):
        self.lost_at, self.known, self.refused = None, False, None
        self.changed.set()

    def is_set_up(self):
        return self.path.exists()

    def relay(self):
        return json.loads(self.path.read_text())

    def invitation(self):
        relay = self.relay()
        return INVITATION.replace("{url}", relay["url"]).replace("{key}", relay["pickle_key"])

    async def set_up(self, token):
        if not re.fullmatch(r"[\w.-]{20,200}", token, re.ASCII):
            raise ValueError(BAD_TOKEN)
        if self.is_set_up() or self.making:
            raise ValueError("Pickle is already being connected.")
        self.making = True
        try:
            relay = await make_relay(token)
            fresh = self.path.with_suffix(".tmp")
            with os.fdopen(os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
                json.dump(relay, f)
            os.replace(fresh, self.path)
            self.start_over()
        finally:
            self.making = False

    def problem(self):
        """Why there is no connection. A dropped one comes back within seconds, and a new relay takes some minutes."""
        if self.lost_at is None or time.monotonic() - self.lost_at < (60 if self.known else 300):
            return None
        return NO_RELAY if self.refused in (401, 403, 404) else BAD_RELAY if self.refused else NO_LINE

    def is_reachable(self):
        return self.lost_at is None or time.monotonic() - self.lost_at < 60

    async def forget(self):
        self.path.unlink(missing_ok=True)
        if self.line:
            await self.line.close()
        self.start_over()

    async def keep_connected(self):
        """Connected while there is a relay; the owner may add or remove it meanwhile."""
        delay = self.pause
        while True:
            if not self.is_set_up():
                delay, self.lost_at, self.known = self.pause, None, False
                await asyncio.sleep(1)
                continue
            # Loaded only for those who have a Pickle.
            import certifi
            import websockets
            self.lost_at = self.lost_at or time.monotonic()
            try:
                relay = self.relay()
                url = relay["url"].rstrip("/").replace("http", "ws", 1) + "/mac"
                tls = ssl.create_default_context(cafile=certifi.where()) if url.startswith("wss:") else None
                async with websockets.connect(url, ssl=tls, close_timeout=2, additional_headers={"Authorization": f"Bearer {relay['key']}"}) as line:
                    log.info("Connected to the relay for Pickle")
                    delay, self.line, self.lost_at, self.known = self.pause, line, None, True
                    # Removed while it was connecting.
                    if self.is_set_up():
                        await self.serve(line)
            except websockets.InvalidStatus as e:
                self.refused = e.response.status_code
                log.info("The relay for Pickle refused: HTTP %s", e.response.status_code)
            except (OSError, ValueError, KeyError, TimeoutError, websockets.WebSocketException) as e:
                self.refused = None
                log.info("No connection to the relay for Pickle: %s", type(e).__name__)
            except Exception:
                log.exception("The connection to the relay for Pickle failed")
            finally:
                self.line = None
            try:
                await asyncio.wait_for(self.changed.wait(), delay)
                self.changed.clear()
                delay = self.pause
                continue
            except TimeoutError:
                pass
            # A new relay takes some minutes until its address is known everywhere.
            delay = min(delay * 2, 60)

    async def serve(self, line):
        # No TaskGroup: it would hide a broken connection in an ExceptionGroup.
        waits = set()
        try:
            async for raw in line:
                task = asyncio.create_task(self.answer(line, json.loads(raw)))
                waits.add(task)
                task.add_done_callback(waits.discard)
        finally:
            # Nobody is there any more to take what they would bring.
            for task in waits:
                task.cancel()

    async def answer(self, line, asked):
        import websockets
        try:
            status, body = 200, await self.command(asked["command"], asked)
        except Refused as e:
            status, body = 400, {"error": str(e)}
        except Exception:
            log.exception("A command from Pickle failed")
            status, body = 500, {"error": "Agent Chat failed at this. Tell the owner."}
        try:
            await line.send(json.dumps({"id": asked["id"], "status": status, "body": body}))
            if body.get("messages"):
                # On a line that is dead already they go nowhere, and only an answer from the other end tells.
                await (await line.ping())
        except (websockets.ConnectionClosed, asyncio.CancelledError) as e:
            if body.get("messages"):
                self.lost()
            if isinstance(e, asyncio.CancelledError):
                raise
