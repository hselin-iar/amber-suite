"""A `DeploymentRuntime` over a writable copy of the shipped config, a real store and a
recording inner transport (synthetic data only). Used by the runtime unit tests and the
core/wiring seam tests (tests/integration/deployment/test_seam_wiring.py)."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from amber.core.store import Store, open_store, sqlite_url
from amber.deployment import http_client_factory
from amber.deployment.egress import EgressGuard
from amber.deployment.guard.client import GetHttpClient
from amber.deployment.runtime import DeploymentRuntime, build_runtime
from tests.unit.deployment.dp_helpers import copy_config, read, write
from tests.unit.deployment.egress_fakes import FakeClock

CORE_SUBNET = "172.30.20.0/24"
PROBE_SHA = "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"
"""sha256 in tests/fixtures/deployment/probe_llm.json; the `small` entry is set to it."""
FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "deployment"


@asynccontextmanager
async def opened_store(tmp_path: Path) -> AsyncGenerator[Store]:
    store = await open_store(sqlite_url(tmp_path / "amber.db"))
    try:
        yield store
    finally:
        await store.stop()
        store.close()


def _ok(_request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, text="ok")


class Remote:
    """The far side of the guarded transport: `/health` answers `health_status`; any other
    request goes to `handler`. `requests` records every request that arrived."""

    def __init__(self, handler: Callable[[httpx.Request], httpx.Response] | None = None) -> None:
        self.requests: list[httpx.Request] = []
        self.health_status = 200
        self._handler = handler or _ok

    def transport(self) -> httpx.MockTransport:
        def handle(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            if request.url.path == "/health":
                return httpx.Response(self.health_status, json={"status": "ok"})
            return self._handler(request)

        return httpx.MockTransport(handle)


@dataclass
class Rig:
    rt: DeploymentRuntime
    remote: Remote
    clock: FakeClock

    def rows(self) -> list[dict[str, Any]]:
        mirror = self.rt.logs_dir / "egress.jsonl"
        return [json.loads(line) for line in mirror.read_text().splitlines()]


def config_root(tmp_path: Path) -> Path:
    """A copy of the shipped config: `small` in `private` serves verifiable weights (the
    probe fixture's hash), every other private alias keeps the zero placeholder."""
    root = copy_config(tmp_path)
    path = root / "profiles" / "private.yaml"
    data = read(path)
    for entry in data["model_registry"]:
        if entry["alias"] == "small":
            entry["weights_sha256"] = "sha256:" + PROBE_SHA
            entry["file_name"] = "model.gguf"
    write(path, data)
    return root


def write_probe(probe_dir: Path, clock: FakeClock) -> None:
    probe = json.loads((FIXTURES / "probe_llm.json").read_text())
    probe["ts"] = clock.now().isoformat().replace("+00:00", "Z")
    probe_dir.mkdir(parents=True, exist_ok=True)
    (probe_dir / "llm.json").write_text(json.dumps(probe))


def build(
    tmp_path: Path,
    store: Store,
    *,
    kind: str = "private",
    root: Path | None = None,
    remote: Remote | None = None,
    core_subnet: str | None = CORE_SUBNET,
) -> Rig:
    root = root or config_root(tmp_path)
    remote = remote or Remote()
    clock = FakeClock()
    write_probe(tmp_path / "probes", clock)
    inner = remote.transport()

    def factory(guard: EgressGuard) -> GetHttpClient:
        return http_client_factory(inner=inner, guard=guard)

    rt = build_runtime(
        profile_path=root / "profiles" / f"{kind}.yaml",
        store=store,
        logs_dir=tmp_path / "logs",
        probe_dir=tmp_path / "probes",
        hostfacts_dir=tmp_path / "hostfacts",
        core_subnet=core_subnet,
        clock=clock,
        client_factory=factory,
    )
    return Rig(rt, remote, clock)
