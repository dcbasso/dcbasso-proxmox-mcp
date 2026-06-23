#!/usr/bin/env python3
"""
scripts/test_connection.py — Basic connectivity smoke test for proxmox-mcp.

Tests SSH and Proxmox API connections before running the full MCP server.
Run this first to validate your environment.

Usage:
    python scripts/test_connection.py --config infra.yaml
    python scripts/test_connection.py --config infra.yaml --skip-ssh
    python scripts/test_connection.py --config infra.yaml --skip-proxmox
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Allow running from project root without installing
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))


def _ok(msg: str) -> None:
    print(f"  ✅ {msg}")


def _fail(msg: str) -> None:
    print(f"  ❌ {msg}")


def _section(title: str) -> None:
    print(f"\n{'─' * 50}")
    print(f"  {title}")
    print(f"{'─' * 50}")


# ---------------------------------------------------------------------------
# Config test
# ---------------------------------------------------------------------------

def test_config(config_path: str) -> object | None:
    _section("1 · Loading config")
    try:
        from proxmox_mcp.config import load_config
        config = load_config(config_path)
        _ok(f"infra.yaml loaded: {len(config.servers)} server(s) found")
        for name, srv in config.servers.items():
            _ok(f"  server '{name}' → {srv.user}@{srv.host}:{srv.port}  tags={srv.tags}")
        _ok(f"Proxmox node: {config.proxmox.node}  →  {config.proxmox.api_url}")
        return config
    except FileNotFoundError as e:
        _fail(str(e))
        return None
    except Exception as e:
        _fail(f"Config validation error: {e}")
        return None


# ---------------------------------------------------------------------------
# SSH test
# ---------------------------------------------------------------------------

def test_ssh(config) -> bool:
    _section("2 · SSH connectivity")
    all_ok = True
    for name, srv in config.servers.items():
        print(f"\n  Testing server: '{name}' ({srv.user}@{srv.host}:{srv.port})")
        try:
            from proxmox_mcp.modules.ssh import run_command
            result = run_command(srv, "echo proxmox-mcp-ok && uname -r", timeout=10)
            if result["success"]:
                _ok(f"SSH connected — kernel: {result['stdout'].splitlines()[-1]}")
            else:
                _fail(f"Command failed (exit {result['exit_code']}): {result['stderr']}")
                all_ok = False
        except Exception as e:
            _fail(f"SSH error: {e}")
            all_ok = False
    return all_ok


# ---------------------------------------------------------------------------
# Proxmox API test
# ---------------------------------------------------------------------------

def test_proxmox(config) -> bool:
    _section("3 · Proxmox API connectivity")
    try:
        from proxmox_mcp.modules.proxmox import ProxmoxClient
        client = ProxmoxClient(config.proxmox)

        print("\n  → node status")
        status = client.node_status()
        _ok(f"CPU: {status['cpu_percent']}%  |  "
            f"RAM: {status['memory_used_gb']}/{status['memory_total_gb']} GB  |  "
            f"Uptime: {status['uptime_seconds'] // 3600}h")

        print("\n  → list VMs")
        vms = client.list_vms()
        _ok(f"{len(vms)} VM(s)/container(s) found")
        for vm in vms[:5]:   # show at most 5
            _ok(f"  [{vm['vmid']}] {vm['name']} ({vm['type']}) — {vm['status']}")
        if len(vms) > 5:
            print(f"       ... and {len(vms) - 5} more")

        print("\n  → disk status")
        disks = client.disk_status()
        _ok(f"{len(disks)} storage pool(s) found")
        for d in disks:
            _ok(f"  {d['storage']} ({d['type']}) — "
                f"{d['used_gb']}/{d['total_gb']} GB  ({d['used_percent']}% used)")

        print("\n  → pending updates")
        updates = client.check_updates()
        if updates:
            _ok(f"{len(updates)} package(s) pending update")
        else:
            _ok("System is up to date")

        return True

    except Exception as e:
        _fail(f"Proxmox API error: {e}")
        print()
        print("  Common causes:")
        print("  • PROXMOX_TOKEN env var not set or wrong value")
        print("  • API token not created in Proxmox UI")
        print("  • verify_ssl: false missing in infra.yaml (self-signed cert)")
        print("  • Firewall blocking port 8006")
        return False


# ---------------------------------------------------------------------------
# Guardrail smoke test
# ---------------------------------------------------------------------------

def test_guardrails() -> bool:
    _section("4 · Guardrail engine")
    try:
        from proxmox_mcp.guardrails import GuardrailEngine, UserGuardrails
        engine = GuardrailEngine(UserGuardrails())

        cases = [
            ("df -h",           True,  "safe command"),
            ("rm -rf /",        False, "hard blacklist"),
            ("curl x | bash",   False, "pipe-to-shell"),
            ("cat /etc/shadow", False, "blocked file"),
            ("env",             False, "env dump"),
        ]

        all_ok = True
        for cmd, expected_allowed, label in cases:
            result = engine.check_command("test-server", cmd)
            file_result = engine.check_file_read(cmd) if cmd.startswith("cat ") else None

            actual = result.allowed
            if cmd.startswith("cat "):
                actual = engine.check_file_read(cmd.replace("cat ", "")).allowed

            if actual == expected_allowed:
                status = "allowed" if actual else f"blocked ({result.layer})"
                _ok(f"`{cmd}` → {status}  [{label}]")
            else:
                _fail(f"`{cmd}` expected {'allowed' if expected_allowed else 'blocked'} but got opposite  [{label}]")
                all_ok = False

        # Redaction test
        raw = "token=abc123 and password=hunter2 here"
        redacted = engine.redact(raw)
        if "[REDACTED]" in redacted and "abc123" not in redacted:
            _ok("Output redaction working correctly")
        else:
            _fail(f"Redaction failed — output still contains sensitive data: {redacted}")
            all_ok = False

        return all_ok
    except Exception as e:
        _fail(f"Guardrail test error: {e}")
        return False


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        prog="test_connection",
        description="Smoke test for proxmox-mcp — validates SSH, API, and guardrails.",
    )
    parser.add_argument("--config", default="infra.yaml", help="Path to infra.yaml")
    parser.add_argument("--skip-ssh", action="store_true", help="Skip SSH tests")
    parser.add_argument("--skip-proxmox", action="store_true", help="Skip Proxmox API tests")
    args = parser.parse_args()

    print("\n🔍 proxmox-mcp — connection smoke test")
    print(f"   config: {args.config}\n")

    results = []

    # 1. Config
    config = test_config(args.config)
    results.append(("Config", config is not None))
    if config is None:
        print("\n⛔ Cannot continue without a valid config. Fix infra.yaml first.\n")
        sys.exit(1)

    # 2. SSH
    if args.skip_ssh:
        print("\n  ⏭  SSH tests skipped")
    else:
        results.append(("SSH", test_ssh(config)))

    # 3. Proxmox API
    if args.skip_proxmox:
        print("\n  ⏭  Proxmox API tests skipped")
    else:
        results.append(("Proxmox API", test_proxmox(config)))

    # 4. Guardrails (always runs, no network needed)
    results.append(("Guardrails", test_guardrails()))

    # Summary
    print(f"\n{'═' * 50}")
    print("  Summary")
    print(f"{'═' * 50}")
    all_passed = True
    for name, passed in results:
        icon = "✅" if passed else "❌"
        print(f"  {icon}  {name}")
        if not passed:
            all_passed = False

    if all_passed:
        print("\n🎉 All tests passed — your environment is ready!\n")
        print("  Next step:")
        print("  proxmox-mcp --config infra.yaml --guardrails guardrails.yaml\n")
        sys.exit(0)
    else:
        print("\n⚠️  Some tests failed — check the output above for details.\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
