"""
config.py — Load and validate infra.yaml using Pydantic.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, field_validator, model_validator


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------

class ServerConfig(BaseModel):
    host: str
    port: int = 22
    user: str
    auth: Literal["key"] = "key"
    key_path: str = "~/.ssh/id_rsa"
    tags: list[str] = []
    description: str = ""
    risk_level: Literal["low", "medium", "high"] = "medium"

    @field_validator("key_path")
    @classmethod
    def expand_key_path(cls, v: str) -> str:
        return str(Path(v).expanduser())


class ProxmoxConfig(BaseModel):
    api_url: str
    token_id: str
    token_secret: str
    verify_ssl: bool = False
    node: str = "pve"

    @field_validator("token_secret")
    @classmethod
    def resolve_env(cls, v: str) -> str:
        """Resolve ${ENV_VAR} placeholders from environment."""
        match = re.fullmatch(r"\$\{([^}]+)\}", v.strip())
        if match:
            env_val = os.getenv(match.group(1))
            if not env_val:
                raise ValueError(
                    f"Environment variable '{match.group(1)}' is not set. "
                    "Please export it before running proxmox-mcp."
                )
            return env_val
        return v


class MCPSettings(BaseModel):
    require_confirmation: bool = True
    confirmation_threshold: Literal["low", "medium", "high"] = "medium"


class InfraConfig(BaseModel):
    mcp: MCPSettings = MCPSettings()
    servers: dict[str, ServerConfig] = {}
    proxmox: ProxmoxConfig

    @model_validator(mode="after")
    def at_least_one_server(self) -> "InfraConfig":
        if not self.servers:
            raise ValueError("At least one server must be defined under 'servers:'.")
        return self

    def servers_by_tag(self, tag: str) -> dict[str, ServerConfig]:
        return {k: v for k, v in self.servers.items() if tag in v.tags}


# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------

def load_config(path: str | Path) -> InfraConfig:
    """Load and validate the infra YAML file."""
    config_path = Path(path).expanduser().resolve()
    if not config_path.exists():
        raise FileNotFoundError(
            f"Config file not found: {config_path}\n"
            "Copy config/infra.example.yaml to infra.yaml and fill in your values."
        )
    with config_path.open() as f:
        raw = yaml.safe_load(f)
    return InfraConfig(**raw)
