"""The deployment runtime: the egress guard and what it needs, composed once per process from a
profile file (DOC3-private_deployment §P.3.2 install and wiring, §P.12 `core/wiring.py` row).

Drift from the §P.1 tree (PP-16, recorded for the next DOC3 update): §P.1 has no module for the
composition. It lives here, so `core/wiring.py` only receives a built `DeploymentRuntime` and
injects its client factory and call contexts into `LLMGateway` and `HttpFetch`; core never
assembles deployment internals.

- `build_runtime(...)`: profile (`load_profile` over a store-backed `DecisionSource`), manifests,
  class registry, scanner, `ChainWriter` on `<logs_dir>/egress.jsonl`, `StoreSecurityEventSink`,
  `ProbeFileWeights` and `ProbeHealth` (max age = rule pack `posture.probe_max_age_s`), the
  `egress.decision` emitter adapter and the run registry, then the `EgressGuard`. Nothing is
  installed: `install_runtime(rt)` installs the guard and the socket hook (both once per process).
- `bind_runtime` / `current_runtime`: the runtime specialist code (`check_profile`) reads.
- Call contexts: `llm_call_context` (core/llm passes every field; the caller is validated as a
  `CallerId`) and `fetch_call_context(run)` (core/fetch passes no run ids; they are bound per run).
  The real `call_context` sets `amber_egress_call_context`, which only the guarded transport reads,
  so a gateway gets this runtime's client factory and call context together, never one of them.
- PD-13 health poller: `poll_health()` runs one `ProbeHealth.poll()` under a call context of caller
  `deployment`, purpose `health.poll`, on the deployment system run; the guard allows it only
  through `config/egress_manifests/deployment.yaml`. The transport has no exemption.
- `ModelUses`: the models each run's calls were answered by (`core/wiring` passes
  `record_model_use` to `LLMGateway`), with the probe-verified weights hash seen at use time.
- `run_ended(run_id)`: the run is no longer active, the chain is flushed and the security-event
  sink drained, lost `egress.decision` events are raised, and its system artefacts are released.
  `close()`: the same flush and drain for the whole process.
"""

from __future__ import annotations

import asyncio
import ipaddress
import threading
from collections import deque
from collections.abc import Callable, Generator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from functools import partial
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

from pydantic import TypeAdapter
from sqlalchemy import select

from amber.core.contract.decisions import HumanDecision
from amber.core.contract.envelope import OpenItem
from amber.core.contract.events import EgressDecisionPayload
from amber.core.contract.registries import RoleAlias
from amber.core.contract.tasks.deployment import (
    CallChannel,
    CallerId,
    CallIntent,
    CallKind,
    Decision,
    ModelEntry,
)
from amber.core.ports import Clock
from amber.core.specialist import EventHandle
from amber.core.store import schema as t
from amber.core.store.engine import Store
from amber.core.store.repos.deployment import SecurityEventRepo
from amber.core.store.repos.shared import EgressLogRepo
from amber.deployment import artefacts, egress
from amber.deployment.classify import classify
from amber.deployment.config import (
    CanarySet,
    DeploymentRulePack,
    load_canary_set,
    load_class_registry,
    load_hybrid_redaction,
    load_rulepack,
    load_secret_patterns,
)
from amber.deployment.egress import EgressGuard, scanner_posture
from amber.deployment.egress_log import ChainWriter
from amber.deployment.egress_types import RunRecord, ScannerPosture
from amber.deployment.guard.client import (
    HEALTH_CALLER,
    HEALTH_PATH,
    HEALTH_PURPOSE,
    HEALTH_RUN_ID,
    SYSTEM_RUN_PREFIX,
    GetHttpClient,
    GuardedClient,
    http_client_factory,
)
from amber.deployment.guard.context import CallContext, call_context
from amber.deployment.guard.socket_hook import SocketMode, install_socket_guard
from amber.deployment.local.serving import ProbeFileWeights, ProbeHealth
from amber.deployment.manifest import load_manifests
from amber.deployment.models import LoadedProfile
from amber.deployment.profile import load_profile
from amber.deployment.scan import OutputScanner
from amber.deployment.security_events import StoreSecurityEventSink

