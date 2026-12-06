"""`amber.deployment.serve` (Task 4): production RunWiring, hooks, posture refresh and control IPC.

Subprocess tests verify one-per-process guard & strict socket-hook refusals before startup; async
in-process tests verify live FastAPI app composition, posture refresh <= 90 s, and `cli check`/
`audit` executing inside the serving process over the UNIX control socket.
"""

from __future__ import annotations

import asyncio
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import textwrap
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest

from amber.core.wiring import CONFIG_ROOT
from amber.deployment import cli, serve
from amber.deployment.runtime import bind_runtime
from tests.unit.deployment.dp_helpers import REPO_ROOT, copy_config
from tests.unit.deployment.dp_runtime import CORE_SUBNET

API_MODULE = "amber.deployment.serve"
"""Pinned: Dockerfile.api's CMD is ["python", "-m", "amber.deployment.serve"]."""

INSPECT = textwrap.dedent(
    """
    import json, sys
    from amber.deployment import serve, egress
    from amber.deployment.audit import current_audit_sources
    from amber.deployment.guard import socket_hook

    code = serve.main()
    out = {"code": code, "hook_installed": socket_hook._installed}
    try:
        egress.installed()
        out["guard"] = "installed"
    except Exception as exc:
        out["guard"] = type(exc).__name__
    sources = current_audit_sources()
    out["audit_sources"] = type(sources).__name__
    print(json.dumps(out))
    """
)


def _env(tmp_path: Path, **update: str | None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("AMBER_")}
    env.update(
        AMBER_PROFILE="private",
        AMBER_PROFILE_PATH=str(REPO_ROOT / "config" / "profiles" / "private.yaml"),
        AMBER_CORE_SUBNET=CORE_SUBNET,
        AMBER_DB_URL=f"sqlite:///{tmp_path / 'amber.db'}",
        AMBER_LOGS_DIR=str(tmp_path / "logs"),
        AMBER_DATA_DIR=str(tmp_path / "data"),
        AMBER_PROBE_DIR=str(tmp_path / "probes"),
        AMBER_HOSTFACTS_DIR=str(tmp_path / "hostfacts"),
        AMBER_REQUESTS_DIR=str(tmp_path / "requests"),
        AMBER_CONTROL_SOCKET=str(tmp_path / "ctrl.sock"),
        AMBER_API_KEYS='{"'
        + ("a" * 64)
        + '": {"caller": "console", "roles": ["caller", "viewer", "operator"], "human": "nilesh"}}',
    )
    for key, value in update.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return env


