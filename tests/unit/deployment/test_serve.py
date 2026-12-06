"""`amber.deployment.serve` (Task 4): production RunWiring, hooks, posture refresh and control IPC.

Subprocess tests (the guard and the audit hook are once per process and the hook cannot be
removed) prove the guard and the strict socket hook are installed before the HTTP app is served,
and that every start-up refusal happens before either is installed. In-process tests (with
`install_runtime` stubbed) cover app composition, the posture loop, and `cli check`/`audit`
executing inside the serving process over the UNIX control socket.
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
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from amber.core.contract.envelope import Access, Envelope, ErrorItem
from amber.core.contract.registries import ErrorCode
from amber.core.coordinator import Coordinator
from amber.core.wiring import CONFIG_ROOT
from amber.deployment import cli, serve
from amber.deployment.audit import bind_audit_sources
from amber.deployment.hooks import DeploymentCoordinatorHooks
from amber.deployment.runtime import bind_runtime
from amber.deployment.steps.compare_runs import current_eval_root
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

SERVE_INSPECT = textwrap.dedent(
    """
    import asyncio, json, os, socket
    from amber.deployment import serve, egress, current_runtime, EgressViolation
    from amber.deployment.audit import current_audit_sources
    from amber.deployment.guard import socket_hook
    from amber.deployment.runtime import install_runtime

    out = {"http_serve_called": False}

    async def inspect_then_stop(app, host, port):
        out["http_serve_called"] = True
        out["app"] = type(app).__name__
        out["hook_installed"] = socket_hook._installed
        rt = current_runtime()
        out["guard_is_runtime_guard"] = egress.installed() is rt.guard
        out["mode"] = rt.mode
        sources = current_audit_sources()
        out["audit_sources"] = type(sources).__name__
        out["audit_reads_runtime_log"] = sources is not None and sources._log is rt.log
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
            install_runtime(rt)
            out["second_install"] = "ok"
        except Exception as exc:
            out["second_install"] = type(exc).__name__

    async def run():
        return await serve.serve(os.environ, http_serve=inspect_then_stop)

    try:
        out["code"] = asyncio.run(run())
    except serve._Refused as exc:
        out["code"] = "refused"
        out["refusal"] = str(exc)
    print(json.dumps(out))
    """
)

FAIL_GUARD_INSPECT = textwrap.dedent(
    """
    import json
    from amber.deployment import serve

    called = []

    async def must_not_serve(app, host, port):
        called.append(True)

    def broken_install(rt):
        raise RuntimeError("syn guard install failure")

    serve.install_runtime = broken_install
    import asyncio, os
    try:
        code = asyncio.run(serve.serve(os.environ, http_serve=must_not_serve))
    except Exception as exc:
        code = type(exc).__name__
    print(json.dumps({"code": code, "http_serve_called": bool(called)}))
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
    assert "Traceback" not in str(out["stderr"])
    assert not (tmp_path / "logs" / "egress.jsonl").exists()


def test_missing_profile_path_refuses(tmp_path: Path) -> None:
    done = _run(["-m", API_MODULE], _env(tmp_path, AMBER_PROFILE_PATH=None))
    assert done.returncode == 2
    assert "AMBER_PROFILE_PATH is not set" in done.stderr
    assert "Traceback" not in done.stderr
    assert not (tmp_path / "logs" / "egress.jsonl").exists()


def test_profile_id_mismatch_refuses(tmp_path: Path) -> None:
    out = _inspect(_env(tmp_path, AMBER_PROFILE="cloud"))
    assert out["code"] == 2
    assert "AMBER_PROFILE=cloud" in str(out["stderr"])
    assert "Traceback" not in str(out["stderr"])
    assert out["hook_installed"] is False
    assert out["guard"] == "GuardNotInstalled"
    assert out["audit_sources"] == "NoneType"


def test_core_subnet_with_host_bits_refuses_before_installing(tmp_path: Path) -> None:
    out = _inspect(_env(tmp_path, AMBER_CORE_SUBNET="172.30.20.1/24"))
    assert out["code"] == 2
    assert "AMBER_CORE_SUBNET='172.30.20.1/24'" in str(out["stderr"])
    assert "Traceback" not in str(out["stderr"])
    assert out["hook_installed"] is False
    assert out["guard"] == "GuardNotInstalled"
    assert not (tmp_path / "logs" / "egress.jsonl").exists()


