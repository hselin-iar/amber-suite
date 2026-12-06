"""`python -m amber.deployment.serve`: the `api` image's HTTP & control entrypoint (Dockerfile.api).

Opens the store, builds `DeploymentRuntime` from `AMBER_PROFILE_PATH`, installs the egress guard
and PEP 578 socket hook, binds runtime and audit sources, refreshes posture at startup and at
intervals <= 90 s (within `posture.hostfacts_max_age_s`), composes `ProductionRunWiring`,
`DeploymentCoordinatorHooks`, `Coordinator`, and `ApiKeys` (granting `"human"` to human keys),
serves the FastAPI HTTP app on `AMBER_HOST:AMBER_PORT`, and exposes a UNIX domain control socket
(`AMBER_CONTROL_SOCKET`) so `amber.deployment.cli check` / `audit` execute inside this process
without taking a second `egress.jsonl` flock. `compare_runs` reads eval runs from `AMBER_EVAL_DIR`
(an existing directory, else start-up is refused); unset, it has no default and stays blocked.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import uuid
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from pathlib import Path
from typing import Any, cast

from amber.core.contract.base import SCHEMA_VERSION
from amber.core.contract.envelope import Access, Envelope, Request
from amber.core.coordinator import Coordinator
from amber.core.events import StoreEventLog
from amber.core.store import ScopeGuard, open_store
from amber.core.store.migrate import default_url
from amber.core.store.repos.review_links import ReviewLinkRepo
from amber.core.wiring import ProductionRunWiring
from amber.deployment.audit import StoreAuditSources, bind_audit_sources
from amber.deployment.hooks import DeploymentCoordinatorHooks, deployment_hooks
from amber.deployment.models import ProfileInvalidError
from amber.deployment.runtime import (
    DEPLOYMENT_SCOPE,
    CoreSubnetInvalid,
    CoreSubnetMissing,
    DeploymentRuntime,
    bind_runtime,
    build_runtime,
    install_runtime,
)
from amber.deployment.steps.check_profile import HOSTFACTS_MAX_AGE_KEY
from amber.deployment.steps.compare_runs import bind_eval_root
from amber.servers.auth import ApiKeys
from amber.servers.http_app import create_app

__all__ = [
    "CONTROL_READ_TIMEOUT_S",
    "DEFAULT_CONTROL_SOCKET",
    "EXIT_OK",
    "EXIT_REFUSED",
    "main",
    "posture_refresh_interval_s",
    "serve",
]

EXIT_OK = 0
EXIT_REFUSED = 2
_PREFIX = "amber.deployment.serve: "
DEFAULT_LOGS_DIR = "/var/amber/logs"
DEFAULT_DATA_DIR = "/var/amber/data"
DEFAULT_SNAPSHOTS_DIR = "/var/amber/snapshots"
DEFAULT_PROBE_DIR = "/run/probes"
DEFAULT_HOSTFACTS_DIR = "/run/hostfacts"
DEFAULT_REQUESTS_DIR = "/var/amber/requests"
DEFAULT_CONTROL_SOCKET = "/tmp/amber-deploy-control.sock"
DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8000
MAX_POSTURE_REFRESH_S = 90.0
CONTROL_READ_TIMEOUT_S = 10.0
"""A control client must send its one request line within this many seconds."""
CONTROL_ROLES = ["caller"]
"""`cli check`/`audit` run as a plain caller: `Coordinator.run` needs no other role, and the
control socket never acts as a named human."""

_log = logging.getLogger(__name__)


class _Refused(Exception):
    """A start-up refusal: the message goes to stderr and the exit status is 2."""


CONTROL_WAIT_KEY = "limits.control_wait_s"


def posture_refresh_interval_s(rt: DeploymentRuntime) -> float:
    """Refresh period in seconds: half of `hostfacts_max_age_s`, clamped to `[5.0, 90.0]`."""
    raw = rt.rulepack[HOSTFACTS_MAX_AGE_KEY]
    max_age = float(raw) if isinstance(raw, (int, float)) else MAX_POSTURE_REFRESH_S
    return min(MAX_POSTURE_REFRESH_S, max(5.0, max_age / 2.0))


def control_wait_s(rt: DeploymentRuntime) -> float:
    """How long a control waits for the lock. A missing or non-positive value refuses start-up."""
    try:
        raw = rt.rulepack[CONTROL_WAIT_KEY]
    except KeyError:
        raw = None
    if not isinstance(raw, (int, float)) or raw <= 0:
        raise _Refused(f"rule pack {CONTROL_WAIT_KEY} must be a positive number")
    return float(raw)


def _format_cli_result(env: Envelope, *, command: str) -> dict[str, Any]:
    """Exit 0 only for `complete` without a blocking finding; `error` is 2; any other status
    (`partial`, `blocked`, `needs_human`, `abstained`) is 1. stderr lists blocking findings and
    every `errors[]` item."""
    blocking = [f for f in env.findings if f.severity == "blocking"]
    errors = [f"{e.code}: {e.message}" + (f" ({e.field})" if e.field else "") for e in env.errors]
    if env.status == "error":
        msg = "\n".join(errors) or f"{command}: error"
        return {"exit_code": 2, "stdout": "", "stderr": msg + "\n"}
    stdout = f"result_id {env.result_id} status {env.status} ({len(env.findings)} findings)\n"
    if env.status == "complete" and not blocking:
        return {"exit_code": 0, "stdout": stdout, "stderr": ""}
    lines = [f"{f.type}: {f.statement}" for f in blocking] + errors
    return {
        "exit_code": 1,
        "stdout": stdout,
        "stderr": "\n".join(lines or [f"{command}: {env.status}"]) + "\n",
    }


def _control_ids(command: str) -> tuple[str, str]:
    token = uuid.uuid4().hex
    return f"REQ-CLI-{command.upper()}-{token}", f"COR-CLI-{command.upper()}-{token}"


async def _dispatch_control(
    payload: Mapping[str, Any],
    coord: Coordinator,
    rt: DeploymentRuntime,
    hooks: DeploymentCoordinatorHooks,
) -> dict[str, Any]:
    command = payload.get("command")
    await hooks.refresh_posture()
    profile_id = rt.profile.file.profile_id
    access = Access(roles=list(CONTROL_ROLES), price_view=False)
    if command == "check":
        request_id, correlation_id = _control_ids("check")
        req = Request(
            schema_version=SCHEMA_VERSION,
            request_id=request_id,
            correlation_id=correlation_id,
            caller="deployment",
            project_id=DEPLOYMENT_SCOPE,
            package_id=None,
            document_ids=[],
            jurisdiction_profile_id="private_us_conservative",
            deployment_profile_id=profile_id,
            task={},
        )
        env = await coord.run(
            req,
            access=access,
            specialist="private_deployment",
            tool="deployment.check_profile",
        )
        return _format_cli_result(env, command="check")
    if command == "audit":
        scopes_raw = payload.get("scopes")
        scopes = (
            [str(s) for s in cast("list[Any]", scopes_raw)] if isinstance(scopes_raw, list) else []
        )
        if len(scopes) != 1:
            return {
                "exit_code": 2,
                "stdout": "",
                "stderr": f"audit requires exactly one --scope (got {len(scopes)})\n",
            }
        req_id = payload.get("request_id")
        corr_id = payload.get("correlation_id")
        run_ref: dict[str, str] = {}
        if isinstance(req_id, str) and req_id:
            run_ref["request_id"] = req_id
        elif isinstance(corr_id, str) and corr_id:
            run_ref["correlation_id"] = corr_id
        else:
            return {
                "exit_code": 2,
                "stdout": "",
                "stderr": "audit requires request_id or correlation_id\n",
            }
        request_id, correlation_id = _control_ids("audit")
        req = Request(
            schema_version=SCHEMA_VERSION,
            request_id=request_id,
            correlation_id=correlation_id,
            caller="deployment",
            project_id=scopes[0],
            package_id=None,
            document_ids=[],
            jurisdiction_profile_id="private_us_conservative",
            deployment_profile_id=profile_id,
            task={"run_ref": run_ref},
        )
        env = await coord.run(
            req,
            access=access,
            specialist="private_deployment",
            tool="deployment.audit_run",
        )
        return _format_cli_result(env, command="audit")
    return {"exit_code": 2, "stdout": "", "stderr": f"unknown control command {command!r}\n"}


async def _start_control_server(
    sock_path: Path,
    coord: Coordinator,
    rt: DeploymentRuntime,
    hooks: DeploymentCoordinatorHooks,
) -> asyncio.AbstractServer:
    sock_path.parent.mkdir(parents=True, exist_ok=True)
    if sock_path.exists():
        sock_path.unlink()

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            try:
                line = await asyncio.wait_for(reader.readline(), timeout=CONTROL_READ_TIMEOUT_S)
                req_obj: Any = json.loads(line.decode("utf-8"))
                if not isinstance(req_obj, dict):
                    raise ValueError("control message must be a JSON object")
                resp = await _dispatch_control(cast("dict[str, Any]", req_obj), coord, rt, hooks)
            except TimeoutError:
                resp = {
                    "exit_code": 2,
                    "stdout": "",
                    "stderr": f"control request timed out after {CONTROL_READ_TIMEOUT_S} s\n",
                }
            except Exception as exc:
                resp = {"exit_code": 2, "stdout": "", "stderr": f"{type(exc).__name__}: {exc}\n"}
            writer.write((json.dumps(resp) + "\n").encode("utf-8"))
            await writer.drain()
        finally:
            writer.close()
            with suppress(Exception):
                await writer.wait_closed()

    server = await asyncio.start_unix_server(handle, path=str(sock_path))
    os.chmod(sock_path, 0o600)
    return server


async def _default_http_serve(
    app: Any, host: str, port: int, stop_event: asyncio.Event | None = None
) -> None:
    import uvicorn

    config = uvicorn.Config(app, host=host, port=port, log_level="warning")
    server = uvicorn.Server(config)
    if stop_event is None:
        await server.serve()
        return
    serve_task = asyncio.create_task(server.serve())
    stop_task = asyncio.create_task(stop_event.wait())
    done, pending = await asyncio.wait({serve_task, stop_task}, return_when=asyncio.FIRST_COMPLETED)
    if stop_task in done:
        server.should_exit = True
        await serve_task
    for task in pending:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


async def serve(
    env: Mapping[str, str],
    *,
    http_serve: Callable[[Any, str, int], Awaitable[None]] | None = None,
    stop_event: asyncio.Event | None = None,
    posture_interval_override_s: float | None = None,
) -> int:
    profile_path = env.get("AMBER_PROFILE_PATH")
    if not profile_path:
        raise _Refused("AMBER_PROFILE_PATH is not set")
    try:
        keys = ApiKeys.from_env(env)
    except Exception as exc:
        raise _Refused(f"AMBER_API_KEYS is invalid ({type(exc).__name__})") from exc

    data_dir = Path(env.get("AMBER_DATA_DIR") or DEFAULT_DATA_DIR)
    snapshots_dir = Path(env.get("AMBER_SNAPSHOTS_DIR") or DEFAULT_SNAPSHOTS_DIR)
    requests_dir = Path(env.get("AMBER_REQUESTS_DIR") or DEFAULT_REQUESTS_DIR)
    control_sock = Path(env.get("AMBER_CONTROL_SOCKET") or DEFAULT_CONTROL_SOCKET)
    eval_raw = env.get("AMBER_EVAL_DIR")
    eval_root = Path(eval_raw) if eval_raw else None
    if eval_root is not None and not eval_root.is_dir():
        raise _Refused(f"AMBER_EVAL_DIR={eval_raw} is not a directory")
    host = env.get("AMBER_HOST") or DEFAULT_HOST
    try:
        port = int(env.get("AMBER_PORT") or DEFAULT_PORT)
    except ValueError as exc:
        raise _Refused("AMBER_PORT must be an integer") from exc

    store = await open_store(env.get("AMBER_DB_URL") or default_url())
    try:
        try:
            rt = build_runtime(
                profile_path=Path(profile_path),
                store=store,
                logs_dir=Path(env.get("AMBER_LOGS_DIR") or DEFAULT_LOGS_DIR),
                probe_dir=Path(env.get("AMBER_PROBE_DIR") or DEFAULT_PROBE_DIR),
                hostfacts_dir=Path(env.get("AMBER_HOSTFACTS_DIR") or DEFAULT_HOSTFACTS_DIR),
                core_subnet=env.get("AMBER_CORE_SUBNET") or None,
            )
        except (CoreSubnetMissing, CoreSubnetInvalid, ProfileInvalidError) as exc:
            raise _Refused(str(exc)) from exc
        try:
            expected = env.get("AMBER_PROFILE")
            if expected and expected != rt.profile.file.profile_id:
                raise _Refused(
                    f"AMBER_PROFILE={expected} but {profile_path} is "
                    f"profile {rt.profile.file.profile_id}"
                )
            install_runtime(rt)
            bind_runtime(rt)
            bind_audit_sources(StoreAuditSources.for_runtime(rt, store))
            bind_eval_root(eval_root)

            hooks = deployment_hooks(rt, store=store, requests_dir=requests_dir)
            try:
                await hooks.refresh_posture()
            except Exception as exc:
                raise _Refused(f"posture refresh failed ({type(exc).__name__}: {exc})") from exc

            wiring = ProductionRunWiring(
                store=store,
                runtime=rt,
                config_dir=rt.config_root,
                data_dir=data_dir,
                snapshots_dir=snapshots_dir if snapshots_dir.is_dir() else None,
            )
            coord = Coordinator(
                wiring,
                log=StoreEventLog(store),
                active_profile=rt.profile.file.profile_id,
                hooks=hooks,
                control_wait_s=control_wait_s(rt),
                review_store=lambda scopes: ReviewLinkRepo(
                    store, ScopeGuard(scope_ids=scopes, price_view=False)
                ),
            )
            app = create_app(coord, keys)

            refresh_s = (
                posture_interval_override_s
                if posture_interval_override_s is not None
                else posture_refresh_interval_s(rt)
            )
            shutdown = stop_event or asyncio.Event()

            async def _posture_loop() -> None:
                while not shutdown.is_set():
                    try:
                        await asyncio.wait_for(shutdown.wait(), timeout=refresh_s)
                        return
                    except TimeoutError:
                        try:
                            await hooks.refresh_posture()
                        except Exception:
                            # The posture keeps its last state and goes stale; a stale posture
                            # fails closed at admission (T-6). Retry at the next interval.
                            _log.exception("posture refresh failed; retrying in %s s", refresh_s)

            ctrl_server = await _start_control_server(control_sock, coord, rt, hooks)
            posture_task = asyncio.create_task(_posture_loop(), name="deployment-posture-refresh")
            health_task = asyncio.create_task(rt.run_health_poller(), name="deployment-health")
            try:
                if http_serve is not None:
                    await http_serve(app, host, port)
                else:
                    await _default_http_serve(app, host, port, stop_event=shutdown)
            finally:
                shutdown.set()
                ctrl_server.close()
                await ctrl_server.wait_closed()
                if control_sock.exists():
                    with suppress(OSError):
                        control_sock.unlink()
                for bg in (posture_task, health_task):
                    bg.cancel()
                    with suppress(asyncio.CancelledError):
                        await bg
        finally:
            bind_runtime(None)
            bind_audit_sources(None)
            bind_eval_root(None)
            await rt.close()
    finally:
        await store.stop()
        store.close()
    return EXIT_OK


def main(env: Mapping[str, str] | None = None) -> int:
    """Install the egress guard, start Coordinator/FastAPI, and run until shutdown."""
    try:
        return asyncio.run(serve(os.environ if env is None else env))
    except _Refused as exc:
        sys.stderr.write(_PREFIX + str(exc) + "\n")
        return EXIT_REFUSED


if __name__ == "__main__":
    raise SystemExit(main())