__all__ = [
    "DEPLOYMENT_SCOPE",
    "HEALTH_PURPOSE",
    "HEALTH_RUN",
    "ActiveRuns",
    "ClientFactory",
    "CoreSubnetInvalid",
    "CoreSubnetMissing",
    "DeploymentRuntime",
    "FetchCallContext",
    "ModelUse",
    "ModelUses",
    "RunBinding",
    "RunDecisionEmitter",
    "StoreDecisionSource",
    "WallClock",
    "bind_runtime",
    "build_runtime",
    "current_runtime",
    "health_urls",
    "install_runtime",
]

EGRESS_LOG_FILE = "egress.jsonl"
PROBE_MAX_AGE_KEY = "posture.probe_max_age_s"
HEALTH_POLL_KEY = "limits.health_poll_s"
DEPLOYMENT_SCOPE = "SYS-deployment"
"""The install scope: the health system run's project and scope, and the only scope profile,
endpoint and model approvals are read from (`StoreDecisionSource`)."""

_CALLER: TypeAdapter[CallerId] = TypeAdapter(CallerId)
_CHANNEL: TypeAdapter[CallChannel] = TypeAdapter(CallChannel)
_KIND: TypeAdapter[CallKind] = TypeAdapter(CallKind)

ClientFactory = Callable[[EgressGuard], GetHttpClient]
"""How the runtime gets its guarded client factory for its guard (tests pass an inner transport
through `http_client_factory(inner=..., guard=guard)`)."""


class FetchCallContext(Protocol):
    """core/fetch's `CallContext` slot (`amber.core.fetch.fetch_http.CallContext`)."""

    def __call__(
        self,
        *,
        caller: str,
        purpose: str,
        channel: str,
        call_kind: str,
        field_paths: tuple[str, ...],
    ) -> AbstractContextManager[None]: ...


class CoreSubnetMissing(ValueError):
    """`private` runs the strict socket hook, which needs the compose network's subnet to let
    the api reach `llm` and `checker` (AMBER_CORE_SUBNET); without it the runtime refuses."""


class CoreSubnetInvalid(ValueError):
    """AMBER_CORE_SUBNET is not a network CIDR (e.g. host bits set, `172.30.20.1/24`)."""


# --- clock and decisions --------------------------------------------------------------------------


class WallClock:
    """The process clock of the runtime (UTC)."""

    def now(self) -> datetime:
        return datetime.now(UTC)

    def today(self) -> date:
        return self.now().date()


class StoreDecisionSource:
    """`profile.DecisionSource` over the store's append-only `human_decision` table: a decision
    by id, written under `DEPLOYMENT_SCOPE`. Decision ids are chosen by whoever writes the
    decision (`HumanDecision.decision_id` is a plain string; nothing mints it), so a decision
    written in a project scope never answers for a profile, endpoint or model. Read only."""

    def __init__(self, store: Store) -> None:
        self._store = store

    def get(self, decision_id: str) -> HumanDecision | None:
        query = select(t.human_decision).where(
            t.human_decision.c.decision_id == decision_id,
            t.human_decision.c.scope_id == DEPLOYMENT_SCOPE,
        )
        with self._store.read() as conn:
            row = conn.execute(query).mappings().first()
        if row is None:
            return None
        return HumanDecision.model_validate({k: v for k, v in row.items() if k != "scope_id"})


# --- runs and egress.decision ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RunBinding:
    """The run ids core/fetch's call context does not carry; bound per run by the wiring."""

    run_id: str
    request_id: str
    correlation_id: str
    project_id: str
    scope_id: str
    node_id: str | None = None