def test_invalid_api_keys_refuses(tmp_path: Path) -> None:
    out = _inspect(_env(tmp_path, AMBER_API_KEYS="{not-json"))
    assert out["code"] == 2
    assert "AMBER_API_KEYS is invalid" in str(out["stderr"])
    assert "Traceback" not in str(out["stderr"])
    assert out["hook_installed"] is False
    assert out["guard"] == "GuardNotInstalled"
    assert not (tmp_path / "logs" / "egress.jsonl").exists()


def test_a_truthy_non_name_human_refuses(tmp_path: Path) -> None:
    keys = '{"' + ("a" * 64) + '": {"caller": "console", "roles": ["caller"], "human": true}}'
    out = _inspect(_env(tmp_path, AMBER_API_KEYS=keys))
    assert out["code"] == 2
    assert "AMBER_API_KEYS is invalid" in str(out["stderr"])
    assert out["hook_installed"] is False


def test_private_installs_guard_and_strict_hook_before_serving(tmp_path: Path) -> None:
    sock = Path("/tmp") / f"amb-priv-{os.getpid()}.sock"  # AF_UNIX path length limit
    sock.unlink(missing_ok=True)
    env = _env(tmp_path, AMBER_CONTROL_SOCKET=str(sock))
    done = _run(["-c", SERVE_INSPECT], env)
    assert done.returncode == 0, done.stderr[-2000:]
    assert "Traceback" not in done.stderr
    out = json.loads(done.stdout.strip().splitlines()[-1])
    assert out["http_serve_called"] is True, out
    assert out["code"] == serve.EXIT_OK
    assert out["app"] == "FastAPI"
    assert out["hook_installed"] is True
    assert out["guard_is_runtime_guard"] is True
    assert out["mode"] == "strict"
    assert out["connect"] == "EgressViolation"
    assert out["lookup"] == "EgressViolation"
    assert out["second_install"] == "RuntimeError"
    assert out["audit_sources"] == "StoreAuditSources"
    assert out["audit_reads_runtime_log"] is True
    assert (tmp_path / "logs" / "egress.jsonl").exists()  # the runtime's chain writer opened it
    assert not Path(env["AMBER_CONTROL_SOCKET"]).exists()  # removed at shutdown


def test_a_failed_guard_install_never_serves(tmp_path: Path) -> None:
    done = _run(["-c", FAIL_GUARD_INSPECT], _env(tmp_path))
    assert done.returncode == 0, done.stderr[-2000:]
    out = json.loads(done.stdout.strip().splitlines()[-1])
    assert out == {"code": "RuntimeError", "http_serve_called": False}


# --- in-process: cloud profile, `install_runtime` stubbed -----------------------------------------


def _noop_install(_rt: object) -> None:
    return None


def _cloud_env(tmp_path: Path, sock_path: Path) -> dict[str, str]:
    cfg = copy_config(tmp_path)
    shutil.copy2(CONFIG_ROOT / "ingest.yaml", cfg / "ingest.yaml")
    shutil.copy2(CONFIG_ROOT / "models.yaml", cfg / "models.yaml")
    shutil.copytree(CONFIG_ROOT / "jurisdictions", cfg / "jurisdictions")
    shutil.copy2(CONFIG_ROOT / "rulepacks" / "reviewer.yaml", cfg / "rulepacks" / "reviewer.yaml")
    return _env(
        tmp_path,
        AMBER_PROFILE="cloud",
        AMBER_PROFILE_PATH=str(cfg / "profiles" / "cloud.yaml"),
        AMBER_CORE_SUBNET=None,
        AMBER_CONTROL_SOCKET=str(sock_path),
    )


@pytest.fixture
def sock_path() -> Iterator[Path]:
    # AF_UNIX paths are limited to ~104 bytes on macOS: keep it short, outside tmp_path.
    path = Path("/tmp") / f"amb-ctrl-{os.getpid()}.sock"
    path.unlink(missing_ok=True)
    yield path
    path.unlink(missing_ok=True)
    bind_runtime(None)
    bind_audit_sources(None)


