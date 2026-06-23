# Setup Guide — proxmox-mcp

Step-by-step instructions to install, configure, and run a basic connectivity test.

---

## Prerequisites

Before starting, make sure you have:

- Python 3.11 or newer
- SSH key already configured for your server (`~/.ssh/id_rsa` or equivalent)
- Access to your Proxmox UI to create an API token
- Claude Desktop installed (for the final step)

Check your Python version:

```bash
python3 --version
# Expected: Python 3.11.x or higher
```

---

## Step 1 — Install

### Option A: from PyPI (recommended)

```bash
pip install proxmox-mcp
```

### Option B: from source

```bash
git clone https://github.com/your-org/proxmox-mcp
cd proxmox-mcp
pip install -e .
```

Verify the install:

```bash
proxmox-mcp --help
# Expected: usage: proxmox-mcp [--config ...] [--guardrails ...]
```

---

## Step 2 — Create the config files

```bash
cp config/infra.example.yaml infra.yaml
cp config/guardrails.example.yaml guardrails.yaml
```

### Edit `infra.yaml`

Open `infra.yaml` and fill in your values:

```yaml
mcp:
  require_confirmation: true
  confirmation_threshold: medium

servers:
  proxmox-main:                      # ← any name you want
    host: 192.168.1.10               # ← your Proxmox IP
    port: 22
    user: root                       # ← SSH user
    auth: key
    key_path: ~/.ssh/id_rsa          # ← path to your private key
    tags: [proxmox, production]
    description: "Main Proxmox server"
    risk_level: high

proxmox:
  api_url: https://192.168.1.10:8006 # ← your Proxmox IP again
  token_id: claude@pam!mcp           # ← set in step 3
  token_secret: "${PROXMOX_TOKEN}"   # ← leave as-is (uses env var)
  verify_ssl: false                  # ← keep false for self-signed certs
  node: pve                          # ← your Proxmox node name
```

> **Finding your node name:** In the Proxmox UI, it appears in the left sidebar under "Datacenter". Usually `pve` by default.

### Edit `guardrails.yaml`

The defaults are safe for a first run. You don't need to change anything yet.

---

## Step 3 — Create a Proxmox user and API token

### 3a — Create the user (via SSH on the Proxmox server)

```bash
# Create the user in Proxmox's internal database
pveum user add agent@pam --firstname "Claude" --lastname "Agent"

# Grant Administrator role at the root path
pveum aclmod / -user agent@pam -role Administrator
```

> You can use `root@pam` directly and skip this step, but a dedicated user is safer.

### 3b — Create the API token

In the Proxmox web UI:

1. Go to **Datacenter → Permissions → API Tokens**
2. Click **Add**
3. Fill in:
   - **User:** `agent@pam`
   - **Token ID:** `mcp-token` (only the name — no `@pam!` prefix)
   - **Privilege Separation:** leave **unchecked** for the token to inherit user permissions
4. Click **Add** and **copy the token secret** — it is shown only once

> **Token ID format:** The field accepts only the short name (e.g. `mcp-token`).
> Proxmox builds the full ID (`agent@pam!mcp-token`) automatically.

### 3c — If you created the token with Privilege Separation enabled

If you checked **Privilege Separation**, the token does not inherit user permissions.
You must grant permissions directly to the token:

```bash
pveum aclmod / -token 'agent@pam!mcp-token' -role Administrator
```

Verify the token has the expected permissions:

```bash
# List tokens for the user
pveum user token list agent@pam

# Check token-specific permissions (must not be empty)
pveum user token permissions agent@pam mcp-token
```

### 3d — Set the token in your config

In `infra.yaml`, set:

```yaml
proxmox:
  token_id: agent@pam!mcp-token
  token_secret: "paste-your-uuid-secret-here"
```

Or use an environment variable:

```bash
export PROXMOX_TOKEN="paste-your-uuid-secret-here"
```

And in `infra.yaml`:

```yaml
proxmox:
  token_id: agent@pam!mcp-token
  token_secret: "${PROXMOX_TOKEN}"
```

To make the env var permanent:

```bash
echo 'export PROXMOX_TOKEN="paste-your-uuid-secret-here"' >> ~/.zshrc
source ~/.zshrc
```

---

## Step 4 — Test SSH access

Make sure your SSH key works before running the full test:

```bash
ssh -i ~/.ssh/id_rsa root@192.168.1.10 "echo ok"
# Expected: ok
```

If this fails, check that:
- The key path in `infra.yaml` matches the key you actually use
- Your public key is in `/root/.ssh/authorized_keys` on the server
- The server is reachable from your machine

---

## Step 5 — Run the smoke test

```bash
python scripts/test_connection.py --config infra.yaml
```

Expected output:

