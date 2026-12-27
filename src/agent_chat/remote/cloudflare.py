"""Makes the relay in the owner's own Cloudflare account, with a token that is used once and not kept."""
import contextlib
import json
import logging
import secrets
from pathlib import Path

log = logging.getLogger("agent_chat")

CLOUDFLARE = "https://api.cloudflare.com/client/v4"
WORKER = Path(__file__).parent / "relay.js"
# What the owner sees in Cloudflare, among their other projects. By its tag the app knows a Worker of its own.
NAME, TAG = "agent-chat", "agent-chat-1"
# As in tests/support/wrangler.jsonc.
UPLOAD = {"main_module": "relay.js", "compatibility_date": "2026-12-01", "observability": {"enabled": False},
          "migrations": {"new_tag": TAG, "new_sqlite_classes": ["Pickle", "Phone"]}}
LINES = [{"type": "durable_object_namespace", "name": name.upper(), "class_name": name} for name in ("Pickle", "Phone")]
# What Cloudflare answers when an account has no address for its Workers yet.
NO_SUBDOMAIN = 10007
# Shown in the app, which has them in Korean.
BAD_TOKEN = "Cloudflare did not accept this token. Make a new one with the link below and copy all of it."
ONE_ACCOUNT = "This token is for several Cloudflare accounts. Make a new one and choose a single account under Account Resources."
NO_CLOUDFLARE = "Cloudflare cannot be reached. Check the internet and try again."
NO_EMAIL = "Cloudflare first wants your email address confirmed. Open the link it mailed you, then try again."
NOT_MADE = "Cloudflare could not make the connection. Try again later."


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
