"""The owner's phone. It cannot reach this Mac, so both meet at the relay (relay.py). The phone shows the same page as the Mac:
what its page asks comes through here, and the hub answers.

The two encrypt all that they say with a key that only the QR code holds (Sealed), so the relay passes on what it cannot read.
What a phone may ask is listed (ALLOWED): the chat, but none of the connections and nothing that cannot be undone."""
import asyncio
import json
import logging
import os
import re
import secrets
import struct
import zlib
from importlib.metadata import version
from pathlib import Path

from .relay import Link, save

log = logging.getLogger("agent_chat")

# Shown in the app, which has them in Korean.
NO_LINE = "No connection to Cloudflare. Check the internet"
NO_RELAY = "The connection for your phone is gone. Disconnect it and connect it again"
BAD_RELAY = "Cloudflare has a problem, so your phone cannot reach this Mac. The app keeps trying"
# Where the phone gets its app at first. New versions of it come from this Mac: build.sh puts the one of this version here.
APP = "https://github.com/phykn/agent-chat/releases/latest/download/Agent-Chat.apk"
APK = Path(__file__).with_name("phone.apk")
NOT_HERE = "Do this on your Mac."
ALLOWED = re.compile(r"GET (/page\.zip|/app\.apk|/picture/[\w.-]+|/api/(chat|events|news|search|agents|pictures))"
                     r"|POST /api/(chat|seen|question/drop|picture|settings|agents/stop)")
# Of these, which has parts that are for the Mac alone, such as opening a file there: what may be in a question.
PARTS = {"/api/picture": lambda asked: asked.get("do") == "copy", "/api/settings": lambda asked: asked.keys() <= {"site"}}
# The first byte of what goes over the line: who begins, who answers that, and what is sealed.
HELLO, READY, DATA = 1, 2, 3
# How many bytes of an answer go into one message, and how many one question may have: the longest message, escaped as JSON.
PIECE, LONGEST = 64_000, 250_000
# Text of more bytes than this goes packed: the owner may pay for what comes over a mobile network.
WORTH = 400


class Sealed:
    """One conversation over the line. Each side brings 16 random bytes, so its keys are new each time and nothing of an earlier
    one can be sent again. Every message counts on, so none can be left out, doubled or put elsewhere."""

    def __init__(self, secret, phone_salt, mac_salt, is_mac=True):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.hashes import SHA256
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF

        def cipher(side):
            return AESGCM(HKDF(SHA256(), 32, phone_salt + mac_salt, b"agent-chat " + side).derive(secret))
        mine, theirs = (b"mac", b"phone") if is_mac else (b"phone", b"mac")
        self.out, self.into, self.sent, self.got = cipher(mine), cipher(theirs), 0, 0

    def seal(self, head, body=b""):
        plain = json.dumps(head).encode()
        self.sent += 1
        return bytes([DATA]) + self.out.encrypt(self.sent.to_bytes(12), struct.pack(">I", len(plain)) + plain + body, None)

    def open(self, message):
        """The head and the body; an error if anybody has touched it."""
        plain = self.into.decrypt((self.got + 1).to_bytes(12), message[1:], None)
        self.got += 1
        [size] = struct.unpack(">I", plain[:4])
        return json.loads(plain[4:4 + size]), plain[4 + size:]


