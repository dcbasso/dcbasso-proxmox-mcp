# proxmox-mcp

> Multi-agent MCP server for Proxmox and SSH infrastructure management powered by AI.

[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](https://python.org)
[![MCP](https://img.shields.io/badge/MCP-1.0%2B-green)](https://modelcontextprotocol.io)
[![License](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

---

## What is this?

`proxmox-mcp` is an open-source **MCP (Model Context Protocol) server** that lets AI assistants like Claude manage your Proxmox infrastructure and remote servers via SSH — using **natural language**.

### Multi-agent architecture

```
┌─────────────────────────────────────────────┐
│           Claude (Agent 1)                  │
│  Understands user intent, calls tools       │
└───────────────────┬─────────────────────────┘
                    │ tool call
┌───────────────────▼─────────────────────────┐
│        ConfirmationAgent (Agent 2)          │
│  Analyses risk, asks user before acting     │
└───────────────────┬─────────────────────────┘
                    │ approved
        ┌───────────┴───────────┐
        ▼                       ▼
  Proxmox REST API         SSH (Paramiko)
```

Agent 1 (Claude) handles the conversation.  
Agent 2 (built-in) intercepts destructive actions and asks for confirmation.

---

## Features

| Category | Tools |
|---|---|
| **Node monitoring** | CPU, memory, uptime, RRD history |
| **Storage** | Disk usage per storage pool |
| **VMs & containers** | List, start, stop, restart, shutdown |
| **Updates** | Check pending packages, apply updates |
| **SSH** | Execute commands, read files on any server |
| **Safety** | AI-powered risk classification + confirmation gate |

---

## Requirements

- Python 3.11+
- Proxmox VE 7+ with API token
- SSH key-based access to your servers
- Claude Desktop or any MCP-compatible client

---

## Installation

```bash
pip install proxmox-mcp
```

Or from source:

```bash
git clone https://github.com/your-org/proxmox-mcp
cd proxmox-mcp
pip install -e .
```

---

## Configuration

### 1. Create your config file

```bash
cp config/infra.example.yaml infra.yaml
```

Edit `infra.yaml`:

```yaml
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
  token_secret: "${PROXMOX_TOKEN}"
  verify_ssl: false
  node: pve
```

### 2. Create a Proxmox API token

In the Proxmox UI: **Datacenter → Permissions → API Tokens → Add**

- User: `claude@pam`
- Token ID: `mcp`
- Uncheck "Privilege Separation" for full access

Export the secret:

```bash
export PROXMOX_TOKEN="your-token-secret-here"
```

### 3. Add to Claude Desktop

Edit `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS) or the equivalent on your OS:

```json
{
  "mcpServers": {
    "proxmox": {
      "command": "proxmox-mcp",
      "args": ["--config", "/absolute/path/to/infra.yaml"],
      "env": {
        "PROXMOX_TOKEN": "your-token-secret-here"
      }
    }
  }
}
```

---

## Usage examples

Once connected, just talk to Claude naturally:

```
"What is the current CPU usage on the production server?"
"Are there any VMs consuming too much memory?"
"Check if there are pending updates and apply them."
"Show me disk usage across all storage pools."
"What happened on the server in the last hour?"
"Stop VM 101."
```

### Confirmation flow (destructive actions)

For risky actions, the agent will always ask before executing:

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

---

## Risk levels

| Level | Examples | Confirmation |
|---|---|---|
| `none` | Read status, list VMs | Never |
| `low` | Start a VM | Only if threshold = low |
| `medium` | Stop/shutdown a VM | If threshold ≤ medium |
| `high` | Apply updates, restart VM | Always |

Set `confirmation_threshold` in `infra.yaml` to control sensitivity.

---

## Running from command line

```bash
proxmox-mcp --config ./infra.yaml
```

---

## Project structure

```
proxmox-mcp/
├── config/
│   └── infra.example.yaml       # Template config
├── src/proxmox_mcp/
│   ├── server.py                # MCP server entrypoint
│   ├── config.py                # Config loader (Pydantic)
│   ├── agent.py                 # Security/confirmation agent
│   ├── modules/
│   │   ├── ssh.py               # SSH client (Paramiko)
│   │   └── proxmox.py           # Proxmox REST API client
│   └── tools/
│       ├── ssh_tools.py         # MCP SSH tool definitions
│       └── proxmox_tools.py     # MCP Proxmox tool definitions
└── docs/
    ├── README.md                # This file
    └── README.pt-BR.md          # Portuguese version
```

---

## Contributing

Contributions are welcome! Please open an issue before submitting a PR.

1. Fork the repo
2. Create a branch: `git checkout -b feat/your-feature`
3. Install dev dependencies: `pip install -e ".[dev]"`
4. Run tests: `pytest`
5. Submit a PR

---

## License

MIT — see [LICENSE](LICENSE).
