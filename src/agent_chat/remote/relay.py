"""The way from this Mac to those who cannot reach it: Pickle and the owner's phone. Both meet the Mac at a relay, a Cloudflare
Worker (relay.js) that passes on what they say and keeps nothing. The Mac connects outward and is not reachable from outside.

The app makes one relay for both in the owner's own Cloudflare account, with a token that it uses once and does not keep. Its
address and the Mac's key for it stand in relay.json; pickle.json and phone.json hold the key that the app gave to each."""
import asyncio
import contextlib
import hashlib
import json
import logging
import os
import re
import secrets
import ssl
import time
from pathlib import Path
from urllib.parse import urlsplit

from ..core.store import Refused

log = logging.getLogger("agent_chat")

CLOUDFLARE = "https://api.cloudflare.com/client/v4"
WORKER = Path(__file__).parent / "relay.js"
# What the owner sees in Cloudflare, among their other projects. By its tag the app knows a Worker of its own.
NAME, TAG = "agent-chat", "agent-chat-1"
# As in relay/wrangler.jsonc.
UPLOAD = {"main_module": "relay.js", "compatibility_date": "2026-12-01", "observability": {"enabled": False},
          "migrations": {"new_tag": TAG, "new_sqlite_classes": ["Pickle", "Phone"]}}
LINES = [{"type": "durable_object_namespace", "name": name.upper(), "class_name": name} for name in ("Pickle", "Phone")]
# What Cloudflare answers when an account has no address for its Workers yet.
NO_SUBDOMAIN = 10007
# How often the relay hears that this Mac is awake, in seconds.
BEAT = 20
# Shown in the app, which has them in Korean.
BAD_TOKEN = "Cloudflare did not accept this token. Make a new one with the link below and copy all of it."
ONE_ACCOUNT = "This token is for several Cloudflare accounts. Make a new one and choose a single account under Account Resources."
NO_CLOUDFLARE = "Cloudflare cannot be reached. Check the internet and try again."
NO_EMAIL = "Cloudflare first wants your email address confirmed. Open the link it mailed you, then try again."
NOT_MADE = "Cloudflare could not make the connection. Try again later."
RELAY_GONE = "The connection in Cloudflare is gone. Make a new token to connect again."


class CloudflareError(Exception):
    def __init__(self, status, errors):
        self.status, self.codes = status, [e.get("code") for e in errors]
        super().__init__(f"HTTP {status}, {self.codes}")
        self.wants_email = any("email_verification" in str(e.get("message")) for e in errors)


class Taken(ValueError):
    """The account has a relay already, maybe that of another Mac."""


async def make_relay(token, replace=False, old="", transport=None):
    """Makes the relay in the Cloudflare account of this token; returns what relay.json holds. replace: also if there is one
    already, whose Mac is then cut off. old: a Worker of version 0.2, which goes once the new one is there."""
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

        async def tag_of(name):
            """The tag of a Worker, None if there is none of this name."""
            try:
                return (await call("GET", f"{workers}/services/{name}"))["default_environment"]["script"].get("migration_tag", "")
            except CloudflareError as e:
                if e.status != 404:
                    raise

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
            name, tag = NAME, await tag_of(NAME)
            if tag not in (None, TAG):
                # Another project of the owner's has this name. It stays as it is.
                name, tag = f"{NAME}-{secrets.token_hex(3)}", None
            if tag and not replace:
                raise Taken
            made = {"url": f"https://{name}.{subdomain}.workers.dev", "key": secrets.token_urlsafe(32)}
            metadata = UPLOAD | {"bindings": [*LINES, {"type": "secret_text", "name": "MAC_KEY", "text": made["key"]}]}
            if tag:
                del metadata["migrations"]
            await call("PUT", f"{workers}/scripts/{name}", files={
                "metadata": (None, json.dumps(metadata), "application/json"),
                "relay.js": ("relay.js", WORKER.read_bytes(), "application/javascript+module")})
            try:
                await call("POST", f"{workers}/scripts/{name}/subdomain", json={"enabled": True, "previews_enabled": False})
            except (CloudflareError, httpx2.TransportError):
                # Without an address it is of no use.
                if not tag:
                    with contextlib.suppress(CloudflareError, httpx2.TransportError):
                        await call("DELETE", f"{workers}/scripts/{name}")
                raise
            if old:
                with contextlib.suppress(CloudflareError, httpx2.TransportError):
                    await call("DELETE", f"{workers}/scripts/{old}")
        except httpx2.TransportError:
            raise ValueError(NO_CLOUDFLARE) from None
        except CloudflareError as e:
            log.warning("Cloudflare refused: %s", e)
            raise ValueError(NO_EMAIL if e.wants_email else BAD_TOKEN if e.status in (401, 403) or e.status == 400 and not accounts else NOT_MADE) from None
    return made