HEALTH_RUN = RunBinding(
    run_id=HEALTH_RUN_ID,
    request_id=HEALTH_RUN_ID,
    correlation_id=HEALTH_RUN_ID,
    project_id=DEPLOYMENT_SCOPE,
    scope_id=DEPLOYMENT_SCOPE,
)
"""The process-lifetime system run the health poller's calls carry (PD-1 needs an active run);
registered at build, never ended. The guarded transport refuses it to any caller and purpose
but `deployment` / `health.poll` (PD-1)."""


class ActiveRuns:
    """`RunRegistry` (PD-1) of the runs the coordinator started. Any run id is accepted as given,
    so a node run (`RUN-<h(root, node)>`, core/coordinator/scheduler.py) is registered like a root
    run. A run may carry the `EventHandle` its `egress.decision` events go to."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._runs: dict[str, RunRecord] = {}
        self._events: dict[str, EventHandle] = {}

    def start(self, run_id: str, project_id: str, *, events: EventHandle | None = None) -> None:
        """Raises ValueError for a `SYS-` run id: system runs are registered by the runtime."""
        if run_id.startswith(SYSTEM_RUN_PREFIX):
            raise ValueError(f"{run_id}: system runs are registered by the runtime only")
        self._register(run_id, project_id, events)

    def _start_system(self, run: RunBinding) -> None:
        self._register(run.run_id, run.project_id, None)

    def _register(self, run_id: str, project_id: str, events: EventHandle | None) -> None:
        with self._lock:
            self._runs[run_id] = RunRecord(run_id, project_id, True)
            if events is not None:
                self._events[run_id] = events

    def end(self, run_id: str) -> None:
        """The run and its event handle are forgotten: a later call on it is refused by PD-1
        with NO_CALL_CONTEXT, as for any run that is not active. Its seq range and model uses
        stay (`RunDecisionEmitter`, `ModelUses`): run facts are asked for after the run ends."""
        with self._lock:
            self._runs.pop(run_id, None)
            self._events.pop(run_id, None)

    def get(self, run_id: str) -> RunRecord | None:
        with self._lock:
            return self._runs.get(run_id)

    def events_for(self, run_id: str | None) -> EventHandle | None:
        if run_id is None:
            return None
        with self._lock:
            return self._events.get(run_id)


class RunDecisionEmitter:
    """`DecisionEmitter`: the guard is per process, events are per run, so a committed decision
    goes to the `EventHandle` its run registered. A run without one (the health system run, a
    refusal with no run) emits nothing; its row is in the chain either way. The SSE stream
    batches the frames (A-DP-6, `core/events/sse.py`).

    The row is committed before the event is written, so a failed event write must not fail the
    caller's request: it is recorded in `failures` and re-raised by `raise_failures` at the run's
    end or at shutdown (no silent drop). `seq_range(run_id)` is the first and last chain seq of
    every committed row of the run, with or without an event handle."""

    MAX_FAILURES = 16

    def __init__(self, runs: ActiveRuns) -> None:
        self._runs = runs
        self._lock = threading.Lock()
        self._failed: dict[str, BaseException] = {}
        self._history: deque[tuple[str, str]] = deque(maxlen=self.MAX_FAILURES)
        self._seqs: dict[str, tuple[int, int]] = {}

    @property
    def failures(self) -> tuple[tuple[str, str], ...]:
        """`(run_id, exception type name)` of the last `MAX_FAILURES` failed event writes."""
        with self._lock:
            return tuple(self._history)

    def seq_range(self, run_id: str) -> tuple[int, int] | None:
        with self._lock:
            return self._seqs.get(run_id)

    def emit_decision(self, intent: CallIntent, decision: Decision) -> None:
        run_id = intent.run_id or None
        if run_id is None or decision.seq is None or decision.row_hash is None:
            return  # no run, or no committed row to mirror
        with self._lock:
            first, last = self._seqs.get(run_id, (decision.seq, decision.seq))
            self._seqs[run_id] = (min(first, decision.seq), max(last, decision.seq))
        events = self._runs.events_for(run_id)
        if events is None:
            return  # no run stream
        try:
            events.emit(
                "egress.decision",
                EgressDecisionPayload(
                    destination_class=decision.destination_class,
                    decision=decision.decision,
                    rule_id=decision.rule_id,
                    seq=decision.seq,
                    row_hash=decision.row_hash,
                ),
            )
        except Exception as exc:
            with self._lock:
                self._failed.setdefault(run_id, exc)
                self._history.append((run_id, type(exc).__name__))

    def raise_failures(self, run_id: str | None = None) -> None:
        """Raise the first failed event write of `run_id` (every run when None), once."""
        with self._lock:
            if run_id is None:
                failed = next(iter(self._failed.values()), None)
                self._failed.clear()
            else:
                failed = self._failed.pop(run_id, None)
        if failed is not None:
            raise failed


# --- models used by a run -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ModelUse:
    entry: ModelEntry
    weights_sha256: str | None
    """The probe-verified hash when the call was answered; None for CLOUD or unverified."""


class ModelUses:
    """What each run's model calls used. Kept for the life of the process: a replayed node is
    asked about after its run ended."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._runs: dict[str, set[tuple[str, str | None]]] = {}
        self._entries: dict[tuple[str, str], ModelEntry] = {}

    def record(self, run_id: str, entry: ModelEntry, weights_sha256: str | None) -> None:
        key = f"{entry.alias}/{entry.model_id}"
        with self._lock:
            self._entries[(run_id, key)] = entry
            self._runs.setdefault(run_id, set()).add((key, weights_sha256))

    def of(self, run_ids: Sequence[str]) -> list[ModelUse]:
        """The uses of these runs: CLOUD first, then by alias and model."""
        with self._lock:
            found = [
                (key, sha, self._entries[(run_id, key)])
                for run_id in run_ids
                for key, sha in self._runs.get(run_id, ())
            ]
        found.sort(key=lambda f: (f[2].location != "CLOUD", f[0], f[1] or ""))
        return [ModelUse(entry, sha) for _, sha, entry in found]


