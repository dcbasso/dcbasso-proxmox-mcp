"""
check_sse.py — smoke test for a remote proxmox-mcp server (SSE or streamable HTTP).

Connects with the Bearer token, lists the tools and runs read-only calls only.
Nothing on the infrastructure is changed.

Usage:
    read -rs MCP_AUTH_TOKEN && export MCP_AUTH_TOKEN
    python scripts/check_sse.py http://192.168.1.30:8080/sse
    python scripts/check_sse.py http://192.168.1.30:8080/sse --ssh   # also runs `hostname` on every server
    python scripts/check_sse.py http://192.168.1.30:8080/mcp         # --transport http (URL ends in /mcp)
"""

from __future__ import annotations

import asyncio
import json
import os
import sys

from mcp import ClientSession
from contextlib import asynccontextmanager

from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamablehttp_client

READ_ONLY_CALLS = [
    ("ssh_list_servers", {}),
    ("proxmox_node_status", {}),
    ("proxmox_list_vms", {}),
]


def _report(name: str, text: str, is_error: bool) -> bool:
    failed = bool(is_error) or text.startswith(("🚫", "\n=")) or '"error"' in text.lower()
    preview = " ".join(text.split())[:300]
    print(f"{'❌' if failed else '✅'} {name}\n   {preview}\n")
    return failed


@asynccontextmanager
async def _connect(url: str, headers: dict[str, str]):
    if url.rstrip("/").endswith("/mcp"):
        async with streamablehttp_client(url, headers=headers) as (read, write, _):
            yield read, write
    else:
        async with sse_client(url, headers=headers) as (read, write):
            yield read, write


async def main(url: str, token: str, ssh: bool = False) -> int:
    headers = {"Authorization": f"Bearer {token}"}
    failures = 0
    async with _connect(url, headers) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            print(f"✅ connected — {len(tools)} tools: {', '.join(t.name for t in tools)}\n")

            servers: list[str] = []
            for name, args in READ_ONLY_CALLS:
                result = await session.call_tool(name, args)
                text = result.content[0].text if result.content else ""
                failures += _report(name, text, result.isError)
                if name == "ssh_list_servers" and not result.isError:
                    try:
                        servers = [s["name"] for s in json.loads(text)]
                    except (ValueError, KeyError, TypeError):
                        pass

            if ssh:
                for server in servers:
                    result = await session.call_tool(
                        "ssh_execute", {"server_name": server, "command": "hostname"}
                    )
                    text = result.content[0].text if result.content else ""
                    failures += _report(f"ssh_execute {server}: hostname", text, result.isError)
    return 1 if failures else 0


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--ssh"]
    with_ssh = "--ssh" in sys.argv[1:]
    if len(args) != 1:
        print(__doc__)
        sys.exit(2)
    url = args[0]
    token = os.environ.get("MCP_AUTH_TOKEN")
    if not token:
        print("❌ MCP_AUTH_TOKEN is not set (use: read -rs MCP_AUTH_TOKEN && export MCP_AUTH_TOKEN)")
        sys.exit(2)
    token = token.strip()
    try:
        sys.exit(asyncio.run(main(url, token, with_ssh)))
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
        print(f"❌ cannot reach {url}: {e}")
        sys.exit(1)
