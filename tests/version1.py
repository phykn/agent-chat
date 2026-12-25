"""The way sessions of version 1 talk to the hub, which it still understands: MCP over HTTP with the agent's key."""
import json

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client


async def call_tool(url, key, tool, args=None):
    async with httpx2.AsyncClient(trust_env=False, headers={"Authorization": f"Bearer {key}"}) as http:
        async with Client(streamable_http_client(url, http_client=http)) as client:
            result = await client.call_tool(tool, args or {})
    if result.is_error:
        raise ValueError(result.content[0].text.removeprefix(f"Error executing tool {tool}: "))
    return [json.loads(item.text) for item in result.content]
