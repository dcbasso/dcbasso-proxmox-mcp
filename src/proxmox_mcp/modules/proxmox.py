"""
modules/proxmox.py — Proxmox REST API client using API token auth.
"""

from __future__ import annotations

import httpx

from proxmox_mcp.config import ProxmoxConfig


class ProxmoxClient:
    """Client for the Proxmox VE REST API."""

    def __init__(self, config: ProxmoxConfig):
        self.config = config
        self.base_url = config.api_url.rstrip("/")
        self._headers = {
            "Authorization": f"PVEAPIToken={config.token_id}={config.token_secret}",
        }

    def _get(self, path: str) -> dict:
        url = f"{self.base_url}/api2/json{path}"
        with httpx.Client(verify=self.config.verify_ssl, timeout=15) as client:
            resp = client.get(url, headers=self._headers)
            resp.raise_for_status()
            return resp.json().get("data", {})

    def _post(self, path: str, data: dict | None = None) -> dict:
        url = f"{self.base_url}/api2/json{path}"
        with httpx.Client(verify=self.config.verify_ssl, timeout=30) as client:
            resp = client.post(url, headers=self._headers, json=data or {})
            resp.raise_for_status()
            return resp.json().get("data", {})

    # ------------------------------------------------------------------
    # Node info
    # ------------------------------------------------------------------

    def node_status(self) -> dict:
        """CPU, memory, uptime for the configured node."""
        raw = self._get(f"/nodes/{self.config.node}/status")
        cpu_pct = round(raw.get("cpu", 0) * 100, 2)
        mem = raw.get("memory", {})
        mem_used_gb = round(mem.get("used", 0) / 1024**3, 2)
        mem_total_gb = round(mem.get("total", 0) / 1024**3, 2)
        return {
            "node": self.config.node,
            "cpu_percent": cpu_pct,
            "memory_used_gb": mem_used_gb,
            "memory_total_gb": mem_total_gb,
            "memory_percent": round(mem_used_gb / mem_total_gb * 100, 2) if mem_total_gb else 0,
            "uptime_seconds": raw.get("uptime", 0),
        }

    def disk_status(self) -> list[dict]:
        """List storage usage for the node."""
        storages = self._get(f"/nodes/{self.config.node}/storage")
        result = []
        for s in storages:
            total = s.get("total", 0)
            used = s.get("used", 0)
            result.append({
                "storage": s.get("storage"),
                "type": s.get("type"),
                "used_gb": round(used / 1024**3, 2),
                "total_gb": round(total / 1024**3, 2),
                "used_percent": round(used / total * 100, 2) if total else 0,
                "active": s.get("active", False),
            })
        return result

    def task_history(self, limit: int = 20) -> list[dict]:
        """Recent task history (logs, updates, backups, etc.)."""
        tasks = self._get(f"/nodes/{self.config.node}/tasks")
        result = []
        for t in tasks[:limit]:
            result.append({
                "id": t.get("upid"),
                "type": t.get("type"),
                "status": t.get("status"),
                "user": t.get("user"),
                "start_time": t.get("starttime"),
                "end_time": t.get("endtime"),
            })
        return result

    def rrd_data(self, timeframe: str = "hour") -> list[dict]:
        """
        Historical CPU/memory usage via Proxmox RRD.
        timeframe: hour | day | week | month | year
        """
        data = self._get(
            f"/nodes/{self.config.node}/rrddata?timeframe={timeframe}&cf=AVERAGE"
        )
        result = []
        for point in data:
            cpu = point.get("cpu")
            mem = point.get("memused")
            mem_total = point.get("memtotal")
            result.append({
                "time": point.get("time"),
                "cpu_percent": round(cpu * 100, 2) if cpu is not None else None,
                "memory_percent": (
                    round(mem / mem_total * 100, 2)
                    if mem and mem_total
                    else None
                ),
            })
        return result

    # ------------------------------------------------------------------
    # VMs and containers
    # ------------------------------------------------------------------

    def list_vms(self) -> list[dict]:
        """List all VMs and LXC containers."""
        vms = self._get(f"/nodes/{self.config.node}/qemu")
        lxc = self._get(f"/nodes/{self.config.node}/lxc")
        result = []
        for vm in vms:
            result.append({
                "vmid": vm.get("vmid"),
                "name": vm.get("name"),
                "type": "qemu",
                "status": vm.get("status"),
                "cpu_percent": round((vm.get("cpu") or 0) * 100, 2),
                "memory_mb": round((vm.get("mem") or 0) / 1024**2, 0),
            })
        for ct in lxc:
            result.append({
                "vmid": ct.get("vmid"),
                "name": ct.get("name"),
                "type": "lxc",
                "status": ct.get("status"),
                "cpu_percent": round((ct.get("cpu") or 0) * 100, 2),
                "memory_mb": round((ct.get("mem") or 0) / 1024**2, 0),
            })
        return sorted(result, key=lambda x: x["vmid"])

    def vm_action(self, vmid: int, action: str, vm_type: str = "qemu") -> dict:
        """
        Execute start | stop | restart | shutdown on a VM or container.
        vm_type: qemu | lxc
        """
        valid_actions = {"start", "stop", "restart", "shutdown"}
        if action not in valid_actions:
            raise ValueError(f"Invalid action '{action}'. Must be one of: {valid_actions}")
        path = f"/nodes/{self.config.node}/{vm_type}/{vmid}/status/{action}"
        task_id = self._post(path)
        return {"vmid": vmid, "action": action, "task_id": task_id}

    # ------------------------------------------------------------------
    # Updates
    # ------------------------------------------------------------------

    def check_updates(self) -> list[dict]:
        """List available apt packages to update on the node."""
        packages = self._get(f"/nodes/{self.config.node}/apt/update")
        return [
            {
                "package": p.get("Package"),
                "current_version": p.get("OldVersion"),
                "new_version": p.get("Version"),
            }
            for p in packages
        ]

    def apply_updates(self) -> dict:
        """Trigger apt upgrade on the node (runs as a Proxmox task)."""
        task_id = self._post(f"/nodes/{self.config.node}/apt/update")
        return {"task_id": task_id, "message": "Update task started on Proxmox node."}
