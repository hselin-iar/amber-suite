"""A fake host for the deploy/ script tests. `fake_bin/` holds fake `docker`, `uname`, `id`,
`sudo`, `iptables`, `nft`, `curl`, `nvidia-smi` and `llama-server`; `Host` copies them into a
`bin/` put first on PATH. Every fake that matters appends its argv to `calls.log`, so a test sees
what a script ran. Nothing real is started: the docker fake never reaches a daemon, the firewall
fakes keep their rules in text files, `llama-server` only sleeps. Synthetic values only."""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
DEPLOY = REPO_ROOT / "deploy"
FAKES = Path(__file__).resolve().parent / "fake_bin"
BASH = shutil.which("bash") or "/bin/bash"
SUBNET = "172.30.10.0/24"


class Host:
    """`bin/` with the fakes, an AMBER_HOME and an env file (the scripts' deploy/.env)."""

    def __init__(self, tmp: Path, os_name: str = "Linux") -> None:
        self.dir = tmp / "fake"
        self.bin = self.dir / "bin"
        shutil.copytree(FAKES, self.bin)
        self.home = tmp / "amber_home"
        self.home.mkdir()
        self.env_file = tmp / "deploy.env"
        self.env_file.write_text(
            f"AMBER_HOME={self.home}\nAMBER_EDGE_SUBNET={SUBNET}\n"
            "AMBER_CORE_SUBNET=172.30.20.0/24\nAMBER_API_KEY=not-read-by-scripts\n",
            encoding="utf-8",
        )
        self.env: dict[str, str] = {
            "PATH": f"{self.bin}:/usr/bin:/bin:/usr/sbin:/sbin",
            "HOME": str(tmp),
            "TMPDIR": str(tmp),
            "FAKE_DIR": str(self.dir),
            "FAKE_OS": os_name,
            "AMBER_ENV_FILE": str(self.env_file),
        }

    def run(self, script: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [BASH, str(script), *args],
            env={**self.env, **env},
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )

    def calls(self, tool: str | None = None) -> list[str]:
        log = self.dir / "calls.log"
        lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        return [ln for ln in lines if tool is None or ln.split(" ", 1)[0] == tool]

    def stop_background(self) -> None:
        """Kill the refresher and the fake llama-server a script left running. The refresher
        writes its own pid file once it runs, so wait for it briefly when it was launched."""
        refresher = self.home / "hostfacts" / "refresher.pid"
        launched = (self.home / "hostfacts" / "refresher.log").exists()
        deadline = time.monotonic() + 5
        while launched and not refresher.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        for pidfile in (refresher, self.home / "run" / "llama-server.pid"):
            if pidfile.exists():
                kill(pidfile.read_text().strip())


def kill(pid: str) -> None:
    if pid.isdigit():
        with contextlib.suppress(ProcessLookupError):
            os.kill(int(pid), signal.SIGTERM)
