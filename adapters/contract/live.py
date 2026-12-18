"""Run an adapter's live check against the real product (README: "A running product exchanging data under test earns
live verified for that exact version").

Services run from the adapter's own live/compose.yml as compose project cf-live-<id>: started with --wait (every
service needs a healthcheck), checked, then removed with their volumes, so checks run one at a time and leave nothing
behind. Compose files bind ports to 127.0.0.1 only, pin images to an exact version tag and cap memory. Libraries run
in-process; tools are local CLIs. Nothing here reaches a non-local endpoint.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path


class LiveUnavailable(RuntimeError):
    """The product cannot run here (no Docker, image does not start on this platform, CLI missing)."""


@dataclass
class LiveEnv:
    adapter_dir: Path
    project: str | None = None
    compose_file: Path | None = None

    # ---------- services ----------
    def _compose(self, *args: str, check: bool = True, timeout: int = 600) -> subprocess.CompletedProcess:
        cmd = ["docker", "compose", "-p", self.project, "-f", str(self.compose_file), *args]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=check)

    def up(self, timeout: int = 600) -> None:
        if shutil.which("docker") is None:
            raise LiveUnavailable("docker is not installed")
        r = self._compose("up", "-d", "--wait", "--wait-timeout", str(timeout), check=False, timeout=timeout + 120)
        if r.returncode != 0:
            logs = self._compose("logs", "--tail", "40", check=False).stdout[-3000:]
            raise LiveUnavailable(f"compose up failed: {r.stderr.strip()[-1500:]}\n{logs}")

    def down(self) -> None:
        self._compose("down", "-v", "--remove-orphans", check=False, timeout=300)

    def exec(self, service: str, *cmd: str, stdin: str | bytes | None = None, timeout: int = 120) -> str:
        """Run a command inside a running service container and return its stdout (raises on a non-zero exit)."""
        r = subprocess.run(["docker", "compose", "-p", self.project, "-f", str(self.compose_file), "exec", "-T",
                            service, *cmd], input=stdin, capture_output=True, timeout=timeout,
                           text=not isinstance(stdin, bytes), check=False)
        out, err = (r.stdout, r.stderr) if isinstance(r.stdout, str) else (r.stdout.decode(), r.stderr.decode())
        if r.returncode != 0:
            raise RuntimeError(f"{service} {' '.join(cmd)}: exit {r.returncode}: {err.strip()[-800:]}")
        return out

    def port(self, service: str, container_port: int) -> int:
        """The 127.0.0.1 host port a service publishes for container_port."""
        out = self._compose("port", service, str(container_port)).stdout.strip()
        host, _, port = out.rpartition(":")
        if host not in ("127.0.0.1", "[::1]", "::1"):
            raise RuntimeError(f"{service}:{container_port} is published on {host!r}, not loopback")
        return int(port)

    # ---------- helpers ----------
    @staticmethod
    def http(method: str, url: str, body: bytes | dict | None = None, headers: dict | None = None,
             timeout: float = 30) -> tuple[int, bytes]:
        if not url.startswith(("http://127.0.0.1", "http://localhost")):
            raise ValueError(f"live checks only call loopback URLs, not {url}")
        data = json.dumps(body).encode() if isinstance(body, dict) else body
        h = {"Content-Type": "application/json", **(headers or {})} if data is not None else dict(headers or {})
        req = urllib.request.Request(url, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    @staticmethod
    def wait_for(fn, timeout: float = 60, every: float = 1.0):
        """Poll fn() until it returns a truthy value (returned) or the timeout passes (raises)."""
        end = time.monotonic() + timeout
        last = None
        while time.monotonic() < end:
            try:
                v = fn()
                if v:
                    return v
            except Exception as e:  # noqa: BLE001 - keep polling; report the last error
                last = e
            time.sleep(every)
        raise TimeoutError(f"condition not met in {timeout}s (last error: {last})")

    @staticmethod
    def run(*cmd: str, stdin: str | None = None, timeout: int = 120, cwd: Path | None = None) -> str:
        """Run a local tool (kind "tool"). Raises LiveUnavailable when it is not installed."""
        if shutil.which(cmd[0]) is None:
            raise LiveUnavailable(f"{cmd[0]} is not installed")
        r = subprocess.run(list(cmd), input=stdin, capture_output=True, text=True, timeout=timeout, cwd=cwd, check=False)
        if r.returncode != 0:
            raise RuntimeError(f"{' '.join(cmd)}: exit {r.returncode}: {r.stderr.strip()[-800:]}")
        return r.stdout
