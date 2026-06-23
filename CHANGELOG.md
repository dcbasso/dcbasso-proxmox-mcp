# Changelog

All notable changes to proxmox-mcp are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

---

## [1.0.1] - 2024-04-29

### Added
- **Guardrail engine** (`guardrails.py`) — two-layer safety system
  - Layer 1 (built-in): hard rules, always enforced, cannot be disabled
  - Layer 2 (user): extensible via `guardrails.yaml`
- **Built-in guardrails** (always active):
  - Hard blacklist: `rm -rf /`, `mkfs`, `dd if=`, fork bomb, `shred`, `wipefs`, `fdisk`, `parted`
  - Pipe-to-shell blocking: `curl|bash`, `wget|sh`, etc.
  - Environment dump blocking: `env`, `printenv`, `set`, `export`
  - Credential file protection: `/etc/shadow`, `*.pem`, `*.key`, `id_rsa`, `.env`, `secrets.yaml`
  - Output redaction: passwords, tokens, API keys, private key blocks
- **User-configurable guardrails** (`guardrails.yaml`):
  - Custom blacklist patterns (per project)
  - Per-server command whitelist
  - Per-server allowed directory restrictions
  - Custom file block patterns
  - Custom output redaction regex patterns
  - Configurable command execution timeout
  - Rate limiting (optional): restarts/hour, updates/day, ssh executions/minute
  - Maintenance window (optional): restrict destructive actions to time windows
- **Audit logger** (`audit.py`) — append-only JSON-lines log
  - Records every action, confirmation, block, and guardrail trigger
  - Sanitises sensitive keys from logged args automatically
  - Configurable via `guardrails.yaml` (log file path, output logging, block logging)
- `--guardrails` CLI flag to specify `guardrails.yaml` path
- `guardrails.example.yaml` template with full documentation

### Changed
- `server.py` now wires `GuardrailEngine` and `AuditLogger` into all tools
- `ssh_tools.py` and `proxmox_tools.py` updated to pass through guardrail + audit
- `ssh_execute` now respects `timeout_seconds` from guardrails config
- All tool output is redacted before being returned to the model

### Security
- Guardrail checks run **before** confirmation prompts and **before** execution
- Output redaction runs **after** execution, before returning to the model
- Audit log sanitises sensitive argument keys automatically

---

## [1.0.0] - 2024-04-28

### Added
- Initial release
- MCP server for Proxmox VE (REST API) and SSH management
- Multi-agent architecture: Claude (Agent 1) + ConfirmationAgent (Agent 2)
- Tools: `proxmox_node_status`, `proxmox_disk_status`, `proxmox_list_vms`,
  `proxmox_task_history`, `proxmox_rrd_data`, `proxmox_check_updates`,
  `proxmox_apply_updates`, `proxmox_vm_action`
- Tools: `ssh_execute`, `ssh_read_file`, `ssh_list_servers`
- Risk classification with confirmation prompts
- `infra.yaml` configuration with Pydantic validation
- Support for `${ENV_VAR}` in config values
- Key-based SSH authentication only
- Bilingual documentation (English + Portuguese)
