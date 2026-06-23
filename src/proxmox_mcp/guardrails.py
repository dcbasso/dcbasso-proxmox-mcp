"""
guardrails.py — Two-layer guardrail engine for proxmox-mcp v1.0.1

Layer 1 (built-in): hard rules, always enforced, cannot be disabled.
Layer 2 (user):     loaded from guardrails.yaml, extends built-in rules.

Every action passes through check() before execution.
Every result passes through redact() before being returned to the model.
"""

from __future__ import annotations

import fnmatch
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import yaml

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Built-in constants (immutable — not configurable by the user)
# ---------------------------------------------------------------------------

_BUILTIN_BLACKLIST: list[str] = [
    "rm -rf /",
    "rm -rf /*",
    "mkfs",
    "dd if=",
    "> /dev/sd",
    "> /dev/nvme",
    ":(){ :|:& };",
    "shred",
    "wipefs",
    "fdisk",
    "parted",
]

_BUILTIN_PIPE_TO_SHELL: list[re.Pattern] = [
    re.compile(r"(curl|wget|fetch)\b.+\|\s*(ba)?sh"),
    re.compile(r"\|\s*(ba)?sh\b"),
    re.compile(r"\|\s*python\d?\b"),
]

_BUILTIN_BLOCKED_FILES: list[str] = [
    "/etc/shadow",
    "/etc/gshadow",
    "~/.ssh/id_rsa",
    "~/.ssh/id_ed25519",
    "~/.ssh/id_ecdsa",
    "**/*.pem",
    "**/*.key",
    "**/.env",
    "**/secrets.yaml",
    "**/secrets.yml",
]

_BUILTIN_REDACT_PATTERNS: list[re.Pattern] = [
    re.compile(r'(?i)(password|passwd|token|secret|api_key)\s*=\s*\S+'),
    re.compile(r'(?i)Authorization:\s*(Bearer|Basic)\s+\S+'),
    re.compile(r'(?i)PROXMOX_TOKEN=\S+'),
    re.compile(r'-----BEGIN .* PRIVATE KEY-----[\s\S]+?-----END .* PRIVATE KEY-----'),
]

_BUILTIN_BLOCKED_ENV_COMMANDS = {"env", "printenv", "set", "export"}


# ---------------------------------------------------------------------------
# Result dataclass
# ---------------------------------------------------------------------------

@dataclass
class GuardrailResult:
    allowed: bool
    reason: str = ""
    layer: Literal["builtin", "user", ""] = ""

    @classmethod
    def ok(cls) -> "GuardrailResult":
        return cls(allowed=True)

    @classmethod
    def block(cls, reason: str, layer: Literal["builtin", "user"]) -> "GuardrailResult":
        return cls(allowed=False, reason=reason, layer=layer)


# ---------------------------------------------------------------------------
# User config loader
# ---------------------------------------------------------------------------

@dataclass
class RateLimitConfig:
    enabled: bool = False
    vm_restart_per_hour: int = 3
    node_update_per_day: int = 1
    ssh_execute_per_minute: int = 20


@dataclass
class AuditConfig:
    enabled: bool = True
    log_file: str = "./logs/audit.log"
    log_output: bool = False
    log_blocked: bool = True


@dataclass
class UserGuardrails:
    custom_blacklist: list[str] = field(default_factory=list)
    custom_blocked_files: list[str] = field(default_factory=list)
    custom_redact_patterns: list[re.Pattern] = field(default_factory=list)
    whitelist_per_server: dict[str, list[str]] = field(default_factory=dict)
    allowed_directories_per_server: dict[str, list[str]] = field(default_factory=dict)
    block_pipe_to_shell: bool = True
    block_env_dump: bool = True
    timeout_seconds: int = 30
    rate_limiting: RateLimitConfig = field(default_factory=RateLimitConfig)
    audit: AuditConfig = field(default_factory=AuditConfig)


def load_guardrails(path: str | Path | None) -> UserGuardrails:
    """Load user guardrails from YAML. Returns defaults if path is None."""
    if path is None:
        return UserGuardrails()

    config_path = Path(path).expanduser().resolve()
    if not config_path.exists():
        logger.warning(f"Guardrails file not found at {config_path}. Using built-in defaults only.")
        return UserGuardrails()

    with config_path.open() as f:
        raw = yaml.safe_load(f) or {}

    g = UserGuardrails()

    # Commands
    cmds = raw.get("commands", {})
    bl = cmds.get("blacklist", {})
    g.custom_blacklist = bl.get("custom", []) or []
    g.block_pipe_to_shell = cmds.get("block_pipe_to_shell", True)
    g.whitelist_per_server = cmds.get("whitelist_per_server", {}) or {}
    g.allowed_directories_per_server = cmds.get("allowed_directories_per_server", {}) or {}
    g.timeout_seconds = cmds.get("timeout_seconds", 30)

    # Sensitive data
    sd = raw.get("sensitive_data", {})
    bf = sd.get("blocked_files", {})
    g.custom_blocked_files = bf.get("custom", []) or []
    g.block_env_dump = sd.get("block_env_dump", True)
    rp = sd.get("redact_patterns", {})
    for pattern_str in (rp.get("custom", []) or []):
        try:
            g.custom_redact_patterns.append(re.compile(pattern_str))
        except re.error as e:
            logger.warning(f"Invalid redact pattern '{pattern_str}': {e}")

    # Rate limiting
    rl = raw.get("rate_limiting", {})
    g.rate_limiting = RateLimitConfig(
        enabled=rl.get("enabled", False),
        vm_restart_per_hour=rl.get("rules", {}).get("vm_restart_per_hour", 3),
        node_update_per_day=rl.get("rules", {}).get("node_update_per_day", 1),
        ssh_execute_per_minute=rl.get("rules", {}).get("ssh_execute_per_minute", 20),
    )

    # Audit
    au = raw.get("audit", {})
    g.audit = AuditConfig(
        enabled=au.get("enabled", True),
        log_file=au.get("log_file", "./logs/audit.log"),
        log_output=au.get("log_output", False),
        log_blocked=au.get("log_blocked", True),
    )

    return g