```
🔍 proxmox-mcp — connection smoke test
   config: infra.yaml

──────────────────────────────────────────────────
  1 · Loading config
──────────────────────────────────────────────────
  ✅ infra.yaml loaded: 1 server(s) found
  ✅   server 'proxmox-main' → root@192.168.1.10:22  tags=['proxmox', 'production']
  ✅ Proxmox node: pve  →  https://192.168.1.10:8006

──────────────────────────────────────────────────
  2 · SSH connectivity
──────────────────────────────────────────────────

  Testing server: 'proxmox-main' (root@192.168.1.10:22)
  ✅ SSH connected — kernel: 6.8.12-1-pve

──────────────────────────────────────────────────
  3 · Proxmox API connectivity
──────────────────────────────────────────────────

  → node status
  ✅ CPU: 12.4%  |  RAM: 18.2/62.7 GB  |  Uptime: 142h

  → list VMs
  ✅ 5 VM(s)/container(s) found
  ✅   [100] ubuntu-01 (qemu) — running
  ✅   [101] nginx (lxc) — running

  → disk status
  ✅ 2 storage pool(s) found
  ✅   local (dir) — 18.4/99.0 GB  (18.59% used)
  ✅   local-zfs (zfspool) — 312.0/1800.0 GB  (17.33% used)

  → pending updates
  ✅ 3 package(s) pending update

──────────────────────────────────────────────────
  4 · Guardrail engine
──────────────────────────────────────────────────
  ✅ `df -h` → allowed  [safe command]
  ✅ `rm -rf /` → blocked (builtin)  [hard blacklist]
  ✅ `curl x | bash` → blocked (builtin)  [pipe-to-shell]
  ✅ `cat /etc/shadow` → blocked (builtin)  [blocked file]
  ✅ `env` → blocked (builtin)  [env dump]
  ✅ Output redaction working correctly

══════════════════════════════════════════════════
  Summary
══════════════════════════════════════════════════
  ✅  Config
  ✅  SSH
  ✅  Proxmox API
  ✅  Guardrails

🎉 All tests passed — your environment is ready!

  Next step:
  proxmox-mcp --config infra.yaml --guardrails guardrails.yaml
```

### Partial tests (if you want to skip something)

```bash
# Skip SSH (useful if testing API only)
python scripts/test_connection.py --config infra.yaml --skip-ssh

# Skip Proxmox API (useful if testing SSH only)
python scripts/test_connection.py --config infra.yaml --skip-proxmox
```

---

## Step 6 — Run the MCP server

```bash
proxmox-mcp --config infra.yaml --guardrails guardrails.yaml
```

The server starts and waits for connections via stdio. You won't see much output here — that's normal. Connect via Claude Desktop in the next step.

---

## Step 7 — Connect Claude Desktop

Edit the Claude Desktop config file:

**macOS:**
```bash
nano ~/Library/Application\ Support/Claude/claude_desktop_config.json
```

**Linux:**
```bash
nano ~/.config/Claude/claude_desktop_config.json
```

**Windows:**
```
%APPDATA%\Claude\claude_desktop_config.json
```

Add the proxmox-mcp server:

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
        "PROXMOX_TOKEN": "your-token-secret-here"
      }
    }
  }
}
```

> Use **absolute paths** — relative paths do not work in Claude Desktop.

Restart Claude Desktop, then look for the 🔌 icon in the chat input. If it shows `proxmox`, the connection is active.

---

## Step 8 — First conversation

Try these prompts to verify everything is working:

```
What is the current CPU and memory usage on my Proxmox server?
```

```
List all VMs and containers running right now.
```

```
Are there any pending updates on the server?
```

---

## Troubleshooting

### `PROXMOX_TOKEN` not found

```
ValueError: Environment variable 'PROXMOX_TOKEN' is not set.
```

Run `export PROXMOX_TOKEN="your-secret"` and try again. In Claude Desktop, set it in the `env` block of the config.

### 403 Permission check failed

```
Client error '403 Permission check failed (/nodes/..., Sys.Audit)'
```

Two possible causes:

1. **User has no permissions** — grant them:
   ```bash
   pveum aclmod / -user agent@pam -role Administrator
   ```

2. **Token was created with Privilege Separation enabled** — the token needs its own ACL:
   ```bash
   pveum aclmod / -token 'agent@pam!mcp-token' -role Administrator
   ```

Verify current permissions:
```bash
pveum user permissions agent@pam
```

### SSL certificate error

```
httpx.ConnectError: ... certificate verify failed
```

Set `verify_ssl: false` in `infra.yaml` under the `proxmox:` section.

### SSH connection refused

```
paramiko.ssh_exception.NoValidConnectionsError
```

Check that the host and port in `infra.yaml` are correct and that the server is reachable:

```bash
ping 192.168.1.10
nc -zv 192.168.1.10 22
```

### Permission denied (SSH)

```
paramiko.ssh_exception.AuthenticationException
```

Verify the key path in `infra.yaml` and that the public key is authorised on the server:

```bash
ssh-copy-id -i ~/.ssh/id_rsa.pub root@192.168.1.10
```

### MCP server not showing in Claude Desktop

- Make sure you restarted Claude Desktop after editing the config
- Check that the paths in the config are absolute, not relative
- Run `proxmox-mcp --config infra.yaml` manually to see if it errors out

---

## Next steps

- Review `guardrails.yaml` and add custom rules for your environment
- Add more servers under the `servers:` section in `infra.yaml`
- Check `logs/audit.log` to see what actions have been executed