class PhoneLink(Link):
    """path is a JSON file with the phone's key for the relay and the secret. Without that file no phone gets in."""

    name = "phone"
    who = "your phone"
    problems = NO_LINE, NO_RELAY, BAD_RELAY

    def __init__(self, path, tell=lambda: None):
        super().__init__(path, None)
        # What answers the page: set once the hub serves it, with the headers that make it the app's own. And who hears that a
        # phone came or went.
        self.app, self.headers, self.tell = None, [], tell
        self.phone, self.asked = None, {}
        # Which version of its app this Mac has for the phone, as Android counts: 0.3.1 is 301 (android/app/build.gradle.kts).
        major, minor, patch = map(int, version("agent-chat").split("."))
        self.brings = {"app": major * 10_000 + minor * 100 + patch} if APK.exists() else {}

    def new_keys(self):
        return {"phone_key": secrets.token_urlsafe(32), "secret": secrets.token_urlsafe(32)}

    def code(self):
        """What the QR code says."""
        relay = self.relay()
        return "agentchat:1:" + ":".join([relay["url"].split("/")[2], relay["phone_key"], relay["secret"]])

    async def renew(self):
        """Another code. A phone that has the old one, as a lost one, is cut off and does not get in any more."""
        save(self.path, self.new_keys())
        await self.give_key()
        self.hang_up()
        await self.connect_anew()

    def came(self):
        """Whether a phone is connected with this code, now or whenever it is on."""
        return "came" in self.kept()

    def let_go(self):
        """The owner has disconnected it there, and it has thrown the code away. It has the app, so to come back it needs only that."""
        save(self.path, {key: value for key, value in self.kept().items() if key != "came"} | {"left": True})
        self.hang_up()

    def hang_up(self):
        for task in self.asked.values():
            task.cancel()
        self.asked = {}
        if self.phone:
            self.phone = None
            self.tell()

    async def serve(self, line):
        import base64

        from cryptography.exceptions import InvalidTag
        text = self.relay()["secret"]
        secret = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
        talk = writer = None
        # What goes out, in order and by one hand: a message that is sealed and then not sent would end the conversation.
        out = asyncio.Queue(32)

        async def write(talk):
            while True:
                await line.send(talk.seal(*await out.get()))
        try:
            async for message in line:
                if message == "pong":
                    continue
                if isinstance(message, str):
                    # The relay says that the phone has gone.
                    self.hang_up()
                    talk = None
                elif message[0] == HELLO and len(message) == 17:
                    self.hang_up()
                    if writer:
                        writer.cancel()
                    salt, out = os.urandom(16), asyncio.Queue(32)
                    talk = Sealed(secret, message[1:], salt)
                    # With the phone's own, so that it knows which of its greetings this answers.
                    await line.send(bytes([READY]) + salt + message[1:])
                    writer = asyncio.create_task(write(talk))
                elif message[0] == DATA and talk:
                    try:
                        head, body = talk.open(message)
                    except (InvalidTag, ValueError, struct.error):
                        # Another secret, or somebody on the way: nothing more is heard of this one.
                        talk = None
                        continue
                    if not self.phone:
                        self.phone = talk
                        if not self.came():
                            save(self.path, self.kept() | {"came": True})
                        self.tell()
                    self.take(out, head, body)
        finally:
            self.hang_up()
            if writer:
                writer.cancel()

    def take(self, out, head, body):
        id = head["id"]
        if head.get("cancel"):
            if task := self.asked.pop(id, None):
                task.cancel()
            return
        if head.get("bye"):
            return self.let_go()
        if head.get("ping"):
            # The phone wants to know whether this Mac is awake: first of all on every new line.
            head = {"method": "PING"}
        task = self.asked[id] = asyncio.create_task(self.answer_page(out, id, head, body), name=str(head.get("path")))
        task.add_done_callback(lambda _: self.asked.pop(id, None) if self.asked.get(id) is task else None)

    @staticmethod
    def is_allowed(method, path, body):
        if not ALLOWED.fullmatch(f"{method} {path}") or len(body) > LONGEST:
            return False
        try:
            return path not in PARTS or PARTS[path](json.loads(body))
        except (ValueError, AttributeError):
            return False

    async def answer_page(self, out, id, head, body):
        """Hands one request of the phone's page to the hub, and the answer back piece by piece."""
        async def say(more, piece=b""):
            await out.put(({"id": id} | more, piece))

        method, (path, _, query) = str(head.get("method")), str(head.get("path")).partition("?")
        if method == "PING":
            return await say(self.brings | {"end": True})
        if not self.is_allowed(method, path, body):
            return await say({"status": 403, "type": "application/json", "end": True}, json.dumps({"error": NOT_HERE}).encode())
        given, kind = [{"type": "http.request", "body": body, "more_body": False}], {}

        async def receive():
            if given:
                return given.pop()
            # Cancelled when the phone does not want it any more.
            await asyncio.Event().wait()

        async def send(event):
            if event["type"] == "http.response.start":
                headers = {name.decode().lower(): value.decode() for name, value in event["headers"]}
                kind["is"] = headers.get("content-type", "")
                await say({"status": event["status"], "type": kind["is"]})
            else:
                piece = event.get("body", b"")
                if piece.startswith(b":"):
                    # Only keeps a browser's stream alive. It would wake the phone four times a minute.
                    return
                for at in range(0, len(piece), PIECE):
                    part = piece[at:at + PIECE]
                    is_packed = len(part) > WORTH and kind["is"].startswith(("text/", "application/json"))
                    await say({"packed": True} if is_packed else {}, zlib.compress(part) if is_packed else part)
                if not event.get("more_body"):
                    await say({"end": True})
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http", "path": path,
                 "raw_path": path.encode(), "query_string": query.encode(), "root_path": "", "client": None, "server": ("127.0.0.1", 0),
                 "headers": [*self.headers, (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]}
        try:
            await self.app(scope, receive, send)
        except Exception:
            log.exception("A question of the phone failed")
            await say({"status": 500, "type": "application/json", "end": True}, b"{}")

    def state(self):
        """How far the connection is, for the app; and whether the owner reads there: only an open one follows all that happens."""
        return {"ready": self.is_ready(), "set_up": self.is_set_up(), "connected": self.line is not None, "here": self.phone is not None,
                "reads": any(task.get_name() == "/api/events" for task in self.asked.values()),
                "owed": self.is_owed(), "came": self.came(), "left": "left" in self.kept(), "problem": self.problem()}


def squares(text):
    """A QR code as rows of 0 and 1, with its margin."""
    import segno
    return ["".join("1" if cell else "0" for cell in row) for row in segno.make(text, error="m", micro=False).matrix_iter(border=3)]
