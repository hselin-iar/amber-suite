"""Composition root: deployment profile to adapters (DOC3-overall §3.0).

Specialists never import this module (import-linter `specialists-core-public-names`). It holds:
the specialist import list (importing a package registers its specialist), the concrete run
handles behind the `RunContext` protocols (`ctx.events`, `ctx.blobs`, `ctx.findings`,
`ctx.registries`, `ctx.store`), the config view loaders, and `build_run_context`, which the
coordinator (A8) and direct calls use. `follow_up_parent` and `depth` are written here only from
the coordinator's arguments (R10); a direct call is `None` and `0`.
"""

from __future__ import annotations

import hashlib
import importlib
import itertools
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel

from amber.core.agent.budget import BudgetHandle, budget_for
from amber.core.contract.base import SpecialistId, TaskSize
from amber.core.contract.envelope import Access, Request
from amber.core.contract.events import (
    CORE_EVENT_PAYLOADS,
    DOMAIN_EVENT_PAYLOADS,
    RunEvent,
    TraceBlobRef,
)
from amber.core.contract.evidence import Evidence
from amber.core.contract.finding import Finding
from amber.core.contract.ids import canonical_json, digest26
from amber.core.contract.registries import DataClass
from amber.core.ports import BlobStore, Clock, EventSink, RegistrySource
from amber.core.specialist import (
    SPECIALISTS,
    BlobHandle,
    DocumentReader,
    EventHandle,
    FindingReader,
    JurisdictionView,
    ProfileView,
    RegistryReader,
    RulePackView,
    RunContext,
    SpecialistStore,
    VerifierHandle,
)
from amber.core.store.repos import EventContext, EvidenceRepo, FindingRepo, PendingEvent
from amber.core.store.scope import ScopeGuard

if TYPE_CHECKING:
    from amber.core.fetch.gateway import FetchGateway
    from amber.core.llm.gateway import LLMGateway
    from amber.core.store.engine import Store

__all__ = [
    "CONFIG_ROOT",
    "SPECIALIST_MODULES",
    "GuardedFindings",
    "Registries",
    "RunBlobs",
    "RunEvents",
    "StoreHandle",
    "build_run_context",
    "load_jurisdiction",
    "load_rulepack",
    "load_specialists",
    "sink_writer",
]

CONFIG_ROOT = Path(__file__).resolve().parents[3] / "config"

SPECIALIST_MODULES: tuple[str, ...] = (
    "amber.specialists.bid_leveling",
    "amber.specialists.compliance",
    "amber.specialists.schedule_risk",
    "amber.specialists.lead_time",
    "amber.specialists.prequal",
    "amber.specialists.product_discovery",
    "amber.specialists.vendor_discovery",
    "amber.specialists.reviewer",
    "amber.deployment",
)
"""Every specialist package; importing one runs its `@register_specialist` (§3.12 hot spot 6)."""


def load_specialists(modules: tuple[str, ...] = SPECIALIST_MODULES) -> dict[str, Any]:
    """Import the specialist packages; returns the registry (id -> class)."""
    for name in modules:
        importlib.import_module(name)
    return dict(SPECIALISTS)


# --- config views -------------------------------------------------------------------------------


def load_jurisdiction(profile_id: str, root: Path = CONFIG_ROOT) -> JurisdictionView:
    return JurisdictionView.load(root / "jurisdictions" / f"{profile_id}.yaml")


def load_rulepack(folder: str, root: Path = CONFIG_ROOT) -> RulePackView:
    """`config/rulepacks/<folder>.yaml`, or an empty view for a specialist without one yet."""
    path = root / "rulepacks" / f"{folder}.yaml"
    return RulePackView.load(path) if path.exists() else RulePackView.empty(folder)


# --- ctx.events -----------------------------------------------------------------------------------


def sink_writer(sink: EventSink) -> Callable[[PendingEvent], RunEvent]:
    """Number events per run and append them to an `EventSink` (tests, in-memory runs). A
    store-backed run writes through `RunEventRepo.enqueue` instead, which numbers in the writer."""
    counters: dict[str, itertools.count[int]] = {}

    def write(pending: PendingEvent) -> RunEvent:
        seq = next(counters.setdefault(pending.run_id, itertools.count(1)))
        payload = dict(pending.payload)
        event = RunEvent(
            event_id="EV-" + digest26([pending.run_id, seq]),
            seq=seq,
            run_id=pending.run_id,
            request_id=pending.request_id,
            correlation_id=pending.correlation_id,
            parent_run_id=pending.parent_run_id,
            span_id=pending.span_id,
            parent_span_id=pending.parent_span_id,
            node_id=pending.node_id,
            edge_id=pending.edge_id,
            specialist=pending.specialist,
            step_id=pending.step_id,
            ts=pending.ts,
            kind=pending.kind,
            payload=payload,
            payload_hash=hashlib.sha256(canonical_json(payload).encode()).hexdigest(),
            actor=pending.actor,
            scope_id=pending.scope_id,
        )
        sink.append(event)
        return event

    return write


@dataclass(frozen=True)
class RunEvents:
    """`ctx.events`. A specialist emits core kinds and its own `domain.<id>.*` kinds only; the
    payload is validated against the kind's model before it is written."""

    context: EventContext
    write: Callable[[PendingEvent], object]

    def emit(self, kind: str, payload: Any, /) -> None:
        body: dict[str, Any] = (
            payload.model_dump(mode="json") if isinstance(payload, BaseModel) else dict(payload)
        )
        if kind.startswith("domain."):
            own = f"domain.{self.context.specialist}."
            if not kind.startswith(own):
                raise ValueError(f"{self.context.specialist} cannot emit {kind!r}")
            model = DOMAIN_EVENT_PAYLOADS.get(kind)
            if model is None:
                raise ValueError(f"domain event {kind!r} is not registered")
        else:
            model = CORE_EVENT_PAYLOADS.get(kind)
            if model is None:
                raise ValueError(f"unknown event kind {kind!r}")
        model.model_validate(body)
        self.write(self.context.event(kind, body))


