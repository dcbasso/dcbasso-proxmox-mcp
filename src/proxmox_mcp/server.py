"""
server.py — MCP server entrypoint for proxmox-mcp v1.0.1
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from mcp.server.fastmcp import FastMCP

from proxmox_mcp.agent import ConfirmationAgent
from proxmox_mcp.audit import AuditLogger
from proxmox_mcp.config import load_config
from proxmox_mcp.guardrails import GuardrailEngine, load_guardrails
from proxmox_mcp.tools.proxmox_tools import register_proxmox_tools
from proxmox_mcp.tools.ssh_tools import register_ssh_tools


def build_server(config_path: str, guardrails_path: str | None = None) -> FastMCP:
    config = load_config(config_path)
    user_guardrails = load_guardrails(guardrails_path)

    agent = ConfirmationAgent(threshold=config.mcp.confirmation_threshold)
    guardrails = GuardrailEngine(user_guardrails)
    audit = AuditLogger(user_guardrails.audit)

    server = FastMCP("proxmox-mcp")

    register_proxmox_tools(server, config, agent, guardrails, audit)
    register_ssh_tools(server, config, agent, guardrails, audit)

    return server


async def _run(config_path: str, guardrails_path: str | None) -> None:
    server = build_server(config_path, guardrails_path)
    await server.run_stdio_async()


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
    args = parser.parse_args()

    try:
        asyncio.run(_run(args.config, args.guardrails))
    except FileNotFoundError as e:
        print(f"❌ {e}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
