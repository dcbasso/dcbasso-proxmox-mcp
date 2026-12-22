# CLAUDE.md — proxmox-mcp

This file provides context for AI assistants (Claude and others) working on this codebase.
Read this before making any changes to the project.

---

## What this project is

`proxmox-mcp` is a **multi-agent MCP (Model Context Protocol) server** that allows AI assistants to manage Proxmox VE infrastructure and remote servers via SSH using natural language.

It is designed to be open-source, safe by default, and extensible by developers.

---

## Architecture

The system has two agents and two safety layers:

```
User prompt
    │
    ▼
Agent 1 — Claude (the MCP host)
    Understands intent, selects and calls tools.
    │
    ▼
GuardrailEngine  (src/proxmox_mcp/guardrails.py)
    Layer 1: hard rules — immutable, always enforced
    Layer 2: soft rules — user-configurable via guardrails.yaml
    If blocked → return error, write audit log, stop here.
    │
    ▼
Agent 2 — ConfirmationAgent  (src/proxmox_mcp/agent.py)
    Classifies action risk (none / low / medium / high).
    If risk ≥ threshold → return confirmation prompt, stop here.
    If user confirms → proceed.
    │
    ▼
Execution
    modules/proxmox.py → Proxmox REST API
    modules/ssh.py     → SSH via Paramiko
    │
    ▼
Output redaction  (guardrails.redact())
    All output is redacted before being returned to the model.
    │
    ▼
AuditLogger  (src/proxmox_mcp/audit.py)
    Append-only JSON-lines log of every event.
```

**The order is critical.** Guardrails always run before confirmation, and confirmation always runs before execution. Never change this order.

---

## File responsibilities

| File | Responsibility |
|---|---|
| `server.py` | Wires everything together. Entrypoint for the MCP server. |
| `config.py` | Loads and validates `infra.yaml` using Pydantic. |
| `agent.py` | ConfirmationAgent — risk classification and prompt generation. |
| `guardrails.py` | GuardrailEngine — two-layer safety enforcement and output redaction. |
| `audit.py` | AuditLogger — append-only structured event log. |
| `auth.py` | Static Bearer token middleware for HTTP transports (no OAuth). |
| `oauth.py` | Single-owner OAuth 2.1 provider (claude.ai): owner login with password + TOTP, token store. Security-critical. |
| `modules/proxmox.py` | Proxmox REST API client (read + write operations). |
| `modules/ssh.py` | SSH client using Paramiko (key-based auth only). |
| `tools/proxmox_tools.py` | MCP tool definitions for Proxmox operations. |
| `tools/ssh_tools.py` | MCP tool definitions for SSH operations. |

---

## Guardrail rules — what is hard vs soft

### Hard rules (Layer 1) — never touch these

These are defined as constants in `guardrails.py` and cannot be disabled by any config:

- `_BUILTIN_BLACKLIST` — catastrophic shell commands
- `_BUILTIN_PIPE_TO_SHELL` — supply chain attack vectors
- `_BUILTIN_BLOCKED_FILES` — credential and private key files
- `_BUILTIN_REDACT_PATTERNS` — token/password patterns in output

**Do not move any of these to the user-configurable layer.**
**Do not add a config flag to disable them.**
If you believe a hard rule is wrong, open an issue and discuss first.

### Soft rules (Layer 2) — user-configurable

Defined in `UserGuardrails` dataclass and loaded from `guardrails.yaml`:

- `block_env_dump` — toggleable
- `custom_blacklist` — additive only (cannot remove built-in entries)
- `whitelist_per_server` — per-server command allowlist
- `allowed_directories_per_server` — per-server path restriction
- `custom_blocked_files` — additive
- `custom_redact_patterns` — additive
- `timeout_seconds` — adjustable
- `rate_limiting` — optional, off by default
- `audit` — configurable path and verbosity

---

## Adding a new tool

1. Add the API/SSH call in `modules/proxmox.py` or `modules/ssh.py`.
2. Register the MCP tool in `tools/proxmox_tools.py` or `tools/ssh_tools.py`.
3. Assign a risk level in `agent.py → TOOL_RISK`.
4. If the tool is write/destructive: add `confirmed: bool = False` parameter and wire the confirmation flow.
5. Call `audit.log_action()` on success and `audit.log_blocked()` on guardrail block.
6. All output must pass through `guardrails.redact()` before being returned.

### Tool template

```python
@server.tool()
def my_new_tool(param: str, confirmed: bool = False) -> list[TextContent]:
    """
    One-line description of what this tool does.

    Args:
        param:     Description of the parameter.
        confirmed: Must be True for destructive actions.
    """
    args = {"param": param}

    # 1. Guardrail check (if applicable)
    gr = guardrails.check_command(server_name, param)
    if not gr.allowed:
        audit.log_blocked("my_new_tool", args, gr.reason, gr.layer)
        return [TextContent(type="text", text=f"🚫 Blocked: {gr.reason}")]

    # 2. Confirmation gate (if risk >= threshold)
    req = agent.analyse("my_new_tool", args)
    if agent.needs_confirmation(req) and not confirmed:
        audit.log_confirmation_requested("my_new_tool", args, req.risk)
        return [TextContent(type="text", text=agent.format_prompt(req))]

    if confirmed:
        audit.log_confirmation_result("my_new_tool", approved=True)

    # 3. Execute
    result = do_the_thing(param)

    # 4. Redact and audit
    safe_result = guardrails.redact(str(result))
    audit.log_action("my_new_tool", args, "success")
    return [TextContent(type="text", text=safe_result)]
```

---

## Config files

| File | Purpose | Committed to repo? |
|---|---|---|
| `config/infra.example.yaml` | Template — safe to commit | ✅ Yes |
| `config/guardrails.example.yaml` | Template — safe to commit | ✅ Yes |
| `infra.yaml` | Actual config with IPs/credentials | ❌ Never (in .gitignore) |
| `guardrails.yaml` | Actual guardrails config | ❌ Never (in .gitignore) |

---

## Versioning

This project uses [Semantic Versioning](https://semver.org):

- `MAJOR.MINOR.PATCH`
- Bump `MINOR` for new features, `PATCH` for fixes and guardrail additions.
- Always update `CHANGELOG.md` and `pyproject.toml` version together.
- Tag releases in git: `git tag v1.0.1`

Current version: **1.2.0**

---

## What to never do

- Never disable or weaken a hard guardrail rule.
- Never return raw output to the model without calling `guardrails.redact()`.
- Never execute a tool action without going through the confirmation flow if it has a risk level ≥ threshold.
- Never log sensitive values — use `AuditLogger._sanitise_args()`.
- Never add password-based SSH authentication. Key-based only.
- Never commit `infra.yaml` or `guardrails.yaml` to version control.
- Never skip writing to the audit log for executed or blocked actions.

---

## Running locally

```bash
pip install -e ".[dev]"
cp config/infra.example.yaml infra.yaml
cp config/guardrails.example.yaml guardrails.yaml
# edit both files

export PROXMOX_TOKEN="your-token"
proxmox-mcp --config infra.yaml --guardrails guardrails.yaml
```

---

## Questions and contributions

Open an issue on GitHub before submitting a PR that touches `guardrails.py` or `agent.py`.
Changes to safety-critical files require extra review.
