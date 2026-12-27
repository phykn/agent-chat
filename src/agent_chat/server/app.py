"""All that the hub answers over HTTP, on this Mac only: the page and what it asks, and the tools over MCP."""
import asyncio

from starlette.applications import Starlette
from starlette.responses import JSONResponse

from .page import LOCAL_HOSTS, page_routes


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
