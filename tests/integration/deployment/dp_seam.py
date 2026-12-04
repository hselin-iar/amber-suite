"""Seam rig for core/llm and core/fetch over the real guard (L4): manifests and the class
registry are written to a temp config and loaded with the real loaders; the guard writes
through a real `ChainWriter` (mirror-only, tests only); the remote end is a recording
`httpx.MockTransport`. Synthetic data only."""

from __future__ import annotations

import json
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, cast

import httpx
import yaml
from pydantic import TypeAdapter

from amber.core.contract.tasks.deployment import AllowEntry, CallerId, ModelEntry
from amber.deployment import call_context, http_client_factory
from amber.deployment.classify import classify
from amber.deployment.config import (
    ClassPolicy,
    HybridRedactionTable,
    LogPolicy,
    load_class_registry,
    load_profile_file,
)
from amber.deployment.egress import EgressGuard
from amber.deployment.egress_log import ChainWriter
from amber.deployment.egress_types import RunRecord
from amber.deployment.guard.client import GetHttpClient, GuardedClient
from amber.deployment.manifest import load_manifests
from amber.deployment.models import LoadedProfile
from amber.deployment.profile import build_view
from tests.unit.deployment.dp_helpers import CONFIG
from tests.unit.deployment.egress_fakes import (
    CANARIES,
    PATTERNS,
    PROFILE_HASH,
    SCANNER,
    FakeClock,
    FakeEmitter,
    FakeEvents,
    FakeHealth,
    FakeRuns,
    FakeWeights,
    rulepack,
)

_CALLER: TypeAdapter[CallerId] = TypeAdapter(CallerId)
RUN_ID = "run-1"
PROJECT_ID = "proj-1"
REGISTRY_ROWS: dict[str, Any] = {
    "item.qty": {"policy_class": "public", "basis": "synthetic"},
    "item.note": {"policy_class": "internal", "basis": "synthetic"},
    "query": {"policy_class": "public", "basis": "synthetic"},
}


def _ok(_request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, text="ok")


class Recorder:
    """The remote end: records every request that reaches it."""

    def __init__(self, handler: Callable[[httpx.Request], httpx.Response] | None = None) -> None:
        self.requests: list[httpx.Request] = []
        self._handler = handler or _ok

    def wrap(self, inner: httpx.MockTransport | None = None) -> httpx.MockTransport:
        def handle(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            if inner is not None:
                return inner.handle_request(request)
            return self._handler(request)

        return httpx.MockTransport(handle)


@dataclass
class SeamRig:
    guard: EgressGuard
    writer: ChainWriter
    mirror: Path
    emitter: FakeEmitter

    def rows(self) -> list[dict[str, Any]]:
        if not self.mirror.exists():
            return []
        return [json.loads(line) for line in self.mirror.read_text().splitlines()]

    def factory(self, inner: httpx.AsyncBaseTransport) -> Callable[[str, str], GuardedClient]:
        """A client factory in core's shape (`caller: str`): the caller is validated as a
        `CallerId` before the guarded factory sees it (12d wiring needs the same adapter)."""
        guarded: GetHttpClient = http_client_factory(inner=inner, guard=self.guard)

        def get_http_client(caller: str, purpose: str) -> GuardedClient:
            return guarded(_CALLER.validate_python(caller), purpose)

        return get_http_client


def build(
    tmp_path: Path,
    kind: str,
    *,
    manifests: Mapping[str, Sequence[Mapping[str, Any]]],
    models: Sequence[Mapping[str, Any]] | None = None,
    allowlist: Sequence[Mapping[str, Any]] = (),
    redaction: HybridRedactionTable | None = None,
) -> SeamRig:
    config = tmp_path / "config"
    (config / "egress_manifests").mkdir(parents=True)
    for caller, entries in manifests.items():
        manifest = {"specialist_id": caller, "version": "0.1.0", "entries": list(entries)}
        (config / "egress_manifests" / f"{caller}.yaml").write_text(yaml.safe_dump(manifest))
    registry_path = config / "class_registry.yaml"
    registry_path.write_text(
        yaml.safe_dump({"version": "seam-cr", "basis": "synthetic", "rows": REGISTRY_ROWS})
    )
    registry = load_class_registry(registry_path)
    base = load_profile_file(CONFIG / "profiles" / f"{kind}.yaml", defer_invariants=True)
    update: dict[str, Any] = {"allowlist": [AllowEntry.model_validate(e) for e in allowlist]}
    if models is not None:
        update["model_registry"] = [ModelEntry.model_validate(m) for m in models]
    file = base.model_copy(update=update)
    profile = LoadedProfile(
        file=file,
        hash=PROFILE_HASH,
        view=build_view(file, PROFILE_HASH),
        effective_allowlist=tuple(file.allowlist),
    )
    clock = FakeClock()
    mirror = tmp_path / "egress.jsonl"
    writer = ChainWriter(
        jsonl_path=mirror,
        policy=LogPolicy(local_fsync_interval_ms=0),
        clock=clock,
        repo=None,
        mirror_only=True,
    )
    emitter = FakeEmitter()
    guard = EgressGuard(
        profile,
        load_manifests(config / "egress_manifests"),
        partial(
            classify,
            registry=registry,
            policy=ClassPolicy(registry_version="seam-cr", free_text_doc_types=[]),
        ),
        writer,
        SCANNER,
        emitter,
        clock,
        FakeHealth(),
        FakeRuns(RunRecord(RUN_ID, PROJECT_ID, True)),
        FakeWeights(),
        FakeEvents(),
        rulepack=rulepack(),
        secret_patterns=PATTERNS,
        canaries=CANARIES,
        redaction=redaction,
    )
    return SeamRig(guard, writer, mirror, emitter)


def llm_context(**fields: Any) -> Any:
    """core/llm's `call_context` slot bound to the real `amber.deployment.call_context`."""
    return call_context(**fields)


@contextmanager
def fetch_context(
    *, caller: str, purpose: str, channel: str, call_kind: str, field_paths: tuple[str, ...]
) -> Generator[None]:
    """core/fetch's `CallContext` slot: the real `call_context` with this run's ids bound (the
    wiring binds them per run in 12d)."""
    with call_context(
        run_id=RUN_ID,
        request_id="req-1",
        correlation_id="corr-1",
        project_id=PROJECT_ID,
        scope_id="scope-a",
        caller=cast("CallerId", caller),
        channel=cast("Any", channel),
        call_kind=cast("Any", call_kind),
        purpose=purpose,
        field_paths=field_paths,
    ):
        yield