async def _wait_for_socket(serve_task: asyncio.Task[int], path: Path) -> None:
    for _ in range(250):
        if serve_task.done():
            await serve_task
            pytest.fail("serve ended before opening the control socket")
        if path.exists():
            return
        await asyncio.sleep(0.02)
    pytest.fail("control socket never appeared")


class _Serving:
    def __init__(self, env: dict[str, str], posture_s: float = 30.0) -> None:
        self.stop = asyncio.Event()
        self.app: dict[str, Any] = {}

        async def fake_http_serve(app: Any, host: str, port: int) -> None:
            self.app.update(app=app, host=host, port=port)
            await self.stop.wait()

        self.task = asyncio.create_task(
            serve.serve(
                env,
                http_serve=fake_http_serve,
                stop_event=self.stop,
                posture_interval_override_s=posture_s,
            )
        )

    async def finish(self) -> int:
        self.stop.set()
        return await asyncio.wait_for(self.task, timeout=10)


@pytest.mark.asyncio
async def test_serve_runs_wiring_posture_loop_and_cli_ipc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sock_path: Path
) -> None:
    monkeypatch.setattr(serve, "install_runtime", _noop_install)
    refreshes = 0
    real_refresh = DeploymentCoordinatorHooks.refresh_posture

    async def counting_refresh(self: DeploymentCoordinatorHooks) -> None:
        nonlocal refreshes
        refreshes += 1
        await real_refresh(self)

    monkeypatch.setattr(DeploymentCoordinatorHooks, "refresh_posture", counting_refresh)
    env = _cloud_env(tmp_path, sock_path)
    serving = _Serving(env, posture_s=0.05)
    try:
        await _wait_for_socket(serving.task, sock_path)
        assert serving.app["host"] == "0.0.0.0"
        assert serving.app["port"] == 8000
        assert type(serving.app["app"]).__name__ == "FastAPI"
        assert refreshes == 1  # the start-up refresh
        await asyncio.sleep(0.2)
        assert refreshes >= 3  # the loop refreshes at the overridden interval

        out_chk, err_chk = io.StringIO(), io.StringIO()
        code_chk = await asyncio.to_thread(
            cli.main, ["check"], env=env, stdout=out_chk, stderr=err_chk
        )
        status = out_chk.getvalue().split(" status ")[1].split()[0]
        assert out_chk.getvalue().startswith("result_id "), err_chk.getvalue()
        assert code_chk == (0 if status == "complete" else 1), (
            f"err={err_chk.getvalue()!r} out={out_chk.getvalue()!r}"
        )

        out_aud, err_aud = io.StringIO(), io.StringIO()
        code_aud = await asyncio.to_thread(
            cli.main,
            ["audit", "--correlation-id", "COR-SYN-NONE", "--scope", "SC-1"],
            env=env,
            stdout=out_aud,
            stderr=err_aud,
        )
        # T-2: an unknown run is `blocked` with SCHEMA_INVALID at /task/run_ref, never exit 0.
        assert code_aud == 1, f"err={err_aud.getvalue()!r} out={out_aud.getvalue()!r}"
        assert "status blocked" in out_aud.getvalue()
        assert "SCHEMA_INVALID" in err_aud.getvalue()
    finally:
        rc = await serving.finish()
    assert rc == serve.EXIT_OK
    assert not sock_path.exists()


@pytest.mark.asyncio
async def test_control_runs_with_caller_role_only_and_unique_request_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sock_path: Path
) -> None:
    monkeypatch.setattr(serve, "install_runtime", _noop_install)
    seen: list[tuple[str, Access]] = []
    real_run = Coordinator.run

    async def recording_run(self: Coordinator, req: Any, **kw: Any) -> Envelope:
        seen.append((req.request_id, kw["access"]))
        return await real_run(self, req, **kw)

    monkeypatch.setattr(Coordinator, "run", recording_run)
    env = _cloud_env(tmp_path, sock_path)
    serving = _Serving(env)
    try:
        await _wait_for_socket(serving.task, sock_path)
        for _ in range(2):
            await asyncio.to_thread(
                cli.main, ["check"], env=env, stdout=io.StringIO(), stderr=io.StringIO()
            )
    finally:
        assert await serving.finish() == serve.EXIT_OK
    assert len(seen) == 2
    assert seen[0][0] != seen[1][0]  # two calls within one second do not collide
    for _, access in seen:
        assert access.roles == ["caller"]
        assert access.price_view is False