# --- ctx.blobs ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RunBlobs:
    """`ctx.blobs`: TraceBlobs land in the run's write scope with their data_class."""

    store: BlobStore
    scope_id: str

    def put(self, data: bytes, *, data_class: DataClass) -> TraceBlobRef:
        return self.store.put(data, scope_id=self.scope_id, data_class=data_class)

    def get(self, ref: str) -> bytes:
        return self.store.get(ref)


# --- ctx.findings ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class GuardedFindings:
    """`ctx.findings`: scope-checked and price-redacted by the store guard; `allowlist` limits a
    finding type's `payload` to the named keys for this reader (types not listed pass whole)."""

    repo: FindingRepo
    guard: ScopeGuard
    allowlist: Mapping[str, frozenset[str]] = field(default_factory=lambda: {})
    evidence_repo: EvidenceRepo | None = None
    """Backs `evidence()` (CR-DOC3-reviewer_challenger-02); None: nothing is readable (KeyError)."""

    def _allow(self, finding: Finding) -> Finding:
        keys = self.allowlist.get(finding.type)
        if keys is None:
            return finding
        return finding.model_copy(
            update={"payload": {k: v for k, v in finding.payload.items() if k in keys}}
        )

    def get(self, finding_id: str) -> Finding:
        return self._allow(self.repo.get(self.guard, finding_id))

    def for_result(self, result_id: str) -> list[Finding]:
        return [self._allow(f) for f in self.repo.for_result(self.guard, result_id)]

    def evidence(self, evidence_id: str) -> Evidence:
        """`FindingEvidenceReader.evidence`: scope-checked and price-redacted by the same guard."""
        if self.evidence_repo is None:
            raise KeyError(evidence_id)
        return self.evidence_repo.get(self.guard, evidence_id)


# --- ctx.registries -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Registries:
    """`ctx.registries`: registry snapshot sources by `source_id`."""

    by_id: Mapping[str, RegistrySource]

    def sources(self) -> list[str]:
        return sorted(self.by_id)

    async def query(self, source_id: str, query: Mapping[str, str]) -> list[Mapping[str, Any]]:
        source = self.by_id.get(source_id)
        if source is None:
            raise KeyError(f"no registry source {source_id!r} is wired for this run")
        return await source.query(query)


# --- ctx.store ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class StoreHandle:
    """`ctx.store`: repositories bound to the run's store; every repo method takes `guard`."""

    store: Store
    guard: ScopeGuard
    write_scope: str

    def repo[R](self, repo_type: Callable[..., R]) -> R:
        return repo_type(self.store)


# --- RunContext -----------------------------------------------------------------------------------


def run_id_for(request: Request, specialist_id: str, tool: str, attempt: int = 1) -> str:
    return "RUN-" + digest26([request.request_id, specialist_id, tool, attempt])


def build_run_context(
    *,
    request: Request,
    specialist_id: SpecialistId,
    tool: str,
    size: TaskSize,
    mode: Literal["agentic", "pipeline"],
    access: Access,
    scope_ids: frozenset[str],
    profile: ProfileView,
    jurisdiction: JurisdictionView,
    rulepack: RulePackView,
    clock: Clock,
    llm: LLMGateway,
    docs: DocumentReader,
    findings: FindingReader,
    store: SpecialistStore,
    registries: RegistryReader,
    events: EventHandle,
    blobs: BlobHandle,
    verifier: VerifierHandle,
    fetch: FetchGateway | None = None,
    budget: BudgetHandle | None = None,
    run_id: str | None = None,
    follow_up_parent: SpecialistId | None = None,
    depth: int = 0,
) -> RunContext:
    """The one place a RunContext is made. `access` overwrites whatever the caller sent in
    `request.access` (CR-bid_leveling-01); the budget defaults to the profile's caps for `size`.
    `follow_up_parent` and `depth` come only from the coordinator (R10): a follow-up child has
    depth 1 and its parent's id, which is also `request.caller`; depth 2 is refused."""
    if depth not in (0, 1):
        raise ValueError(f"handoff depth {depth} is refused (R10: direct 0, follow-up child 1)")
    if (depth == 1) != (follow_up_parent is not None):
        raise ValueError("follow_up_parent is set exactly when depth is 1")
    if follow_up_parent is not None and request.caller != follow_up_parent:
        raise ValueError("on a follow-up run request.caller is the parent specialist id")
    request = request.model_copy(update={"access": access})
    return RunContext(
        run_id=run_id or run_id_for(request, specialist_id, tool),
        request=request,
        specialist_id=specialist_id,
        tool=tool,
        size=size,
        mode=mode,
        access=access,
        scope_ids=frozenset(scope_ids),
        profile=profile,
        jurisdiction=jurisdiction,
        rulepack=rulepack,
        clock=clock,
        budget=budget or BudgetHandle(budget_for(size, profile.max_budgets), clock=clock),
        llm=llm,
        docs=docs,
        findings=findings,
        store=store,
        fetch=fetch,
        registries=registries,
        events=events,
        blobs=blobs,
        verifier=verifier,
        follow_up_parent=follow_up_parent,
        depth=depth,
    )
