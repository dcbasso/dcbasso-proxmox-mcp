"""
tools/proxmox_tools.py — MCP Proxmox tools with guardrail + audit integration (v1.0.1)
"""

from __future__ import annotations

import json

from mcp.server.fastmcp import FastMCP
from mcp.types import TextContent

from proxmox_mcp.agent import ConfirmationAgent
from proxmox_mcp.audit import AuditLogger
from proxmox_mcp.config import InfraConfig
from proxmox_mcp.guardrails import GuardrailEngine
from proxmox_mcp.modules.proxmox import ProxmoxClient


def register_proxmox_tools(
    server: FastMCP,
    config: InfraConfig,
    agent: ConfirmationAgent,
    guardrails: GuardrailEngine,
    audit: AuditLogger,
) -> None:

    client = ProxmoxClient(config.proxmox)

    # ------------------------------------------------------------------
    # Read-only tools
    # ------------------------------------------------------------------

    @server.tool()
    def proxmox_node_status() -> list[TextContent]:
        """Get current CPU, memory, and uptime of the Proxmox node."""
        data = client.node_status()
        audit.log_action("proxmox_node_status", {}, "success")
        return [TextContent(type="text", text=json.dumps(data, indent=2))]

    @server.tool()
    def proxmox_disk_status() -> list[TextContent]:
        """List all storage pools with usage information."""
        data = client.disk_status()
        audit.log_action("proxmox_disk_status", {}, "success")
        return [TextContent(type="text", text=json.dumps(data, indent=2))]

    @server.tool()
    def proxmox_list_vms() -> list[TextContent]:
        """List all VMs and LXC containers with status and resource usage."""
        data = client.list_vms()
        audit.log_action("proxmox_list_vms", {}, "success")
        return [TextContent(type="text", text=json.dumps(data, indent=2))]

    @server.tool()
    def proxmox_task_history(limit: int = 20) -> list[TextContent]:
        """
        Show recent task history from Proxmox.

        Args:
            limit: Maximum number of tasks to return (default 20).
        """
        data = client.task_history(limit=limit)
        audit.log_action("proxmox_task_history", {"limit": limit}, "success")
        return [TextContent(type="text", text=json.dumps(data, indent=2))]

    @server.tool()
    def proxmox_rrd_data(timeframe: str = "hour") -> list[TextContent]:
        """
        Get historical CPU and memory usage.

        Args:
            timeframe: hour | day | week | month | year
        """
        data = client.rrd_data(timeframe=timeframe)
        audit.log_action("proxmox_rrd_data", {"timeframe": timeframe}, "success")
        return [TextContent(type="text", text=json.dumps(data, indent=2))]

    @server.tool()
    def proxmox_check_updates() -> list[TextContent]:
        """List all pending apt package updates on the Proxmox node."""
        data = client.check_updates()
        audit.log_action("proxmox_check_updates", {}, "success")
        if not data:
            return [TextContent(type="text", text="✅ No pending updates.")]
        return [TextContent(type="text", text=json.dumps(data, indent=2))]

    # ------------------------------------------------------------------
    # Write tools — require confirmation + audit
    # ------------------------------------------------------------------

    @server.tool()
    def proxmox_apply_updates(confirmed: bool = False) -> list[TextContent]:
        """
        Apply all pending apt updates on the Proxmox node.

        Args:
            confirmed: Must be True to execute.
        """
        args = {}
        req = agent.analyse("proxmox_apply_updates", args)
        if agent.needs_confirmation(req) and not confirmed:
            audit.log_confirmation_requested("proxmox_apply_updates", args, req.risk)
            return [TextContent(type="text", text=agent.format_prompt(req))]

        if confirmed:
            audit.log_confirmation_result("proxmox_apply_updates", approved=True)

        data = client.apply_updates()
        audit.log_action("proxmox_apply_updates", args, "success")
        return [TextContent(type="text", text=json.dumps(data, indent=2))]

    @server.tool()
    def proxmox_vm_action(
        vmid: int,
        action: str,
        vm_type: str = "qemu",
        confirmed: bool = False,
    ) -> list[TextContent]:
        """
        Execute an action on a VM or LXC container.

        Args:
            vmid:      The VM or container ID.
            action:    start | stop | restart | shutdown
            vm_type:   qemu (VM) | lxc (container). Default: qemu.
            confirmed: Must be True for destructive actions.
        """
        args = {"vmid": vmid, "action": action, "vm_type": vm_type}
        tool_name = f"vm_{action}"

        req = agent.analyse(tool_name, args)
        if agent.needs_confirmation(req) and not confirmed:
            audit.log_confirmation_requested(tool_name, args, req.risk)
            return [TextContent(type="text", text=agent.format_prompt(req))]

        if confirmed:
            audit.log_confirmation_result(tool_name, approved=True)

        data = client.vm_action(vmid=vmid, action=action, vm_type=vm_type)
        audit.log_action(tool_name, args, "success")
        return [TextContent(type="text", text=json.dumps(data, indent=2))]