@pytest.mark.asyncio
async def test_audit_with_more_than_one_scope_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sock_path: Path
) -> None:
    monkeypatch.setattr(serve, "install_runtime", _noop_install)
    env = _cloud_env(tmp_path, sock_path)
    serving = _Serving(env)
    try:
        await _wait_for_socket(serving.task, sock_path)
        out, err = io.StringIO(), io.StringIO()
        code = await asyncio.to_thread(
            cli.main,
            ["audit", "--request-id", "REQ-SYN-1", "--scope", "SC-1", "--scope", "SC-2"],
            env=env,
            stdout=out,
            stderr=err,
        )
    finally:
        assert await serving.finish() == serve.EXIT_OK
    assert code == 2
    assert "exactly one --scope" in err.getvalue()
    assert out.getvalue() == ""


@pytest.mark.asyncio
async def test_a_silent_control_client_is_disconnected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sock_path: Path
) -> None:
    monkeypatch.setattr(serve, "install_runtime", _noop_install)
    monkeypatch.setattr(serve, "CONTROL_READ_TIMEOUT_S", 0.2)
    serving = _Serving(_cloud_env(tmp_path, sock_path))
    try:
        await _wait_for_socket(serving.task, sock_path)
        reader, writer = await asyncio.open_unix_connection(str(sock_path))
        line = await asyncio.wait_for(reader.readline(), timeout=5)  # sends nothing
        writer.close()
        await writer.wait_closed()
    finally:
        assert await serving.finish() == serve.EXIT_OK
    resp = json.loads(line)
    assert resp["exit_code"] == 2
    assert "timed out" in resp["stderr"]


@pytest.mark.asyncio
async def test_posture_loop_survives_refresh_errors_and_shutdown_is_clean(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    sock_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(serve, "install_runtime", _noop_install)
    calls = 0

    async def flaky_refresh(self: DeploymentCoordinatorHooks) -> None:
        nonlocal calls
        calls += 1
        if calls > 1:  # the start-up refresh succeeds, every periodic one fails
            raise OSError("syn hostfacts unreadable")

    monkeypatch.setattr(DeploymentCoordinatorHooks, "refresh_posture", flaky_refresh)
    serving = _Serving(_cloud_env(tmp_path, sock_path), posture_s=0.03)
    await _wait_for_socket(serving.task, sock_path)
    await asyncio.sleep(0.3)
    assert calls >= 4  # the loop kept going after the first failure
    assert await serving.finish() == serve.EXIT_OK
    assert "syn hostfacts unreadable" in caplog.text
    names = {t.get_name() for t in asyncio.all_tasks()}
    assert "deployment-health" not in names
    assert "deployment-posture-refresh" not in names


def test_a_startup_posture_refresh_failure_exits_refused_without_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sock = Path("/tmp") / f"amb-ctrl-start-{os.getpid()}.sock"
    monkeypatch.setattr(serve, "install_runtime", _noop_install)

    async def failing_refresh(self: DeploymentCoordinatorHooks) -> None:
        raise OSError("syn hostfacts unreadable")

    monkeypatch.setattr(DeploymentCoordinatorHooks, "refresh_posture", failing_refresh)
    env = _cloud_env(tmp_path, sock)
    try:
        rc = serve.main(env)  # would serve forever on uvicorn if the refusal did not happen
    finally:
        sock.unlink(missing_ok=True)
        bind_runtime(None)
        bind_audit_sources(None)
    err = capsys.readouterr().err
    assert rc == serve.EXIT_REFUSED
    assert "posture refresh failed" in err
    assert "Traceback" not in err
    assert not sock.exists()


# --- result formatting ----------------------------------------------------------------------------


def _envelope(status: str, errors: list[ErrorItem]) -> Envelope:
    return Envelope.model_construct(
        result_id="RES-SYN-1",
        status=status,
        findings=[],
        errors=errors,
        created_at=datetime(2026, 12, 5, tzinfo=UTC),
    )


_ERR = ErrorItem(
    code=ErrorCode.SCHEMA_INVALID, message="run_ref unknown", field="/task/run_ref", retryable=False
)


@pytest.mark.parametrize(
    ("status", "errors", "code"),
    [
        ("complete", [], 0),
        ("partial", [], 1),
        ("needs_human", [], 1),
        ("abstained", [_ERR], 1),
        ("blocked", [_ERR], 1),
        ("error", [_ERR], 2),
    ],
)
def test_cli_exit_is_zero_only_for_complete(
    status: str, errors: list[ErrorItem], code: int
) -> None:
    res = serve._format_cli_result(  # pyright: ignore[reportPrivateUsage]
        _envelope(status, errors), command="audit"
    )
    assert res["exit_code"] == code
    assert f"status {status}" in res["stdout"] or status == "error"
    if errors:
        assert "SCHEMA_INVALID: run_ref unknown" in res["stderr"]
    if code:
        assert res["stderr"]


# --- eval report root (compare_runs) ---------------------------------------------------------


@pytest.mark.asyncio
async def test_serve_binds_the_eval_root_from_amber_eval_dir_and_unbinds_at_shutdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sock_path: Path
) -> None:
    monkeypatch.setattr(serve, "install_runtime", _noop_install)
    eval_dir = tmp_path / "reports-eval"
    eval_dir.mkdir()
    env = _cloud_env(tmp_path, sock_path)
    env["AMBER_EVAL_DIR"] = str(eval_dir)
    serving = _Serving(env)
    try:
        await _wait_for_socket(serving.task, sock_path)
        assert current_eval_root() == eval_dir
    finally:
        assert await serving.finish() == serve.EXIT_OK
    assert current_eval_root() is None


