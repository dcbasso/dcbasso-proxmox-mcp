"""
server.py — MCP server entrypoint for proxmox-mcp v1.1.0
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from mcp.server.fastmcp import FastMCP

from proxmox_mcp.agent import ConfirmationAgent
from proxmox_mcp.audit import AuditLogger
from proxmox_mcp.auth import StaticBearerMiddleware, load_auth_token
from proxmox_mcp.config import load_config
from proxmox_mcp.guardrails import GuardrailEngine, load_guardrails
from proxmox_mcp.tools.proxmox_tools import register_proxmox_tools
from proxmox_mcp.tools.ssh_tools import register_ssh_tools


def build_server(
    config_path: str,
    guardrails_path: str | None = None,
    host: str = "0.0.0.0",
    port: int = 8080,
) -> FastMCP:
    config = load_config(config_path)
    user_guardrails = load_guardrails(guardrails_path)

    agent = ConfirmationAgent(threshold=config.mcp.confirmation_threshold)
    guardrails = GuardrailEngine(user_guardrails)
    audit = AuditLogger(user_guardrails.audit)

    server = FastMCP("proxmox-mcp", host=host, port=port)

    register_proxmox_tools(server, config, agent, guardrails, audit)
    register_ssh_tools(server, config, agent, guardrails, audit)

    return server


async def _run(
    config_path: str,
    guardrails_path: str | None,
    transport: str,
    host: str,
    port: int,
) -> None:
    server = build_server(config_path, guardrails_path, host=host, port=port)

    if transport == "stdio":
        await server.run_stdio_async()
        return

    # SSE transport — optionally enforce static Bearer token
    import uvicorn

    app = server.sse_app()

    auth_token = load_auth_token()
    if auth_token:
        app = StaticBearerMiddleware(app, token=auth_token)
        print(f"🔐 Auth enabled — Bearer token required", file=sys.stderr)
    else:
        print(
            "⚠️  MCP_AUTH_TOKEN not set — running without authentication. "
            "Do not expose this server to the internet without a token.",
            file=sys.stderr,
        )

    print(f"🚀 proxmox-mcp SSE server listening on http://{host}:{port}/sse", file=sys.stderr)

    config = uvicorn.Config(app, host=host, port=port, log_level="info")
    uvicorn_server = uvicorn.Server(config)
    await uvicorn_server.serve()


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="proxmox-mcp",
        description="Multi-agent MCP server for Proxmox and SSH management.",
    )
    parser.add_argument(
        "--config",
        default="infra.yaml",
        help="Path to infra.yaml (default: ./infra.yaml)",
    )
    parser.add_argument(
        "--guardrails",
        default=None,
        help="Path to guardrails.yaml (optional, uses built-in defaults if omitted)",
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "sse"],
        default="stdio",
        help="Transport mode: stdio (local, default) or sse (HTTP remote access)",
    )
    parser.add_argument(
        "--host",
        default="0.0.0.0",
        help="Host to bind when using SSE transport (default: 0.0.0.0)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8080,
        help="Port to bind when using SSE transport (default: 8080)",
    )
    args = parser.parse_args()

    try:
        asyncio.run(_run(args.config, args.guardrails, args.transport, args.host, args.port))
    except FileNotFoundError as e:
        print(f"❌ {e}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