# ---------------------------------------------------------------------------
# Main engine
# ---------------------------------------------------------------------------

class GuardrailEngine:
    """
    Enforces built-in + user-defined guardrails on every tool call.

    Usage:
        engine = GuardrailEngine(user_guardrails)
        result = engine.check_command("proxmox-main", "rm -rf /")
        if not result.allowed:
            return error(result.reason)

        safe_output = engine.redact(raw_output)
    """

    def __init__(self, user: UserGuardrails):
        self.user = user

    # ------------------------------------------------------------------
    # Command checks
    # ------------------------------------------------------------------

    def check_command(self, server_name: str, command: str) -> GuardrailResult:
        """Run all command guardrails. Returns first violation found."""
        cmd = command.strip()

        # 1. Built-in hard blacklist
        for pattern in _BUILTIN_BLACKLIST:
            if pattern.lower() in cmd.lower():
                return GuardrailResult.block(
                    f"Command matches built-in blacklist pattern: '{pattern}'",
                    layer="builtin",
                )

        # 2. User custom blacklist
        for pattern in self.user.custom_blacklist:
            if pattern.lower() in cmd.lower():
                return GuardrailResult.block(
                    f"Command matches user-defined blacklist pattern: '{pattern}'",
                    layer="user",
                )

        # 3. Pipe-to-shell (built-in, user can disable only in user layer)
        if self.user.block_pipe_to_shell:
            for regex in _BUILTIN_PIPE_TO_SHELL:
                if regex.search(cmd):
                    return GuardrailResult.block(
                        "Pipe-to-shell pattern detected (e.g. curl|bash). "
                        "This is a supply chain attack vector and is always blocked.",
                        layer="builtin",
                    )

        # 4. Env dump protection
        if self.user.block_env_dump:
            base_cmd = cmd.split()[0] if cmd.split() else ""
            if base_cmd in _BUILTIN_BLOCKED_ENV_COMMANDS:
                return GuardrailResult.block(
                    f"Command '{base_cmd}' would dump environment variables. "
                    "Use specific variable access instead (e.g. echo $VAR).",
                    layer="builtin",
                )

        # 5. Server whitelist (user-defined)
        whitelist = self.user.whitelist_per_server.get(server_name)
        if whitelist:
            if not any(cmd.startswith(allowed) for allowed in whitelist):
                return GuardrailResult.block(
                    f"Command not in whitelist for server '{server_name}'. "
                    f"Allowed prefixes: {whitelist}",
                    layer="user",
                )

        # 6. Allowed directories (user-defined)
        allowed_dirs = self.user.allowed_directories_per_server.get(server_name)
        if allowed_dirs:
            # Check if command references a path outside allowed dirs
            tokens = cmd.split()
            for token in tokens:
                if token.startswith("/") and not any(
                    token.startswith(d) for d in allowed_dirs
                ):
                    return GuardrailResult.block(
                        f"Path '{token}' is outside allowed directories for "
                        f"server '{server_name}': {allowed_dirs}",
                        layer="user",
                    )

        return GuardrailResult.ok()

    def check_file_read(self, file_path: str) -> GuardrailResult:
        """Check if a file path is allowed to be read."""
        expanded = os.path.expanduser(file_path)

        all_blocked = _BUILTIN_BLOCKED_FILES + self.user.custom_blocked_files
        for pattern in all_blocked:
            expanded_pattern = os.path.expanduser(pattern)
            if fnmatch.fnmatch(expanded, expanded_pattern) or expanded == expanded_pattern:
                layer: Literal["builtin", "user"] = (
                    "builtin" if pattern in _BUILTIN_BLOCKED_FILES else "user"
                )
                return GuardrailResult.block(
                    f"File '{file_path}' is blocked by guardrails (pattern: '{pattern}').",
                    layer=layer,
                )

        return GuardrailResult.ok()

    # ------------------------------------------------------------------
    # Output redaction
    # ------------------------------------------------------------------

    def redact(self, text: str) -> str:
        """
        Redact sensitive patterns from any output string before
        it is returned to the model or written to logs.
        """
        all_patterns = _BUILTIN_REDACT_PATTERNS + self.user.custom_redact_patterns
        for pattern in all_patterns:
            text = pattern.sub("[REDACTED]", text)
        return text

    # ------------------------------------------------------------------
    # Timeout
    # ------------------------------------------------------------------

    @property
    def command_timeout(self) -> int:
        return self.user.timeout_seconds
