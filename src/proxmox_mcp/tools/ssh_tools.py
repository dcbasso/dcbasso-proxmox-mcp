"""
tools/ssh_tools.py — MCP SSH tools with guardrail + audit integration (v1.0.1)
"""

from __future__ import annotations

import json

from mcp.server.fastmcp import FastMCP
from mcp.types import TextContent

from proxmox_mcp.agent import ConfirmationAgent
from proxmox_mcp.audit import AuditLogger
from proxmox_mcp.config import InfraConfig
from proxmox_mcp.guardrails import GuardrailEngine
from proxmox_mcp.modules.ssh import run_command


def register_ssh_tools(
    server: FastMCP,
    config: InfraConfig,
    agent: ConfirmationAgent,
    guardrails: GuardrailEngine,
    audit: AuditLogger,
) -> None:

    @server.tool()
    def ssh_list_servers() -> list[TextContent]:
        """List all configured servers with their tags and descriptions."""
        servers = [
            {
                "name": name,
                "host": srv.host,
                "user": srv.user,
                "tags": srv.tags,
                "description": srv.description,
                "risk_level": srv.risk_level,
            }
            for name, srv in config.servers.items()
        ]
        audit.log_action("ssh_list_servers", {}, "success")
        return [TextContent(type="text", text=json.dumps(servers, indent=2))]

    @server.tool()
    def ssh_read_file(server_name: str, path: str) -> list[TextContent]:
        """
        Read the contents of a remote file via SSH.

        Args:
            server_name: Key from the 'servers' section in infra.yaml.
            path:        Absolute path to the file on the remote server.
        """
        args = {"server": server_name, "path": path}

        if server_name not in config.servers:
            return [TextContent(type="text", text=f"❌ Server '{server_name}' not found.")]

        # Guardrail: blocked files
        gr = guardrails.check_file_read(path)
        if not gr.allowed:
            audit.log_blocked("ssh_read_file", args, gr.reason, gr.layer)
            return [TextContent(
                type="text",
                text=f"🚫 **Blocked by guardrails ({gr.layer})**\n{gr.reason}",
            )]

        result = run_command(config.servers[server_name], f"cat {path}")
        result["stdout"] = guardrails.redact(result["stdout"])
        result["stderr"] = guardrails.redact(result["stderr"])

        audit.log_action("ssh_read_file", args, "success" if result["success"] else "failed")
        return [TextContent(type="text", text=json.dumps(result, indent=2))]

    @server.tool()
    def ssh_execute(
        server_name: str,
        command: str,
        confirmed: bool = False,
    ) -> list[TextContent]:
        """
        Execute a shell command on a configured server via SSH.

        Args:
            server_name: Key from the 'servers' section in infra.yaml.
            command:     Shell command to run.
            confirmed:   Must be True for medium/high risk commands.
        """
        args = {"server": server_name, "command": command}

        if server_name not in config.servers:
            return [TextContent(type="text", text=f"❌ Server '{server_name}' not found.")]

        # Layer 1: guardrail check (before anything else)
        gr = guardrails.check_command(server_name, command)
        if not gr.allowed:
            audit.log_blocked("ssh_execute", args, gr.reason, gr.layer)
            return [TextContent(
                type="text",
                text=(
                    f"🚫 **Blocked by guardrails ({gr.layer})**\n"
                    f"{gr.reason}\n\n"
                    f"If you believe this is a mistake, review your `guardrails.yaml`."
                ),
            )]

        # Layer 2: confirmation agent
        req = agent.analyse("ssh_execute", args)
        if agent.needs_confirmation(req) and not confirmed:
            audit.log_confirmation_requested("ssh_execute", args, req.risk)
            return [TextContent(type="text", text=agent.format_prompt(req))]

        if confirmed:
            audit.log_confirmation_result("ssh_execute", approved=True)

        # Execute
        result = run_command(
            config.servers[server_name],
            command,
            timeout=guardrails.command_timeout,
        )

        # Redact output before returning to the model
        result["stdout"] = guardrails.redact(result["stdout"])
        result["stderr"] = guardrails.redact(result["stderr"])

        status = "success" if result["success"] else "failed"
        audit.log_action("ssh_execute", args, status, result["stdout"])
        return [TextContent(type="text", text=json.dumps(result, indent=2))]