def save(path, what):
    """Writes a file that only the owner can read."""
    fresh = path.with_suffix(".tmp")
    with os.fdopen(os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(what, f)
    os.replace(fresh, path)


class Link:
    """The line to the relay for one of the two. path is a JSON file with the key that the app gave out for it; without that
    file nobody is let in there."""

    # What the relay calls it; whom it leads to, for the log; and why there is no connection: no internet, no relay, or trouble
    # there.
    name = who = ""
    problems = ()
    # How many seconds pass before it connects again, at first.
    pause = 2

    def __init__(self, path, command, lost=lambda body: None):
        self.path, self.relay_path = path, path.with_name("relay.json")
        # The link of the other one, on the same relay.
        self.other = None
        # Runs what the other end asks; and what to do when the answer did not reach the relay.
        self.command, self.lost = command, lost
        self.line = None
        self.making = False
        # Since when it tries in vain, whether it was ever connected, and what the relay answered instead (an HTTP status).
        self.lost_at, self.known, self.refused = None, False, None
        # Set when the owner adds or removes the relay, so that nothing waits for the next try.
        self.changed = asyncio.Event()
        # What the relay still waits for, by its number there.
        self.held = {}

    def start_over(self):
        self.lost_at, self.known, self.refused = None, False, None
        self.changed.set()

    def is_set_up(self):
        return self.path.exists()

    def is_owed(self):
        """Whether the relay still has to hear that nobody may come in there any more: the owner ended it while there was no
        connection."""
        return not self.is_set_up() and self.relay_path.exists() and self.name in json.loads(self.relay_path.read_text()).get("ended", [])

    def owe(self, is_owed):
        """Notes that down with the relay. A new relay has never heard of anybody."""
        if not self.relay_path.exists():
            return
        relay = json.loads(self.relay_path.read_text())
        ended = [name for name in relay.get("ended", []) if name != self.name] + [self.name] * is_owed
        if ended != relay.get("ended", []):
            save(self.relay_path, relay | {"ended": ended})

    def new_keys(self):
        """What its file holds at first."""
        raise NotImplementedError

    def kept(self):
        """What its file holds; nothing without one."""
        return json.loads(self.path.read_text()) if self.is_set_up() else {}

    def is_shared(self):
        """Whether it uses the relay of both. Up to version 0.2 Pickle had one of its own, with all about it in its file."""
        return self.is_set_up() and "url" not in self.kept()

    def old(self):
        """What Cloudflare calls the relay of version 0.2, if it still uses that."""
        return "" if self.is_shared() or not self.is_set_up() else urlsplit(self.kept()["url"]).hostname.partition(".")[0]

    def relay(self):
        """Where it leads, and all keys."""
        if self.is_set_up() and not self.is_shared():
            return self.kept()
        relay = json.loads(self.relay_path.read_text())
        return relay | {"url": f"{relay['url']}/{self.name}"} | self.kept()

    def is_ready(self):
        """Whether there is a relay already, so that no token is needed. The owner may have deleted it in Cloudflare."""
        is_gone = self.other and self.other.is_shared() and self.other.refused in (401, 403, 404) and self.other.problem()
        return self.relay_path.exists() and not is_gone

    async def is_known(self):
        """Whether the relay, which nobody uses right now, is still there and knows this Mac. Trouble in Cloudflare says neither."""
        import httpx2
        relay = json.loads(self.relay_path.read_text())
        try:
            async with httpx2.AsyncClient(timeout=15) as http:
                # It asks for a WebSocket only once the key is right.
                answer = await http.get(f"{relay['url']}/{self.name}/mac", headers={"Authorization": f"Bearer {relay['key']}"})
        except httpx2.TransportError:
            raise ValueError(NO_CLOUDFLARE) from None
        if answer.status_code not in (401, 403, 404, 426):
            raise ValueError(NOT_MADE)
        return answer.status_code == 426

    async def set_up(self, token="", replace=False):
        """Lets the other end in. The token is needed only the first time, for the relay itself. One of version 0.2 goes on until
        the new one is there."""
        if token and not re.fullmatch(r"[\w.-]{20,200}", token, re.ASCII):
            raise ValueError(BAD_TOKEN)
        if self.is_shared() or self.making:
            raise ValueError(f"{self.who.capitalize()} is already being connected.")
        self.making = True
        try:
            if token:
                # The same Worker, uploaded once more, still has the old keys.
                ended = json.loads(self.relay_path.read_text()).get("ended", []) if self.relay_path.exists() else []
                save(self.relay_path, await make_relay(token, replace, self.old()) | ({"ended": ended} if ended else {}))
                if self.other:
                    self.other.start_over()
            elif not self.is_ready():
                raise ValueError(RELAY_GONE)
            # One that was made just now takes some minutes until it answers, and the other one waits for that already.
            elif not (self.other and self.other.is_shared()) and not await self.is_known():
                self.relay_path.unlink()
                raise ValueError(RELAY_GONE)
            # Without a token the app cannot delete the one of version 0.2, so the owner is told its name.
            left = {"left_behind": self.old()} if self.old() and not token else {}
            save(self.path, self.new_keys() | left)
            self.start_over()
            if self.line:
                await self.line.close()
        finally:
            self.making = False

    def problem(self):
        """Why there is no connection. A dropped one comes back within seconds, and a new relay takes some minutes."""
        if self.lost_at is None or time.monotonic() - self.lost_at < (60 if self.known else 300):
            return None
        no_line, no_relay, bad_relay = self.problems
        return no_relay if self.refused in (401, 403, 404) else bad_relay if self.refused else no_line

    def is_reachable(self):
        return self.lost_at is None or time.monotonic() - self.lost_at < 60

    async def forget(self):
        self.owe(self.is_shared())
        self.path.unlink(missing_ok=True)
        await self.give_key()
        self.start_over()
        if self.line:
            await self.line.close()

    async def give_key(self):
        """Tells the relay which key lets the other end in: only a hash of it, or nothing once it is taken back. Whoever is in with
        another one is cut off."""
        key = self.kept().get(f"{self.name}_key", "")
        if self.line:
            import websockets
            with contextlib.suppress(websockets.ConnectionClosed, TimeoutError):
                await self.line.send(json.dumps({"key": key and hashlib.sha256(key.encode()).hexdigest()}))
                # On a line that is dead already it went nowhere, and only an answer tells.
                async with asyncio.timeout(5):
                    await (await self.line.ping())
                self.owe(False)

    async def connect_anew(self):
        """After a sleep of the Mac the line may be dead, and whoever waits at the other end has to hear that the Mac is back."""
        self.changed.set()
        if self.line:
            await self.line.close()

    async def keep_connected(self):
        """Connected while there is a relay; the owner may add or remove it meanwhile."""
        delay = self.pause
        while True:
            if not self.is_set_up() and not self.is_owed():
                delay, self.lost_at, self.known = self.pause, None, False
                await asyncio.sleep(1)
                continue
            # Loaded only for those who need it.
            import certifi
            import websockets
            self.lost_at = self.lost_at or time.monotonic()
            beating = None
            try:
                relay, is_shared = self.relay(), self.is_shared() or not self.is_set_up()
                url = relay["url"].rstrip("/").replace("http", "ws", 1) + "/mac"
                tls = ssl.create_default_context(cafile=certifi.where()) if url.startswith("wss:") else None
                async with websockets.connect(url, ssl=tls, close_timeout=2, additional_headers={"Authorization": f"Bearer {relay['key']}"}) as line:
                    log.info("Connected to the relay for %s", self.who)
                    delay, self.line, self.lost_at, self.known = self.pause, line, None, True
                    if is_shared:
                        await self.give_key()
                        beating = asyncio.create_task(self.beat(line))
                    # Removed while it was connecting.
                    if self.is_set_up():
                        await self.serve(line)
            except websockets.InvalidStatus as e:
                self.refused = e.response.status_code
                if self.refused in (401, 403, 404) and not self.is_set_up():
                    # It is gone, or another Mac's, so nobody comes in there.
                    self.owe(False)
                log.info("The relay for %s refused: HTTP %s", self.who, e.response.status_code)
            except (OSError, ValueError, KeyError, TimeoutError, websockets.WebSocketException) as e:
                self.refused = None
                log.info("No connection to the relay for %s: %s", self.who, type(e).__name__)
            except Exception:
                log.exception("The connection to the relay for %s failed", self.who)
            finally:
                self.line = None
                if beating:
                    beating.cancel()
            try:
                await asyncio.wait_for(self.changed.wait(), delay)
                self.changed.clear()
                delay = self.pause
                continue
            except TimeoutError:
                pass
            # A new relay takes some minutes until its address is known everywhere.
            delay = min(delay * 2, 60)

    async def beat(self, line):
        """Tells the relay that this Mac is awake: a Mac that sleeps does not hang up."""
        import websockets
        with contextlib.suppress(websockets.ConnectionClosed):
            while True:
                began = time.time()
                await asyncio.sleep(BEAT)
                # It stood still for so long that the other end was told this Mac is away. A new line tells it that the Mac is back.
                if time.time() - began > 2 * BEAT:
                    return await line.close()
                await line.send("ping")

    async def serve(self, line):
        # No TaskGroup: it would hide a broken connection in an ExceptionGroup.
        waits = set()
        try:
            async for raw in line:
                if raw == "pong":
                    continue
                asked = json.loads(raw)
                if asked.get("gone"):
                    # Whoever asked has hung up. A call or a message handed out now would be lost.
                    if task := self.held.pop(asked["id"], None):
                        task.cancel()
                    continue
                task = self.held[asked["id"]] = asyncio.create_task(self.answer(line, asked))
                waits.add(task)
                task.add_done_callback(waits.discard)
        finally:
            # Nobody is there any more to take what they would bring.
            self.held = {}
            for task in waits:
                task.cancel()

    async def answer(self, line, asked):
        import websockets
        try:
            status, body = 200, await self.command(asked["command"], asked)
        except Refused as e:
            status, body = 400, {"error": str(e)}
        except Exception:
            log.exception("A command from %s failed", self.who)
            status, body = 500, {"error": "Agent Chat failed at this. Tell the owner."}
        self.held.pop(asked["id"], None)
        # What must not get lost: messages, which count as read, and a call.
        matters = body.get("messages") or body.get("waiting")
        try:
            await line.send(json.dumps({"id": asked["id"], "status": status, "body": body}))
            if matters:
                # On a line that is dead already they go nowhere, and only an answer from the other end tells.
                await (await line.ping())
        except (websockets.ConnectionClosed, asyncio.CancelledError) as e:
            if matters:
                self.lost(body)
            if isinstance(e, asyncio.CancelledError):
                raise