# --- the runtime ----------------------------------------------------------------------------------


def health_urls(profile: LoadedProfile) -> dict[str, str]:
    """`service -> http://<host>:<port>/health` for every LOCAL model service of the profile."""
    urls: dict[str, str] = {}
    for entry in profile.file.model_registry:
        if entry.location != "LOCAL":
            continue
        parts = urlsplit(entry.base_url)
        if not parts.hostname:
            continue
        port = parts.port or (443 if parts.scheme == "https" else 80)
        urls.setdefault(parts.hostname, f"{parts.scheme}://{parts.hostname}:{port}{HEALTH_PATH}")
    return urls


@dataclass(frozen=True)
class DeploymentRuntime:
    """Everything the guard runs on, built once per process by `build_runtime`. `check_profile`
    reads `profile`, `probe_dir`, `hostfacts_dir`, `health`, `weights`, `rulepack` and `clock`."""

    profile: LoadedProfile
    mode: SocketMode
    """Socket hook mode: `strict` for a `private` profile, `observe` otherwise."""
    guard: EgressGuard
    health: ProbeHealth
    weights: ProbeFileWeights
    probe_dir: Path
    hostfacts_dir: Path
    logs_dir: Path
    config_root: Path
    rulepack: DeploymentRulePack
    clock: Clock
    log: ChainWriter
    security_events: StoreSecurityEventSink
    runs: ActiveRuns
    emitter: RunDecisionEmitter
    core_subnet: str | None
    http_client: Callable[[str, str], GuardedClient]
    """`get_http_client` in core's shape (`caller: str`): the caller is validated as a
    `CallerId`, then the guarded factory of this runtime's guard makes the client."""
    health_client: GuardedClient
    scanner: OutputScanner
    """The PD-7/PD-11 scanner the guard uses; `guard_envelope` runs it too."""
    scanner_posture: ScannerPosture
    model_uses: ModelUses = field(default_factory=ModelUses)
    _closed: list[bool] = field(default_factory=lambda: [False], repr=False)

    # --- call contexts --------------------------------------------------------------------------

    def llm_call_context(
        self,
        *,
        run_id: str,
        request_id: str,
        correlation_id: str,
        project_id: str,
        scope_id: str,
        caller: str,
        channel: str,
        call_kind: str,
        purpose: str,
        field_paths: Sequence[str] = (),
        model_id: str | None = None,
        role_alias: str | None = None,
        prompt_tokens_est: int | None = None,
        max_output_tokens: int | None = None,
        span_id: str | None = None,
        node_id: str | None = None,
    ) -> AbstractContextManager[CallContext]:
        """core/llm's `call_context` slot: the real `call_context` with core's strings validated
        (`CallerId`, channel, call kind, role alias)."""
        return call_context(
            run_id=run_id,
            request_id=request_id,
            correlation_id=correlation_id,
            project_id=project_id,
            scope_id=scope_id,
            caller=_CALLER.validate_python(caller),
            channel=_CHANNEL.validate_python(channel),
            call_kind=_KIND.validate_python(call_kind),
            purpose=purpose,
            field_paths=field_paths,
            model_id=model_id,
            role_alias=RoleAlias(role_alias) if role_alias is not None else None,
            prompt_tokens_est=prompt_tokens_est,
            max_output_tokens=max_output_tokens,
            span_id=span_id,
            node_id=node_id,
        )

    def fetch_call_context(self, run: RunBinding) -> FetchCallContext:
        """core/fetch's `CallContext` slot for one run: core/fetch passes caller, purpose,
        channel, call kind and field paths; the run ids come from `run`."""

        @contextmanager
        def bound(
            *,
            caller: str,
            purpose: str,
            channel: str,
            call_kind: str,
            field_paths: tuple[str, ...],
        ) -> Generator[None]:
            with self.llm_call_context(
                run_id=run.run_id,
                request_id=run.request_id,
                correlation_id=run.correlation_id,
                project_id=run.project_id,
                scope_id=run.scope_id,
                caller=caller,
                channel=channel,
                call_kind=call_kind,
                purpose=purpose,
                field_paths=field_paths,
                node_id=run.node_id,
            ):
                yield

        return bound

    def local_model_healthy(self, entry: ModelEntry) -> bool:
        """`LLMGateway(health=...)`: the cached PD-13 health of the service behind a LOCAL entry,
        so a down local model is MODEL_UNAVAILABLE before any request (§3.7 invariant 2)."""
        return self.health.healthy(urlsplit(entry.base_url).hostname or "")

    def record_model_use(self, run_id: str, entry: ModelEntry) -> None:
        """`LLMGateway(on_use=...)`."""
        sha = self.weights.verified_hash(entry.alias) if entry.location == "LOCAL" else None
        self.model_uses.record(run_id, entry, sha)

    # --- PD-13 health poller --------------------------------------------------------------------

    async def poll_health(self) -> None:
        """One `ProbeHealth.poll()` round through the guard. An egress refusal propagates
        (`EgressBlocked`, a wiring fault): health then goes stale and PD-13 blocks local model
        calls."""
        with call_context(
            run_id=HEALTH_RUN.run_id,
            request_id=HEALTH_RUN.request_id,
            correlation_id=HEALTH_RUN.correlation_id,
            project_id=HEALTH_RUN.project_id,
            scope_id=HEALTH_RUN.scope_id,
            caller=HEALTH_CALLER,
            channel="guarded_client",
            call_kind="fetch",
            purpose=HEALTH_PURPOSE,
            field_paths=(),
        ):
            await self.health.poll()

    async def run_health_poller(self) -> None:
        """Poll every `limits.health_poll_s` until cancelled; ends with the first refusal."""
        interval = float(self.rulepack[HEALTH_POLL_KEY])
        while True:
            await self.poll_health()
            await asyncio.sleep(interval)

    # --- coordinator hooks (`hooks.py` calls them) ------------------------------------------------

    def open_items(self, run_id: str | None = None) -> tuple[OpenItem, ...]:
        """PD-4 `POLICY_DECISION_NEEDED` items the guard raised, for the coordinator to deliver."""
        return self.guard.open_items(run_id)

    async def run_ended(self, run_id: str) -> None:
        """End of a run: it is no longer active (PD-1), the chain's group rows are fsynced and
        its DB inserts awaited, and every security event is written. Raises `AuditUnavailable`
        (broken chain), the first lost security-event write, or the first lost `egress.decision`
        event write of the run. The run's system artefacts are released either way."""
        self.runs.end(run_id)
        try:
            await self._flush()
            self.emitter.raise_failures(run_id)
        finally:
            artefacts.release_run(run_id)

    async def close(self) -> None:
        """Shutdown: flush and drain as at a run end, close the health client, release the
        mirror. The store is the caller's."""
        if self._closed[0]:
            return
        self._closed[0] = True
        try:
            await self._flush()
            self.emitter.raise_failures()
        finally:
            await self.health_client.aclose()
            self.log.close()

    async def _flush(self) -> None:
        await self.log.flush()
        await self.security_events.drain()


