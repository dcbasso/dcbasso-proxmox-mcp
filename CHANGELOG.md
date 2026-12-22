# Changelog

All notable changes to proxmox-mcp are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

---

## [1.1.0] - 2026-12-22

### Added
- **HTTP/SSE transport** — `--transport sse`, `--host` and `--port` flags for remote access (e.g. claude.ai); stdio remains the default
- **Bearer token auth** (`auth.py`) — when `MCP_AUTH_TOKEN` is set, every SSE request must present it; token is compared in constant time
- **LXC deployment** (`deploy/LXC.md`, recommended) — dedicated unprivileged LXC with a hardened systemd unit, a service-only SSH key and an env file
- **Docker deployment** (`deploy/DOCKER.md`) — Dockerfile, example compose file and `.env.example`; audit log persisted in `deploy/logs/`
- `deploy/README.md` — compares the deploy options (guides in Portuguese)
- `scripts/check_sse.py` — smoke test for a remote SSE server (read-only calls)
- `http:` section in `config/infra.example.yaml`
- SETUP.md: remote access guide (Nginx Proxy Manager, claude.ai, systemd)
- README: usage for SSE transport and Docker
- **Pre-commit hook** (`.githooks/pre-commit`) — blocks local environment files, private keys, real tokens and private patterns from `.git/info/sensitive-patterns`

### Changed
- `.gitignore` now also covers non-example deploy YAMLs, certificates, keys and `*.local*` files
- Pin `mcp<2`: mcp 2.x renamed `FastMCP` and breaks the server

### Fixed
- Docker image failed to build (missing `README.md`/`LICENSE`); added `.dockerignore`
- Docker healthcheck treated the expected 401 as unhealthy when auth is enabled

### Known limitations
- claude.ai custom connectors cannot use the static Bearer token (they support only no auth or OAuth). Use Claude Code with `--header`. OAuth support is planned for 1.2.0.
- Docs no longer claim claude.ai has a Bearer token field.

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
