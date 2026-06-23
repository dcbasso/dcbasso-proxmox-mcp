"""
modules/ssh.py — Generic SSH client using Paramiko (key-based auth only).
"""

from __future__ import annotations

import paramiko

from proxmox_mcp.config import ServerConfig


class SSHClient:
    """Thin wrapper around Paramiko for key-based SSH execution."""

    def __init__(self, server: ServerConfig):
        self.server = server
        self._client: paramiko.SSHClient | None = None

    def connect(self) -> None:
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        client.connect(
            hostname=self.server.host,
            port=self.server.port,
            username=self.server.user,
            key_filename=self.server.key_path,
            timeout=10,
        )
        self._client = client

    def execute(self, command: str, timeout: int = 30) -> dict:
        """
        Run a command and return stdout, stderr and exit code.
        Connects automatically if not already connected.
        """
        if self._client is None:
            self.connect()

        _, stdout, stderr = self._client.exec_command(command, timeout=timeout)
        exit_code = stdout.channel.recv_exit_status()

        return {
            "command": command,
            "stdout": stdout.read().decode().strip(),
            "stderr": stderr.read().decode().strip(),
            "exit_code": exit_code,
            "success": exit_code == 0,
        }

    def close(self) -> None:
        if self._client:
            self._client.close()
            self._client = None

    def __enter__(self) -> "SSHClient":
        self.connect()
        return self

    def __exit__(self, *_) -> None:
        self.close()


def run_command(server: ServerConfig, command: str, timeout: int = 30) -> dict:
    """Convenience function: connect, run, close."""
    with SSHClient(server) as client:
        return client.execute(command, timeout=timeout)
