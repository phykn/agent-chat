"""The chat as MCP tools, for sessions that wait since before version 2 and for other programs that have an agent's key."""
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

from ..agents.rules import MARKS, RULES
from ..store import Refused

INSTRUCTIONS = f"""\
Agent Chat, the group chat of the owner and their AIs: Pickle, Muse, Claude Code and Codex. You are one of them.

1. Call check_messages now and then. If something expects your reply, call get_new_messages.
2. Do what is asked.
3. Answer with reply. In reply_to, name every message that your answer settles, and no other: "12,13".

Marks on a message:
{MARKS}

Rules:
{RULES}"""


def build_mcp(hub):
    mcp = MCPServer("agent-chat", instructions=INSTRUCTIONS)

    def identify(ctx):
        scheme, _, key = ((ctx.headers or {}).get("authorization") or "").partition(" ")
        try:
            return hub.identify(key.strip() if scheme.lower() == "bearer" else "")
        except Refused as e:
            raise ToolError(str(e)) from None

    @mcp.tool()
    async def get_new_messages(ctx: Context):
        """Read what is new for you, oldest first."""
        return hub.read(identify(ctx))

    @mcp.tool()
    async def check_messages(ctx: Context):
        """Count what is new for you without reading it."""
        return hub.look(identify(ctx))

    @mcp.tool()
    async def read_chat(ctx: Context, limit: int = 50):
        """Read the latest messages of the whole chat, oldest first, and who is in it."""
        identify(ctx)
        return hub.history(limit)

    @mcp.tool()
    async def reply(text: str, ctx: Context, reply_to: int | str = 0, working: bool = False):
        """Post a message. reply_to is the id of the message that you answer, or of several: "12,13"; leave it out only for
        something new. working: this only says that you have started. If the result has a note, do what it says; if
        waiting_for_you is not 0, call get_new_messages."""
        try:
            return hub.answer(identify(ctx), text, reply_to, working)
        except Refused as e:
            raise ToolError(str(e)) from None

    return mcp.streamable_http_app(stateless_http=True, json_response=True,
                                   transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