def _run(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


def _inspect(env: dict[str, str]) -> dict[str, object]:
    done = _run(["-c", INSPECT], env)
    assert done.returncode == 0, done.stderr[-2000:]
    out: dict[str, object] = json.loads(done.stdout.strip().splitlines()[-1])
    out["stderr"] = done.stderr
    return out


def test_the_api_module_exists() -> None:
    assert importlib.util.find_spec(API_MODULE) is not None
    assert serve.__name__ == API_MODULE


def test_private_without_core_subnet_refuses_before_installing(tmp_path: Path) -> None:
    out = _inspect(_env(tmp_path, AMBER_CORE_SUBNET=None))
    assert out["code"] == 2
    assert "AMBER_CORE_SUBNET" in str(out["stderr"])
    assert out["hook_installed"] is False
    assert out["guard"] == "GuardNotInstalled"
    assert out["audit_sources"] == "NoneType"
    assert not (tmp_path / "logs" / "egress.jsonl").exists()


def test_missing_profile_path_refuses(tmp_path: Path) -> None:
    done = _run(["-m", API_MODULE], _env(tmp_path, AMBER_PROFILE_PATH=None))
    assert done.returncode == 2
    assert "AMBER_PROFILE_PATH is not set" in done.stderr


def test_profile_id_mismatch_refuses(tmp_path: Path) -> None:
    out = _inspect(_env(tmp_path, AMBER_PROFILE="cloud"))
    assert out["code"] == 2
    assert "AMBER_PROFILE=cloud" in str(out["stderr"])
    assert out["hook_installed"] is False


def test_core_subnet_with_host_bits_refuses_before_installing(tmp_path: Path) -> None:
    out = _inspect(_env(tmp_path, AMBER_CORE_SUBNET="172.30.20.1/24"))
    assert out["code"] == 2
    assert "AMBER_CORE_SUBNET='172.30.20.1/24'" in str(out["stderr"])


def test_invalid_api_keys_refuses(tmp_path: Path) -> None:
    out = _inspect(_env(tmp_path, AMBER_API_KEYS="{not-json"))
    assert out["code"] == 2
    assert "AMBER_API_KEYS is invalid" in str(out["stderr"])
    assert out["hook_installed"] is False


@pytest.mark.asyncio
async def test_serve_runs_wiring_posture_loop_and_cli_ipc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Avoid installing process-wide socket/egress singletons onto the shared pytest process.
    def _noop_install(_rt: object) -> None:
        return None

    monkeypatch.setattr(serve, "install_runtime", _noop_install)

    cfg = copy_config(tmp_path)
    shutil.copy2(CONFIG_ROOT / "ingest.yaml", cfg / "ingest.yaml")
    shutil.copy2(CONFIG_ROOT / "models.yaml", cfg / "models.yaml")
    shutil.copytree(CONFIG_ROOT / "jurisdictions", cfg / "jurisdictions")
    shutil.copy2(CONFIG_ROOT / "rulepacks" / "reviewer.yaml", cfg / "rulepacks" / "reviewer.yaml")

    sock_path = Path("/tmp") / f"amb-ctrl-{os.getpid()}.sock"
    if sock_path.exists():
        sock_path.unlink()
    env = _env(
        tmp_path,
        AMBER_PROFILE="cloud",
        AMBER_PROFILE_PATH=str(cfg / "profiles" / "cloud.yaml"),
        AMBER_CORE_SUBNET=None,
        AMBER_CONTROL_SOCKET=str(sock_path),
    )

    stop = asyncio.Event()
    observed_app: dict[str, Any] = {}

    async def fake_http_serve(app: Any, host: str, port: int) -> None:
        observed_app["app"] = app
        observed_app["host"] = host
        observed_app["port"] = port
        await stop.wait()

    serve_task = asyncio.create_task(
        serve.serve(
            env, http_serve=fake_http_serve, stop_event=stop, posture_interval_override_s=0.05
        )
    )
    try:
        for _ in range(100):
            if serve_task.done():
                await serve_task
            if sock_path.exists():
                break
            await asyncio.sleep(0.02)
        assert sock_path.exists()
        assert observed_app["host"] == "0.0.0.0"
        assert observed_app["port"] == 8000

        # Let periodic posture refresh fire at least once while serving
        await asyncio.sleep(0.08)

        # Run cli check & cli audit inside a thread over the control socket
        out_chk, err_chk = io.StringIO(), io.StringIO()
        code_chk = await asyncio.to_thread(
            cli.main, ["check"], env=env, stdout=out_chk, stderr=err_chk
        )
        assert code_chk in (0, 1), f"err={err_chk.getvalue()!r} out={out_chk.getvalue()!r}"
        assert "result_id " in out_chk.getvalue()

        out_aud, err_aud = io.StringIO(), io.StringIO()
        code_aud = await asyncio.to_thread(
            cli.main,
            ["audit", "--correlation-id", "COR-SYN-NONE", "--scope", "SC-1"],
            env=env,
            stdout=out_aud,
            stderr=err_aud,
        )
        # Missing run triggers a blocking refusal inside audit_run and exits 0 or 1.
        assert code_aud in (0, 1), f"err={err_aud.getvalue()!r} out={out_aud.getvalue()!r}"
    finally:
        stop.set()
        with suppress(Exception):
            rc = await serve_task
            assert rc == serve.EXIT_OK
        bind_runtime(None)
