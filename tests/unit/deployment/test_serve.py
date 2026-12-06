"""`amber.deployment.serve` (A12 12d-1, user decision): a guard-only bootstrap. It builds the
deployment runtime, installs the egress guard and the socket hook, then refuses to serve (exit 2)
because RunWiring is not built. Each case runs in a subprocess: the guard and the audit hook are
once per process and the hook cannot be removed."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

from amber.deployment import serve
from tests.unit.deployment.dp_helpers import REPO_ROOT
from tests.unit.deployment.dp_runtime import CORE_SUBNET

API_MODULE = "amber.deployment.serve"
"""Pinned: Dockerfile.api's CMD is ["python", "-m", "amber.deployment.serve"]."""

INSPECT = textwrap.dedent(
    """
    import json, socket, sys
    from amber.deployment import serve, egress, current_runtime, EgressViolation
    from amber.deployment.audit import current_audit_sources
    from amber.deployment.guard import socket_hook
    from amber.deployment.runtime import install_runtime

    code = serve.main()
    out = {"code": code, "hook_installed": socket_hook._installed}
    try:
        out["guard_is_runtime_guard"] = egress.installed() is current_runtime().guard
        out["mode"] = current_runtime().mode
    except Exception as exc:
        out["guard"] = type(exc).__name__
    sources = current_audit_sources()
    out["audit_sources"] = type(sources).__name__
    if sources is not None:
        out["audit_reads_runtime_log"] = sources._log is current_runtime().log
    for name, probe in (
        ("connect", lambda: socket.create_connection(("192.0.2.1", 443), timeout=1)),
        ("lookup", lambda: socket.getaddrinfo("example.org", 443)),
    ):
        try:
            probe()
            out[name] = "passed"
        except EgressViolation:
            out[name] = "EgressViolation"
        except OSError as exc:
            out[name] = type(exc).__name__
    try:
        install_runtime(current_runtime())
        out["second_install"] = "ok"
    except Exception as exc:
        out["second_install"] = type(exc).__name__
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
        AMBER_PROBE_DIR=str(tmp_path / "probes"),
        AMBER_HOSTFACTS_DIR=str(tmp_path / "hostfacts"),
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


def test_python_dash_m_installs_the_guard_then_exits_2(tmp_path: Path) -> None:
    done = _run(["-m", API_MODULE], _env(tmp_path))
    assert done.returncode == 2, done.stderr[-2000:]
    assert serve.NOT_WIRED in done.stderr
    assert "RunWiring is not built" in done.stderr
    assert (tmp_path / "logs" / "egress.jsonl").exists()  # the runtime's chain writer opened it


def test_guard_and_strict_socket_hook_are_installed_before_the_refusal(tmp_path: Path) -> None:
    out = _inspect(_env(tmp_path))
    assert out["code"] == 2
    assert serve.NOT_WIRED in str(out["stderr"])
    assert out["hook_installed"] is True
    assert out["guard_is_runtime_guard"] is True
    assert out["mode"] == "strict"
    assert out["connect"] == "EgressViolation"
    assert out["lookup"] == "EgressViolation"
    assert out["second_install"] == "RuntimeError"


def test_audit_sources_are_bound_beside_the_runtime(tmp_path: Path) -> None:
    out = _inspect(_env(tmp_path))
    assert out["audit_sources"] == "StoreAuditSources"
    assert out["audit_reads_runtime_log"] is True


def test_private_without_core_subnet_refuses_before_installing(tmp_path: Path) -> None:
    out = _inspect(_env(tmp_path, AMBER_CORE_SUBNET=None))
    assert out["code"] == 2
    assert "AMBER_CORE_SUBNET" in str(out["stderr"])
    assert serve.NOT_WIRED not in str(out["stderr"])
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
    assert "Traceback" not in str(out["stderr"])
    assert serve.NOT_WIRED not in str(out["stderr"])
    assert out["hook_installed"] is False
    assert out["guard"] == "GuardNotInstalled"
    assert not (tmp_path / "logs" / "egress.jsonl").exists()
