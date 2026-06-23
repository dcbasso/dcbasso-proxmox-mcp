"""
agent.py — Security sub-agent that classifies risk and manages confirmations.

This is the second agent in the multi-agent architecture:
  Agent 1 (Claude / MCP host) — receives user intent, calls tools
  Agent 2 (this module)       — intercepts destructive actions, confirms with user
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import anthropic

# ---------------------------------------------------------------------------
# Risk table — static classification for known tools
# ---------------------------------------------------------------------------

TOOL_RISK: dict[str, Literal["none", "low", "medium", "high"]] = {
    # Read-only — no confirmation needed
    "proxmox_node_status": "none",
    "proxmox_disk_status": "none",
    "proxmox_list_vms": "none",
    "proxmox_task_history": "none",
    "proxmox_rrd_data": "none",
    "proxmox_check_updates": "none",
    "ssh_read_file": "none",
    # Low risk
    "vm_start": "low",
    # Medium risk
    "vm_stop": "medium",
    "vm_shutdown": "medium",
    # High risk — always confirm
    "vm_restart": "high",
    "proxmox_apply_updates": "high",
    "ssh_execute": "dynamic",   # analysed per-command by the AI agent
}

RISK_ORDER = {"none": 0, "low": 1, "medium": 2, "high": 3}
THRESHOLD_MAP = {"low": 1, "medium": 2, "high": 3}


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class ConfirmationRequest:
    tool: str
    args: dict
    risk: Literal["none", "low", "medium", "high"]
    reason: str
    reversible: bool
    summary: str          # human-readable description of the action


@dataclass
class ConfirmationResult:
    approved: bool
    message: str


# ---------------------------------------------------------------------------
# Risk analyser for dynamic tools (ssh_execute)
# ---------------------------------------------------------------------------

_DANGEROUS_PATTERNS = [
    "rm -rf", "mkfs", "dd if=", ":(){ :|:& };:",   # destructive
    "> /dev/", "shred", "wipefs",
]

_MEDIUM_PATTERNS = [
    "apt ", "dpkg ", "systemctl ", "reboot", "shutdown",
    "chmod", "chown", "mv ", "cp -r",
]


def _classify_ssh_command(command: str) -> tuple[Literal["low", "medium", "high"], bool]:
    """Heuristic classification for arbitrary shell commands."""
    lower = command.lower()
    for pat in _DANGEROUS_PATTERNS:
        if pat in lower:
            return "high", False
    for pat in _MEDIUM_PATTERNS:
        if pat in lower:
            return "medium", True
    return "low", True


# ---------------------------------------------------------------------------
# AI-powered risk analyser (fallback / extended analysis)
# ---------------------------------------------------------------------------

def ai_analyse_risk(tool: str, args: dict) -> ConfirmationRequest:
    """
    Use a Claude call to produce a structured risk assessment.
    This gives the agent contextual understanding beyond static rules.
    """
    client = anthropic.Anthropic()

    prompt = f"""You are a security agent for an infrastructure management system.
Analyse this tool call and respond ONLY with a JSON object (no markdown, no explanation):

Tool: {tool}
Arguments: {args}

Required JSON format:
{{
  "risk": "none" | "low" | "medium" | "high",
  "reversible": true | false,
  "reason": "one sentence explaining the risk",
  "summary": "plain-English description of what this action will do"
}}

Guidelines:
- "none": pure read operation, no side effects
- "low": minor change, easily reversible
- "medium": significant change, reversible with effort
- "high": destructive, data loss possible, or not reversible
"""

    response = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=256,
        messages=[{"role": "user", "content": prompt}],
    )

    import json
    data = json.loads(response.content[0].text)

    return ConfirmationRequest(
        tool=tool,
        args=args,
        risk=data["risk"],
        reason=data["reason"],
        reversible=data["reversible"],
        summary=data["summary"],
    )


# ---------------------------------------------------------------------------
# Main confirmation gate
# ---------------------------------------------------------------------------

class ConfirmationAgent:
    """
    Intercepts tool calls and decides whether confirmation is needed.
    Uses static rules for known tools and AI analysis for dynamic ones.
    """

    def __init__(self, threshold: Literal["low", "medium", "high"] = "medium"):
        self.threshold = threshold
        self._threshold_value = THRESHOLD_MAP[threshold]

    def analyse(self, tool: str, args: dict) -> ConfirmationRequest:
        """Build a ConfirmationRequest for the given tool call."""
        risk_label = TOOL_RISK.get(tool, "medium")

        if risk_label == "dynamic":
            if tool == "ssh_execute":
                command = args.get("command", "")
                risk_label, reversible = _classify_ssh_command(command)
                summary = f"Run shell command on remote server: `{command}`"
                reason = f"Command classified as {risk_label} risk based on pattern analysis."
                return ConfirmationRequest(
                    tool=tool,
                    args=args,
                    risk=risk_label,
                    reversible=reversible,
                    reason=reason,
                    summary=summary,
                )
            # Unknown dynamic tool — delegate to AI agent
            return ai_analyse_risk(tool, args)

        # Static classification
        descriptions = {
            "proxmox_apply_updates": "Apply all pending apt updates on the Proxmox node.",
            "vm_restart": f"Restart VM/container {args.get('vmid')}.",
            "vm_stop": f"Stop VM/container {args.get('vmid')} (hard stop).",
            "vm_shutdown": f"Gracefully shut down VM/container {args.get('vmid')}.",
            "vm_start": f"Start VM/container {args.get('vmid')}.",
        }

        return ConfirmationRequest(
            tool=tool,
            args=args,
            risk=risk_label,
            reversible=risk_label in ("none", "low", "medium"),
            reason=f"Action '{tool}' is classified as {risk_label} risk.",
            summary=descriptions.get(tool, f"Execute {tool} with args {args}"),
        )

    def needs_confirmation(self, request: ConfirmationRequest) -> bool:
        """Return True if the risk level meets or exceeds the configured threshold."""
        return RISK_ORDER[request.risk] >= self._threshold_value

    def format_prompt(self, request: ConfirmationRequest) -> str:
        """Format a human-readable confirmation prompt."""
        risk_emoji = {"none": "✅", "low": "🟡", "medium": "🟠", "high": "🔴"}
        reversible_str = "Yes" if request.reversible else "**No** ⚠️"
        return (
            f"\n{'='*50}\n"
            f"⚠️  **Confirmation Required**\n"
            f"{'='*50}\n"
            f"**Action:**      {request.summary}\n"
            f"**Risk level:**  {risk_emoji[request.risk]} {request.risk.upper()}\n"
            f"**Reversible:**  {reversible_str}\n"
            f"**Reason:**      {request.reason}\n"
            f"{'='*50}\n"
            f"Do you want to proceed? Reply **yes** to confirm or **no** to cancel.\n"
        )