@pytest.mark.asyncio
async def test_serve_without_amber_eval_dir_leaves_compare_unbound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sock_path: Path
) -> None:
    monkeypatch.setattr(serve, "install_runtime", _noop_install)
    env = _cloud_env(tmp_path, sock_path)
    env.pop("AMBER_EVAL_DIR", None)
    serving = _Serving(env)
    try:
        await _wait_for_socket(serving.task, sock_path)
        assert current_eval_root() is None  # no silent default: compare_runs stays blocked
    finally:
        assert await serving.finish() == serve.EXIT_OK


@pytest.mark.parametrize("kind", ["missing", "file"])
def test_an_amber_eval_dir_that_is_not_a_directory_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    sock = Path("/tmp") / f"amb-ctrl-eval-{os.getpid()}.sock"
    monkeypatch.setattr(serve, "install_runtime", _noop_install)
    target = tmp_path / "not-there"
    if kind == "file":
        target.write_text("x", encoding="utf-8")
    env = _cloud_env(tmp_path, sock)
    env["AMBER_EVAL_DIR"] = str(target)
    served: list[str] = []

    async def serve_once(app: Any, host: str, port: int) -> None:
        served.append(host)  # returns at once: a missing refusal ends the test, never hangs

    async def run() -> int:
        try:
            return await serve.serve(env, http_serve=serve_once)
        except serve._Refused as exc:  # pyright: ignore[reportPrivateUsage]
            sys.stderr.write(str(exc))
            return serve.EXIT_REFUSED

    try:
        rc = asyncio.run(run())
    finally:
        sock.unlink(missing_ok=True)
        bind_runtime(None)
        bind_audit_sources(None)
    assert rc == serve.EXIT_REFUSED
    assert served == []
    assert "AMBER_EVAL_DIR" in capsys.readouterr().err
    assert current_eval_root() is None


@pytest.mark.asyncio
async def test_serve_gives_the_coordinator_the_rule_pack_control_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sock_path: Path
) -> None:
    monkeypatch.setattr(serve, "install_runtime", _noop_install)
    seen: dict[str, object] = {}
    real = serve.Coordinator

    def recording(*args: Any, **kwargs: Any) -> Any:
        seen.update(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(serve, "Coordinator", recording)
    serving = _Serving(_cloud_env(tmp_path, sock_path))
    try:
        await _wait_for_socket(serving.task, sock_path)
        assert seen["control_wait_s"] == 30.0  # a stuck switch must not block every control
    finally:
        assert await serving.finish() == serve.EXIT_OK
