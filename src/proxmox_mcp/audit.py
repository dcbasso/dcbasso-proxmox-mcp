"""
audit.py — Immutable audit logger for proxmox-mcp v1.0.1

Records every tool call, result, and guardrail block.
Log entries are append-only and structured (JSON lines).
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from proxmox_mcp.guardrails import AuditConfig

logger = logging.getLogger(__name__)


class AuditLogger:
    """
    Writes structured JSON-lines to an append-only audit log file.
    Each line is a self-contained event record.
    """

    def __init__(self, config: AuditConfig):
        self.config = config
        self._enabled = config.enabled
        if self._enabled:
            self._setup_log_file()

    def _setup_log_file(self) -> None:
        log_path = Path(self.config.log_file).expanduser().resolve()
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log_path = log_path

    def _write(self, record: dict) -> None:
        if not self._enabled:
            return
        record["timestamp"] = datetime.now(timezone.utc).isoformat()
        try:
            with self._log_path.open("a") as f:
                f.write(json.dumps(record) + "\n")
        except OSError as e:
            logger.error(f"Failed to write audit log: {e}")

    # ------------------------------------------------------------------
    # Public methods — one per event type
    # ------------------------------------------------------------------

    def log_action(
        self,
        tool: str,
        args: dict,
        status: Literal["success", "failed", "pending_confirmation"],
        output: str | None = None,
    ) -> None:
        """Log a successfully executed (or attempted) tool call."""
        record: dict = {
            "event": "action",
            "tool": tool,
            "args": self._sanitise_args(args),
            "status": status,
        }
        if self.config.log_output and output is not None:
            record["output_preview"] = output[:500]   # never log full output
        self._write(record)

    def log_blocked(
        self,
        tool: str,
        args: dict,
        reason: str,
        layer: str,
    ) -> None:
        """Log an action that was blocked by guardrails."""
        if not self.config.log_blocked:
            return
        record = {
            "event": "blocked",
            "tool": tool,
            "args": self._sanitise_args(args),
            "reason": reason,
            "guardrail_layer": layer,
        }
        self._write(record)

    def log_confirmation_requested(self, tool: str, args: dict, risk: str) -> None:
        """Log that a confirmation prompt was shown to the user."""
        record = {
            "event": "confirmation_requested",
            "tool": tool,
            "args": self._sanitise_args(args),
            "risk_level": risk,
        }
        self._write(record)

    def log_confirmation_result(
        self, tool: str, approved: bool
    ) -> None:
        """Log the user's confirmation decision."""
        record = {
            "event": "confirmation_result",
            "tool": tool,
            "approved": approved,
        }
        self._write(record)

    def log_guardrail_triggered(
        self, tool: str, rule: str, layer: str
    ) -> None:
        """Log when a guardrail rule fires (even if not fully blocking)."""
        record = {
            "event": "guardrail_triggered",
            "tool": tool,
            "rule": rule,
            "layer": layer,
        }
        self._write(record)

    def log_auth(self, event: str, success: bool, **detail) -> None:
        """Log an OAuth event: client registration, login attempt, token issue/revoke."""
        record = {
            "event": "auth",
            "auth_event": event,
            "success": success,
            **self._sanitise_args(detail),
        }
        self._write(record)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _sanitise_args(args: dict) -> dict:
        """
        Remove sensitive keys from args before logging.
        Guardrail redaction handles output; this handles input.
        """
        sensitive_keys = {
            "token", "secret", "password", "passwd",
            "api_key", "token_secret", "key",
        }
        return {
            k: "[REDACTED]" if k.lower() in sensitive_keys else v
            for k, v in args.items()
        }
