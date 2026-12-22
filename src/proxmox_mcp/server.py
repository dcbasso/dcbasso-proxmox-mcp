"""
server.py — MCP server entrypoint for proxmox-mcp v1.2.0
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from mcp.server.auth.settings import (
    AuthSettings,
    ClientRegistrationOptions,
    RevocationOptions,
)
from mcp.server.fastmcp import FastMCP

from proxmox_mcp.agent import ConfirmationAgent
from proxmox_mcp.audit import AuditLogger
from proxmox_mcp.auth import StaticBearerMiddleware, load_auth_token
from proxmox_mcp.config import load_config
from proxmox_mcp.oauth import OAuthConfigError, OwnerOAuthProvider, load_oauth_env
from proxmox_mcp.guardrails import GuardrailEngine, load_guardrails
from proxmox_mcp.tools.proxmox_tools import register_proxmox_tools
from proxmox_mcp.tools.ssh_tools import register_ssh_tools


def build_server(
    config_path: str,
    guardrails_path: str | None = None,
    host: str = "0.0.0.0",
    port: int = 8080,
    transport: str = "stdio",
) -> FastMCP:
    config = load_config(config_path)
    user_guardrails = load_guardrails(guardrails_path)

    agent = ConfirmationAgent(threshold=config.mcp.confirmation_threshold)
    guardrails = GuardrailEngine(user_guardrails)
    audit = AuditLogger(user_guardrails.audit)

    oauth_env = load_oauth_env() if transport != "stdio" else None
    if oauth_env is None:
        server = FastMCP("proxmox-mcp", host=host, port=port)
    else:
        provider = OwnerOAuthProvider(oauth_env, audit=audit, static_token=load_auth_token())
        endpoint = "/mcp" if transport == "http" else "/sse"
        server = FastMCP(
            "proxmox-mcp",
            host=host,
            port=port,
            auth=AuthSettings(
                issuer_url=oauth_env.public_url,
                resource_server_url=oauth_env.public_url + endpoint,
                client_registration_options=ClientRegistrationOptions(enabled=True),
                revocation_options=RevocationOptions(enabled=True),
            ),
            auth_server_provider=provider,
        )
        server.custom_route("/login", methods=["GET", "POST"], include_in_schema=False)(
            provider.handle_login
        )

    register_proxmox_tools(server, config, agent, guardrails, audit)
    register_ssh_tools(server, config, agent, guardrails, audit)

    return server


def build_http_app(server: FastMCP):
    """
    Streamable HTTP app at /mcp that also serves the legacy SSE endpoints
    (/sse + /messages/), so claude.ai (/mcp) and older clients such as a
    Claude Code entry registered with --transport sse keep working together.
    The SSE routes carry the same auth wrapper as /mcp.
    """
    app = server.streamable_http_app()
    legacy = {server.settings.sse_path, server.settings.message_path.rstrip("/")}
    for route in server.sse_app().routes:
        if getattr(route, "path", None) in legacy:
            app.router.routes.append(route)
    return app


async def _run(
    config_path: str,
    guardrails_path: str | None,
    transport: str,
    host: str,
    port: int,
) -> None:
    server = build_server(config_path, guardrails_path, host=host, port=port,
                          transport=transport)

    if transport == "stdio":
        await server.run_stdio_async()
        return

    # HTTP transports (sse or streamable http)
    import uvicorn

    app = server.sse_app() if transport == "sse" else build_http_app(server)
    endpoint = "/sse" if transport == "sse" else "/mcp (+ /sse)"

    auth_token = load_auth_token()
    if server.settings.auth is not None:
        # OAuth provider also accepts the static MCP_AUTH_TOKEN, if set.
        print(
            f"🔐 OAuth enabled (owner login with password + TOTP), issuer "
            f"{server.settings.auth.issuer_url}"
            + (" — static Bearer token also accepted" if auth_token else ""),
            file=sys.stderr,
        )
    elif auth_token:
        app = StaticBearerMiddleware(app, token=auth_token)
        print("🔐 Auth enabled — Bearer token required", file=sys.stderr)
    else:
        print(
            "⚠️  MCP_AUTH_TOKEN not set — running without authentication. "
            "Do not expose this server to the internet without a token.",
            file=sys.stderr,
        )

    print(f"🚀 proxmox-mcp {transport} server listening on http://{host}:{port}{endpoint}",
          file=sys.stderr)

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
        choices=["stdio", "sse", "http"],
        default="stdio",
        help="Transport mode: stdio (local, default), sse (/sse only) or http "
        "(streamable HTTP at /mcp, plus /sse for older clients) for remote access",
    )
    parser.add_argument(
        "--host",
        default="0.0.0.0",
        help="Host to bind for sse/http transports (default: 0.0.0.0)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8080,
        help="Port to bind for sse/http transports (default: 8080)",
    )
    args = parser.parse_args()

    try:
        asyncio.run(_run(args.config, args.guardrails, args.transport, args.host, args.port))
    except (FileNotFoundError, OAuthConfigError) as e:
        print(f"❌ {e}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
