# proxmox-mcp

> Multi-agent MCP server for Proxmox and SSH infrastructure management — powered by AI.

[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](https://python.org)
[![MCP](https://img.shields.io/badge/MCP-1.0%2B-green)](https://modelcontextprotocol.io)
[![Version](https://img.shields.io/badge/version-1.0.1-orange)](CHANGELOG.md)
[![License](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

---

## Overview

`proxmox-mcp` is an open-source **MCP (Model Context Protocol) server** that lets AI assistants like Claude manage your Proxmox infrastructure and remote servers via SSH using natural language.

Instead of running commands manually, you simply ask:

```
"What is the current CPU usage on the production server?"
"Are there any VMs consuming too much memory?"
"Check pending updates and apply them."
"Stop VM 101."
```

---

## Multi-agent architecture

```
┌──────────────────────────────────────────────┐
│             Claude  (Agent 1)                │
│   Understands intent, plans, calls tools     │
└──────────────────────┬───────────────────────┘
                       │ tool call
┌──────────────────────▼───────────────────────┐
│         GuardrailEngine  (v1.0.1)            │
│   Hard + soft rules checked before anything  │
└──────────────────────┬───────────────────────┘
                       │ allowed
┌──────────────────────▼───────────────────────┐
│        ConfirmationAgent  (Agent 2)          │
│   Classifies risk, prompts user if needed    │
└──────────────┬───────────────────────────────┘
               │ approved
     ┌─────────┴──────────┐
     ▼                    ▼
Proxmox REST API      SSH (Paramiko)
     │                    │
     └─────────┬──────────┘
               ▼
         AuditLogger
   (append-only JSON-lines)
```

Every request flows through guardrails first, then confirmation, then execution — and every outcome is logged.

---

## Features

| Category | Details |
|---|---|
| **Node monitoring** | CPU, memory, uptime, RRD historical data |
| **Storage** | Disk usage per storage pool |
| **VMs & containers** | List, start, stop, restart, shutdown (QEMU + LXC) |
| **Updates** | Check pending packages, apply updates |
| **SSH** | Execute commands, read files on any configured server |
| **Guardrails** | Two-layer safety engine: hard (immutable) + soft (configurable) |
| **Audit log** | Append-only JSON-lines log of every action and block |
| **Confirmation flow** | AI-powered risk classification with user confirmation gate |

---

## Requirements

- Python 3.11+
- Proxmox VE 7+ with API token
- SSH key-based access (no password auth)
- Claude Desktop or any MCP-compatible client

---

## Installation

```bash
pip install proxmox-mcp
```

From source:

```bash
git clone https://github.com/your-org/proxmox-mcp
cd proxmox-mcp
pip install -e .
```

---

## Configuration

### 1. Infrastructure config

```bash
cp config/infra.example.yaml infra.yaml
```

```yaml
# infra.yaml
mcp:
  require_confirmation: true
  confirmation_threshold: medium   # low | medium | high

servers:
  proxmox-main:
    host: 192.168.1.10
    port: 22
    user: root
    auth: key
    key_path: ~/.ssh/id_rsa
    tags: [proxmox, production]
    description: "Main Proxmox server"
    risk_level: high

proxmox:
  api_url: https://192.168.1.10:8006
  token_id: claude@pam!mcp
  token_secret: "${PROXMOX_TOKEN}"   # env var or plain value
  verify_ssl: false
  node: pve
```

### 2. Guardrails config (optional)

```bash
cp config/guardrails.example.yaml guardrails.yaml
```

Without this file, built-in guardrails are still fully active. The file is only needed to extend or adjust the soft rules. See [Guardrails](#guardrails) for details.

### 3. Proxmox API token

In the Proxmox UI: **Datacenter → Permissions → API Tokens → Add**

- User: `claude@pam`
- Token ID: `mcp`
- Uncheck "Privilege Separation" for full access

```bash
export PROXMOX_TOKEN="your-token-secret"
```

### 4. Claude Desktop

Edit `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS):

```json
{
  "mcpServers": {
    "proxmox": {
      "command": "proxmox-mcp",
      "args": [
        "--config", "/absolute/path/to/infra.yaml",
        "--guardrails", "/absolute/path/to/guardrails.yaml"
      ],
      "env": {
        "PROXMOX_TOKEN": "your-token-secret"
      }
    }
  }
}
```

---

## Guardrails

The guardrail engine runs in two independent layers before any action is executed.

### Layer 1 — Hard rules (always enforced, cannot be disabled)

These rules protect against catastrophic or irreversible actions. They cannot be turned off by any configuration.

| Rule | What it blocks |
|---|---|
| Command blacklist | `rm -rf /`, `mkfs`, `dd if=`, fork bomb, `shred`, `wipefs`, `fdisk`, `parted` |
| Pipe-to-shell | `curl\|bash`, `wget\|sh`, and similar supply chain attack vectors |
| Credential files | `/etc/shadow`, `*.pem`, `*.key`, `id_rsa`, `id_ed25519`, `.env`, `secrets.yaml` |
| Output redaction | Passwords, tokens, API keys, private key blocks are redacted before reaching the model |

### Layer 2 — Soft rules (user-configurable via `guardrails.yaml`)

These rules are active by default but can be adjusted per project.

| Rule | Default | Configurable |
|---|---|---|
| Environment dump blocking (`env`, `printenv`) | ✅ on | Toggle on/off |
| Per-server command whitelist | off | Add allowed prefixes per server |
| Per-server directory restrictions | off | Add allowed paths per server |
| Custom blacklist patterns | empty | Add any patterns |
| Custom file block patterns | empty | Add any glob patterns |
| Custom output redaction patterns | empty | Add any regex patterns |
| Command timeout | 30s | Any value in seconds |
| Rate limiting | off | Enable with limits per action type |
| Maintenance window | off | Restrict destructive actions to time ranges |
| Audit log | ✅ on | Toggle, change path, control verbosity |

### Execution order

```
Request → Layer 1 (hard) → Layer 2 (soft) → Confirmation → Execute → Redact output → Audit
```

A request blocked at Layer 1 never reaches confirmation or execution.

---

## Confirmation flow

For risky actions, the ConfirmationAgent always prompts before executing:

```
==================================================
⚠️  Confirmation Required
==================================================
Action:      Apply all pending apt updates on the Proxmox node.
Risk level:  🔴 HIGH
Reversible:  No ⚠️
Reason:      Action 'proxmox_apply_updates' is classified as high risk.
==================================================
Do you want to proceed? Reply yes to confirm or no to cancel.
```

| Risk level | Examples | Confirmation |
|---|---|---|
| `none` | Read status, list VMs | Never |
| `low` | Start a VM | Only if threshold = `low` |
| `medium` | Stop/shutdown a VM | If threshold ≤ `medium` |
| `high` | Apply updates, restart VM | Always |

---

## Audit log

Every action is recorded as a JSON line in the configured log file:

```jsonl
{"timestamp": "2024-04-29T14:32:01Z", "event": "action", "tool": "proxmox_node_status", "status": "success"}
{"timestamp": "2024-04-29T14:35:22Z", "event": "confirmation_requested", "tool": "proxmox_apply_updates", "risk_level": "high"}
{"timestamp": "2024-04-29T14:35:30Z", "event": "confirmation_result", "tool": "proxmox_apply_updates", "approved": true}
{"timestamp": "2024-04-29T14:40:11Z", "event": "blocked", "tool": "ssh_execute", "reason": "Command matches built-in blacklist pattern: 'rm -rf /'", "guardrail_layer": "builtin"}
```

Sensitive argument values are automatically sanitised before being written.

---

## CLI usage

```bash
# Minimal (built-in guardrails only)
proxmox-mcp --config infra.yaml

# With custom guardrails
proxmox-mcp --config infra.yaml --guardrails guardrails.yaml
```

---

## Project structure

```
proxmox-mcp/
├── CHANGELOG.md
├── LICENSE
├── README.md
├── CLAUDE.md                         # AI assistant context for contributors
├── pyproject.toml
├── config/
│   ├── infra.example.yaml            # Infrastructure config template
│   └── guardrails.example.yaml       # Guardrails config template
├── docs/
│   └── README.pt-BR.md               # Portuguese documentation
└── src/proxmox_mcp/
    ├── server.py                     # MCP server entrypoint
    ├── config.py                     # Config loader (Pydantic)
    ├── agent.py                      # Confirmation agent (Agent 2)
    ├── guardrails.py                 # Two-layer guardrail engine
    ├── audit.py                      # Append-only audit logger
    ├── modules/
    │   ├── ssh.py                    # SSH client (Paramiko)
    │   └── proxmox.py                # Proxmox REST API client
    └── tools/
        ├── ssh_tools.py              # MCP SSH tool definitions
        └── proxmox_tools.py          # MCP Proxmox tool definitions
```

---

## Contributing

Contributions are welcome. Please open an issue before submitting a PR.

1. Fork the repo
2. Create a branch: `git checkout -b feat/your-feature`
3. Install dev dependencies: `pip install -e ".[dev]"`
4. Run tests: `pytest`
5. Submit a PR

See [CLAUDE.md](CLAUDE.md) for architecture details and contribution guidelines written for AI-assisted development.

---

## Changelog

See [CHANGELOG.md](CHANGELOG.md) for the full version history.

---

## License

MIT — see [LICENSE](LICENSE).
