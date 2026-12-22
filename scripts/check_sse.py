"""
check_sse.py — smoke test for a remote proxmox-mcp SSE server.

Connects with the Bearer token, lists the tools and runs read-only calls only.
Nothing on the infrastructure is changed.

Usage:
    read -rs MCP_AUTH_TOKEN && export MCP_AUTH_TOKEN
    python scripts/check_sse.py http://192.168.1.30:8080/sse
"""

from __future__ import annotations

import asyncio
import os
import sys

from mcp import ClientSession
from mcp.client.sse import sse_client

READ_ONLY_CALLS = [
    ("ssh_list_servers", {}),
    ("proxmox_node_status", {}),
    ("proxmox_list_vms", {}),
]


async def main(url: str, token: str) -> int:
    headers = {"Authorization": f"Bearer {token}"}
    failures = 0
    async with sse_client(url, headers=headers) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            print(f"✅ connected — {len(tools)} tools: {', '.join(t.name for t in tools)}\n")

            for name, args in READ_ONLY_CALLS:
                result = await session.call_tool(name, args)
                text = result.content[0].text if result.content else ""
                failed = result.isError or text.startswith("🚫") or '"error"' in text.lower()
                failures += failed
                status = "❌" if failed else "✅"
                preview = " ".join(text.split())[:300]
                print(f"{status} {name}\n   {preview}\n")
    return 1 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    token = os.environ.get("MCP_AUTH_TOKEN")
    if not token:
        print("❌ MCP_AUTH_TOKEN is not set (use: read -rs MCP_AUTH_TOKEN && export MCP_AUTH_TOKEN)")
        sys.exit(2)
    token = token.strip()
    try:
        sys.exit(asyncio.run(main(sys.argv[1], token)))
    except BaseExceptionGroup as group:
        codes = {
            e.response.status_code
            for e in group.exceptions
            if hasattr(e, "response") and getattr(e.response, "status_code", None)
        }
        if 401 in codes:
            print(f"❌ 401 Unauthorized — the token does not match the server's MCP_AUTH_TOKEN "
                  f"(local token has {len(token)} chars, expected 64)")
        else:
            print(f"❌ connection failed: {group.exceptions[0]!r}")
        sys.exit(1)
    except OSError as e:
        print(f"❌ cannot reach {sys.argv[1]}: {e}")
        sys.exit(1)
