"""What the hub answers: to the app's page over HTTP, on this Mac only, and to the `agent-chat` command of the sessions of
Claude Code and Codex over a socket in the chat's folder."""
import asyncio
import hashlib
import hmac
import io
import json
import os
import subprocess
import zipfile
from pathlib import Path

from starlette.applications import Starlette
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from ..remote.relay import Taken
from ..chat import pictures
from ..chat.messages import GUESTS
from ..store import Refused

LOCAL_HOSTS = {"localhost", "127.0.0.1"}
PAGE = Path(__file__).parents[1] / "page"
KINDS = {".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".webp": "image/webp"}
# The page talks only to this hub; besides its own pictures it loads only those that a message links to, over https, and
# nothing else leaves the Mac. No other site may frame it to trick a click.
POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
          "img-src 'self' https: data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
# Why a picture cannot be shown. The page has these in Korean.
NO_DISK = "The disk with this picture is not connected."
NO_FILE = "This picture is no longer there."
# What the owner has to agree to before a relay is made anew. The page asks them.
TAKEN = "This Cloudflare account has a connection of Agent Chat already."
SETTLED = "This question is settled by now."
# How many messages the page gets at once.
PAGE_LIMIT, SEARCH_LIMIT, WALL_LIMIT = 500, 100, 200
# How many seconds the owner has to see a message on the Mac before their phone tells of it.
GLANCE = 2


def build_app(hub):
    app = Starlette(routes=page_routes(hub))
    over_mcp = OverMCP(hub)

    async def guarded(scope, receive, send):
        # Only this Mac gets in: not a web page behind another host name (DNS rebinding), nor a tunnel such as the
        # Tailscale Funnel an older version may have left on.
        if scope["type"] == "http":
            headers = {name.decode("latin-1"): value.decode("latin-1") for name, value in scope["headers"]}
            if headers.get("host", "").rsplit(":", 1)[0] not in LOCAL_HOSTS or "x-forwarded-for" in headers:
                return await JSONResponse({"error": "The chat is only served on localhost."}, 403)(scope, receive, send)
            if scope["path"] == "/mcp":
                return await (await over_mcp.app())(scope, receive, send)
        await app(scope, receive, send)
    return guarded


class OverMCP:
    """The tools over MCP, for a session that waits since before version 2 and for other programs that have an agent's key.
    Loading MCP takes a second, so that is done once somebody asks."""

    def __init__(self, hub):
        self.hub = hub
        self.loading = asyncio.Lock()
        self.loaded = None

    async def app(self):
        async with self.loading:
            if not self.loaded:
                def load():
                    from .over_mcp import build_mcp
                    return build_mcp(self.hub)
                app, running = await asyncio.to_thread(load), asyncio.Event()

                async def run():
                    async with app.router.lifespan_context(app):
                        running.set()
                        await asyncio.Event().wait()
                self.running = asyncio.create_task(run())
                await running.wait()
                self.loaded = app
        return self.loaded


async def read_json(request):
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise ValueError("Send a JSON object.")
    return body


async def serve_session(hub, reader, writer):
    """Answers one call of the `agent-chat` command: a line of JSON comes in, one goes out. A hub that is about to end says
    nothing, and the command asks the next one."""
    try:
        asked = json.loads(await reader.readline())
        answering = asyncio.create_task(answer_session(hub, **asked))
        # Nothing more comes from the other end, except its end: then nobody waits for the answer any more.
        ended = asyncio.create_task(reader.read())
        await asyncio.wait({answering, ended}, return_when=asyncio.FIRST_COMPLETED)
        ended.cancel()
        if not answering.done():
            answering.cancel()
        elif (answer := answering.result()) is not None:
            try:
                writer.write(json.dumps(answer).encode() + b"\n")
                await writer.drain()
            except OSError:
                if answer.get("expecting_your_reply"):
                    # It ended in this very moment, so nobody heard the call.
                    hub.called(hub.store.find_agent(asked["key"]), None)
    except (OSError, ValueError, TypeError, KeyError):
        # Broken off, or not a call of ours.
        pass
    finally:
        writer.close()


async def answer_session(hub, command, key, folder="", pid=None, program=None, **asked):
    try:
        if pid:
            # A resumed session runs in a new process, and maybe in another program.
            hub.store.set_process(hub.identify(key), pid, program)
        if command == "wait":
            return await hub.wait(key, folder, asked.get("beside", False))
        agent = hub.identify(key)
        if command == "history":
            return hub.history(asked["limit"])
        if command == "pictures":
            for found in asked["found"]:
                hub.picture_brought(**found)
            return {}
        if command == "over":
            hub.session_over(agent, **asked)
            return {}
        if command == "asks":
            hub.window_asks(agent)
            return {}
        if command == "read":
            answer = {"messages": hub.read(agent), "others": hub.turns[agent].others, "back": hub.turns[agent].back}
        elif command == "send":
            sizes = {path: size for path, size in asked.get("sizes", {}).items() if len(size) == 2 and all(type(side) is int and 0 < side < 1e6 for side in size)}
            answer = hub.answer(agent, asked["text"], asked["reply_to"], asked.get("working", False), sizes)
        else:
            raise Refused("There is no such command. Run it again: the app may just have been updated.")
        return answer | {"bring": hub.to_bring(folder)}
    except Refused as e:
        return {"error": str(e)}


def page_routes(hub):
    origins = {f"http://{host}:{hub.cfg['port']}" for host in LOCAL_HOSTS}
    routes = []

    def is_own_page(request):
        # Only the hub's own page may call the API, not other pages served on localhost.
        origin = request.headers.get("origin")
        return (origin is None or origin in origins) and (
            not hub.key or hmac.compare_digest(request.cookies.get("agent-chat", "").encode(), hub.key.encode()))

    def route(path, *methods):
        def add(handler):
            async def guarded(request):
                if not is_own_page(request):
                    # The app looks for its hub without showing the key, and knows it by the number of its process.
                    return JSONResponse({"error": "Only the app itself may do this."}, 403, {"X-Agent-Chat": str(os.getpid())})
                if request.method == "POST" and not request.headers.get("content-type", "").startswith("application/json"):
                    return JSONResponse({"error": "Send JSON."}, 415)
                try:
                    return await handler(request)
                except Taken:
                    return JSONResponse({"error": TAKEN}, 409)
                except (ValueError, OSError) as e:
                    return JSONResponse({"error": str(e)}, 400)
            routes.append(Route(path, guarded, methods=list(methods)))
        return add

    @route("/", "GET")
    async def page(request):
        return part("index.html")

    @route("/page.zip", "GET")
    async def whole_page(request):
        """All files of the page at once, for the phone, which keeps them. have: the hash of what it has."""
        all = io.BytesIO()
        with zipfile.ZipFile(all, "w", zipfile.ZIP_DEFLATED) as packed:
            packed.comment = POLICY.encode()
            for file in parts().values():
                # By its name alone, as the phone's app looks for it. Without its date: the same files give the same hash.
                packed.writestr(zipfile.ZipInfo(file.name), file.read_bytes(), zipfile.ZIP_DEFLATED)
        has = request.query_params.get("have") == hashlib.sha256(all.getvalue()).hexdigest()
        return Response(status_code=304) if has else Response(all.getvalue(), media_type="application/zip")

    @route("/app.apk", "GET")
    async def phone_app(request):
        """The phone's app of this version. It replaces itself by it."""
        from ..remote.phone import APK
        return Response(APK.read_bytes(), media_type="application/vnd.android.package-archive") if APK.exists() else JSONResponse({"error": "No such file."}, 404)

    @route("/page/{file:path}", "GET")
    async def page_part(request):
        file = request.path_params["file"]
        return part(file) if file in parts() else JSONResponse({"error": "No such file."}, 404)

    def parts():
        """The files of the page by their place in it: nothing else is handed out."""
        return {str(file.relative_to(PAGE)): file for file in sorted(PAGE.rglob("*")) if file.suffix in KINDS}

    def part(file):
        # Read every time, so a window opened after an update never shows the old page.
        return Response((PAGE / file).read_bytes(), media_type=KINDS[Path(file).suffix], headers={
            "Cache-Control": "no-store", "X-Frame-Options": "DENY", "Content-Security-Policy": POLICY, "X-Content-Type-Options": "nosniff"})

    @route("/api/chat", "GET", "POST")
    async def chat(request):
        if request.method == "GET":
            # The latest messages, or those before an id; back to another id, when the owner jumps far. after: a page that has
            # the chat up to there gets what is new, or all of it if that does not join on.
            before, since, after = (int(id) if (id := request.query_params.get(key, "")).isdecimal() else None for key in ("before", "since", "after"))
            new = hub.store.read_after(after, PAGE_LIMIT) if after else None
            msgs = hub.store.read_messages(PAGE_LIMIT, before, since) if new is None else new
            more = bool(msgs) and hub.store.has_before(msgs[0]["id"])
            return JSONResponse({"messages": hub.for_app(msgs), "more": more, "joins": new is not None, "settings": hub.settings(),
                                 "seen": hub.store.number("owner_seen"), **hub.state()})
        body = await read_json(request)
        text, reply_to, once = body.get("text"), body.get("reply_to"), body.get("once")
        if not isinstance(text, str) or not 0 < len(text.strip()) <= 20000:
            raise ValueError("Send {\"text\": \"...\"} with 1-20000 characters.")
        msg = hub.owner_says(text.strip(), reply_to if type(reply_to) is int and 0 <= reply_to < 2 ** 63 else None,
                             once if isinstance(once, str) else None, body.get("late") is True)
        return JSONResponse(hub.for_app([msg])[0] | hub.state()) if msg else JSONResponse({"error": SETTLED}, 409)

    @route("/api/seen", "POST")
    async def seen(request):
        """The owner has seen the chat up to a message."""
        id = (await read_json(request)).get("id")
        if type(id) is int and hub.store.number("owner_seen") < id < 2 ** 63:
            hub.store.set_meta("owner_seen", str(id))
            hub.broadcast({"seen": id})
        return JSONResponse({})

    @route("/api/settings", "POST")
    async def settings(request):
        """How the owner wants the page: with notifications, with the list folded, the size of the text; and the sites whose
        pictures it may load by itself."""
        body = await read_json(request)
        for name, kind in (("notify", bool), ("folded", bool), ("zoom", (int, float))):
            if isinstance(body.get(name), kind) and (kind is bool or not isinstance(body[name], bool)):
                hub.change_settings(**{name: body[name]})
        if isinstance(body.get("site"), str):
            hub.change_settings(sites=sorted({*hub.settings().get("sites", []), body["site"][:200]}))
        return JSONResponse(hub.settings())

    @route("/api/search", "GET")
    async def search(request):
        text = request.query_params.get("text", "").strip()
        found = hub.store.search(text, SEARCH_LIMIT) if text else []
        # A picture is found by what was asked for as well.
        made = hub.store.pictures_for([m["id"] for m in found])
        return JSONResponse({"messages": hub.for_app(found), "made": hub.for_app(made), "most": SEARCH_LIMIT})

    @route("/api/agents", "GET")
    async def agents(request):
        return JSONResponse(hub.agents())

    @route("/api/agents/forget", "POST")
    async def forget(request):
        # Removes an agent that is away from the list; its key stops working. Muse and Pickle have Disconnect instead.
        name = (await read_json(request)).get("name")
        agent = next((a for a in hub.store.list_agents() if a["name"] == name), None)
        if not agent or name in GUESTS or agent["state"] != "away":
            raise ValueError("Only an agent that is away can be removed.")
        if hub.claude.is_running(name):
            hub.claude.stop(name)
        hub.store.remove_agent(name)
        hub.tell_app()
        return JSONResponse({})

    @route("/api/agents/stop", "POST")
    async def stop(request):
        """The owner stops a session that works with its window closed."""
        hub.halt((await read_json(request)).get("name"))
        return JSONResponse({})

    @route("/api/question/drop", "POST")
    async def drop(request):
        """The owner does not want to answer a question, or does after all (undo)."""
        body = await read_json(request)
        if type(id := body.get("id")) is int and hub.store.drop_question(id, body.get("undo") is True):
            hub.tell_app()
        return JSONResponse({})

    @route("/api/clear", "POST")
    async def clear(request):
        hub.clear()
        return JSONResponse({})

    @route("/picture/{file}", "GET")
    async def picture(request):
        file = request.path_params["file"]
        path = hub.home / "pictures" / file
        if not pictures.COPY.fullmatch(file) or not path.exists():
            return JSONResponse({"error": "No such picture."}, 404)
        # Not kept by the browser part of the app: clearing the chat deletes them all.
        return FileResponse(path, headers={"Cache-Control": "no-store", "Content-Security-Policy": "default-src 'none'"})

    @route("/api/pictures", "GET")
    async def wall(request):
        """The pictures of the whole chat, the latest first; more of them before an id."""
        before = request.query_params.get("before", "")
        found = hub.wall(WALL_LIMIT, int(before) if before.isdecimal() else None)
        return JSONResponse({"pictures": found, "more": len(found) >= WALL_LIMIT})

    @route("/api/picture", "POST")
    async def open_picture(request):
        """Copies a picture because the owner wants to see it, or shows the original in Finder or in its own app."""
        body = await read_json(request)
        id, n = body.get("id"), body.get("n")
        row = hub.store.picture(id, n) if type(id) is int and type(n) is int else None
        if not row:
            raise ValueError("No such picture.")
        if body.get("do") == "copy":
            if not (found := await hub.copy_picture(id, n, row["path"], asked=True)):
                raise ValueError(NO_DISK if row["place"].startswith("/Volumes/") and not os.path.ismount(row["place"]) else NO_FILE)
            return JSONResponse(found)
        elif await asyncio.to_thread(subprocess.call, ["/usr/bin/open", *(["-R"] if body.get("do") == "show" else []), row["path"]],
                                     stderr=subprocess.DEVNULL):
            raise ValueError(NO_FILE)
        return JSONResponse({})

    @route("/api/muse", "GET", "POST")
    async def muse(request):
        """Connecting Muse: save the key, pair by Bluetooth, or forget both."""
        if request.method == "POST":
            body = await read_json(request)
            if isinstance(body.get("key"), str):
                hub.link.save_key(body["key"].strip())
            elif body.get("pair"):
                await asyncio.to_thread(hub.link.start_pairing)
            elif body.get("cancel"):
                # Once saved, the phone still hears that it worked, and Bluetooth ends by itself.
                if hub.link.step != "saved":
                    await asyncio.to_thread(hub.link.stop_pairing)
            elif body.get("forget_key"):
                # Another key is entered next; a Muse that is in the chat stays in it.
                await hub.link.forget()
            elif body.get("disconnect"):
                await hub.disconnect_muse()
        return JSONResponse(hub.link.state())

    def token_in(body):
        return body["token"].strip() if isinstance(body.get("token"), str) else ""

    @route("/api/pickle", "GET", "POST")
    async def pickle(request):
        """Connecting Pickle: let it in, with a token if there is no relay yet, get what it has to know, or remove the connection."""
        if request.method == "POST":
            body = await read_json(request)
            if body.get("connect"):
                await hub.connect_pickle(token_in(body), body.get("replace") is True)
            elif body.get("invite"):
                if not hub.pickle_state()["invites"]:
                    raise ValueError("Agent Chat does not know Pickle's key.")
                return JSONResponse({"text": hub.pickle.invitation()})
            elif body.get("cleaned"):
                hub.pickle.clean()
            elif body.get("disconnect"):
                await hub.disconnect_pickle()
        return JSONResponse(hub.pickle_state())

    @route("/api/phone", "GET", "POST")
    async def phone(request):
        """Connecting the owner's phone: let it in, with a token if there is no relay yet, show the code for it, make another code,
        or remove the connection."""
        if request.method == "POST":
            body = await read_json(request)
            if body.get("connect"):
                await hub.phone.set_up(token_in(body), body.get("replace") is True)
            elif body.get("code"):
                from ..remote.phone import APP, squares
                code = hub.phone.code()
                return JSONResponse({"code": code, "squares": squares(code), "app": squares(APP)})
            elif body.get("renew"):
                await hub.phone.renew()
            elif body.get("disconnect"):
                await hub.phone.forget()
        return JSONResponse(hub.phone.state())

    @route("/api/events", "GET")
    async def events(request):
        """All that happens, as it happens."""
        async def stream(queue):
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), 15)
                    if event is None:
                        return
                    yield event
                except TimeoutError:
                    yield None
        return streaming(stream)

    @route("/api/news", "GET")
    async def news(request):
        """For a phone whose app is closed: what its owner is told of, and nothing else, since each word wakes the phone. after:
        the last message that the phone knows of. Without it, or if that is from another chat, all that is there is old."""
        async def stream(queue):
            last, after = hub.store.newest(), request.query_params.get("after", "")
            new = hub.news_after(int(after)) if after.isdecimal() and int(after) <= last else []
            # The phone may still show some that came before this line. read: how far the owner has read them, or all of them if they
            # are from another chat.
            known = int(after) if after.isdecimal() else 0
            read = min(known, hub.store.number("owner_seen")) if known <= last else known
            told = max([m["id"] for m in new] + [known * (read < known)])
            yield {"last": last, "news": new} | ({"read": read} if read else {})
            while (event := await queue.get()) is not None:
                if event.get("cleared"):
                    last = told = 0
                    yield event
                elif told and "seen" in event:
                    # Read elsewhere, so its notification goes.
                    told *= event["seen"] < told
                    yield event
                elif event.get("message", {}).get("news") and event["message"]["id"] > last:
                    # Who sits at the Mac sees it there, and the phone stays silent. Its picture is copied meanwhile.
                    await asyncio.sleep(GLANCE)
                    new, last = hub.news_after(last), hub.store.newest()
                    if new:
                        told = new[-1]["id"]
                        yield {"last": last, "news": new}
        return streaming(stream)

    def streaming(stream):
        queue = asyncio.Queue()
        hub.queues.add(queue)

        async def lines():
            try:
                async for event in stream(queue):
                    yield f"data: {json.dumps(event)}\n\n" if event else ": keepalive\n\n"
            finally:
                hub.queues.discard(queue)
        return StreamingResponse(lines(), media_type="text/event-stream")

    return routes