class _DeferredGetter:
    """`ProbeHealth` takes its client at construction and the guard takes the health at
    construction: the poll client is made once the guard exists and set here before any poll."""

    def __init__(self) -> None:
        self.client: GuardedClient | None = None

    async def get(self, url: str) -> Any:
        if self.client is None:
            raise RuntimeError("the health client is set by build_runtime before any poll")
        return await self.client.get(url)


def _canaries(directory: Path) -> CanarySet:
    """The one canary set under `config/deployment/canaries/` (the guard takes one set)."""
    files = sorted(directory.glob("*.yaml"))
    if len(files) != 1:
        raise ValueError(f"{directory}: expected one canary set file, found {len(files)}")
    return load_canary_set(files[0])


def _default_factory(guard: EgressGuard) -> GetHttpClient:
    return http_client_factory(guard=guard)


def build_runtime(
    *,
    profile_path: Path,
    store: Store,
    logs_dir: Path,
    probe_dir: Path,
    hostfacts_dir: Path,
    core_subnet: str | None,
    clock: Clock | None = None,
    client_factory: ClientFactory | None = None,
) -> DeploymentRuntime:
    """Compose the guard from `profile_path` (`config/profiles/<id>.yaml`; the config root is
    two levels up, as `load_profile` reads it). `store` must be started (the chain writer and
    the security-event sink enqueue into it). Installs nothing. Raises `CoreSubnetInvalid` for
    a subnet that is not a CIDR network, `CoreSubnetMissing` for a `private` profile without
    `core_subnet`, `ProfileInvalidError` for a profile that fails
    its static invariants."""
    clock = clock or WallClock()
    config_root = profile_path.parent.parent
    profile = load_profile(
        profile_path, StoreDecisionSource(store), now=clock.now(), config_dir=config_root
    )
    mode: SocketMode = "strict" if profile.file.kind == "private" else "observe"
    if mode == "strict" and not core_subnet:
        raise CoreSubnetMissing("a private profile needs AMBER_CORE_SUBNET (the core network)")
    if core_subnet:
        try:
            ipaddress.ip_network(core_subnet)
        except ValueError as exc:
            raise CoreSubnetInvalid(f"AMBER_CORE_SUBNET={core_subnet!r}: {exc}") from exc
    deployment_dir = config_root / "deployment"
    rulepack = load_rulepack(config_root / "rulepacks" / "deployment.yaml")
    registry = load_class_registry(deployment_dir / "class_registry.yaml")
    patterns = load_secret_patterns(deployment_dir / "secret_patterns.yaml")
    canaries = _canaries(deployment_dir / "canaries")
    redaction = (
        load_hybrid_redaction(deployment_dir / "hybrid_redaction.yaml")
        if profile.file.kind == "hybrid"
        else None
    )
    scanner = OutputScanner(
        patterns,
        canaries,
        token_length=int(rulepack["limits.scanner_token_length"]),
        instruction_patterns=list(rulepack["limits.instruction_patterns"]),
    )
    max_age_s = float(rulepack[PROBE_MAX_AGE_KEY])
    log = ChainWriter(
        jsonl_path=logs_dir / EGRESS_LOG_FILE,
        policy=profile.file.log,
        clock=clock,
        repo=EgressLogRepo(store),
    )
    security_events = StoreSecurityEventSink(SecurityEventRepo(store))
    weights = ProbeFileWeights(probe_dir, profile.file.model_registry, clock, max_age_s)
    runs = ActiveRuns()
    runs._start_system(HEALTH_RUN)  # pyright: ignore[reportPrivateUsage]
    emitter = RunDecisionEmitter(runs)
    getter = _DeferredGetter()
    health = ProbeHealth(health_urls(profile), getter, clock, max_age_s)
    guard = EgressGuard(
        profile,
        load_manifests(config_root / "egress_manifests"),
        partial(classify, registry=registry, policy=profile.file.class_policy),
        log,
        scanner,
        emitter,
        clock,
        health,
        runs,
        weights,
        security_events,
        rulepack=rulepack,
        secret_patterns=patterns,
        canaries=canaries,
        redaction=redaction,
    )
    guarded = (client_factory or _default_factory)(guard)
    poll_client = guarded(HEALTH_CALLER, HEALTH_PURPOSE)
    getter.client = poll_client

    def get_http_client(caller: str, purpose: str) -> GuardedClient:
        return guarded(_CALLER.validate_python(caller), purpose)

    return DeploymentRuntime(
        profile=profile,
        mode=mode,
        guard=guard,
        health=health,
        weights=weights,
        probe_dir=probe_dir,
        hostfacts_dir=hostfacts_dir,
        logs_dir=logs_dir,
        config_root=config_root,
        rulepack=rulepack,
        clock=clock,
        log=log,
        security_events=security_events,
        runs=runs,
        emitter=emitter,
        core_subnet=core_subnet or None,
        http_client=get_http_client,
        health_client=poll_client,
        scanner=scanner,
        scanner_posture=scanner_posture(patterns, canaries),
    )


def install_runtime(rt: DeploymentRuntime) -> None:
    """Install `rt`'s guard (`egress.install`) and the socket hook in `rt.mode` with
    `rt.core_subnet`. Both are once per process: a second call raises RuntimeError. Everything
    that can fail on bad input was checked by `build_runtime`; the hook goes first, so a failed
    guard install leaves the strict hook in place (it never allows external egress on its own;
    `egress.check` then raises GuardNotInstalled), never a guard without the hook."""
    install_socket_guard(rt.profile, rt.mode, log=rt.log, core_subnet=rt.core_subnet)
    egress.install(rt.guard)


_bound: DeploymentRuntime | None = None
_BIND_LOCK = threading.Lock()


def bind_runtime(rt: DeploymentRuntime | None) -> None:
    """Make `rt` the process runtime `current_runtime()` returns (None unbinds)."""
    global _bound
    with _BIND_LOCK:
        _bound = rt


def current_runtime() -> DeploymentRuntime:
    """The bound runtime; raises RuntimeError when none is bound."""
    rt = _bound
    if rt is None:
        raise RuntimeError("no deployment runtime is bound (bind_runtime was not called)")
    return rt
