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
import logging
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

from pydantic import BaseModel

from amber.core.agent.budget import BudgetHandle, budget_for
from amber.core.contract.base import SpecialistId, TaskSize
from amber.core.contract.envelope import Access, Envelope, Request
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
from amber.core.registry_snapshot import SAM_EXCLUSIONS, load_registered_sam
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
    from amber.core.fetch.fetch_http import HostPacer, HttpFetch
    from amber.core.fetch.gateway import FetchGateway
    from amber.core.llm.gateway import LLMGateway
    from amber.core.llm.models import ModelsFile
    from amber.core.store.engine import Store
    from amber.deployment import DeploymentRuntime
    from amber.deployment.runtime import RunBinding

__all__ = [
    "CONFIG_ROOT",
    "SPECIALIST_MODULES",
    "GuardedFindings",
    "ProductionRunWiring",
    "Registries",
    "RunBlobs",
    "RunEvents",
    "StoreHandle",
    "build_http_fetch",
    "build_llm_gateway",
    "build_run_context",
    "load_jurisdiction",
    "load_rulepack",
    "load_specialists",
    "sink_writer",
]

PROFILE_PATH_ENV = "AMBER_PROFILE_PATH"


def _config_root() -> Path:
    """Two levels above `AMBER_PROFILE_PATH` (`<root>/profiles/<id>.yaml`, as `load_profile`
    reads it), so an installed image finds its mounted config; else the repo's `config/`."""
    profile_path = os.environ.get(PROFILE_PATH_ENV)
    if profile_path:
        return Path(profile_path).resolve().parent.parent
    return Path(__file__).resolve().parents[3] / "config"


CONFIG_ROOT = _config_root()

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


# --- guarded HTTP (DOC3-private_deployment §P.12; A12 12d) ---------------------------------------

GUARDED_PROFILES = frozenset({"private", "hybrid"})
"""Profiles whose model calls never run on the A5 allow-all egress stub."""


def build_llm_gateway(
    models: ModelsFile,
    profile_id: str,
    *,
    runtime: DeploymentRuntime | None = None,
    environ: Mapping[str, str] | None = None,
    retries: int = 0,
) -> LLMGateway:
    """`ctx.llm`. With a deployment runtime every request goes through its egress guard (its
    client factory and call context, injected together) and a LOCAL alias whose service is not
    healthy is MODEL_UNAVAILABLE before any request. Without one the A5 allow-all egress stub
    stays, which is refused for a `private` or `hybrid` profile (by id, or any profile with a
    LOCAL entry) and once a guard is installed
    (RuntimeError): those must never fall back to the stub."""
    from amber.core.llm.gateway import LLMGateway

    if runtime is None:
        from amber.deployment import GuardNotInstalled, installed

        entries = models.profiles.get(profile_id, {}).values()
        if profile_id in GUARDED_PROFILES or any(e.location == "LOCAL" for e in entries):
            raise RuntimeError(
                f"profile {profile_id!r} needs the deployment runtime (egress guard)"
            )
        try:
            installed()
        except GuardNotInstalled:
            return LLMGateway(models, profile_id, environ=environ, retries=retries)
        raise RuntimeError("an egress guard is installed: pass its deployment runtime")
    return LLMGateway(
        models,
        profile_id,
        get_http_client=runtime.http_client,
        call_context=runtime.llm_call_context,
        health=runtime.local_model_healthy,
        on_use=runtime.record_model_use,
        environ=environ,
        retries=retries,
    )


def build_http_fetch(
    runtime: DeploymentRuntime, run: RunBinding, *, caller: str, pacer: HostPacer
) -> HttpFetch:
    """core/fetch's HTTP client for one run of `caller`, through the runtime's egress guard;
    core/fetch's call context carries no run ids, so `run` binds them."""
    from amber.core.fetch.fetch_http import HttpFetch

    return HttpFetch(runtime.http_client, runtime.fetch_call_context(run), pacer, caller=caller)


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


# --- production RunWiring -------------------------------------------------------------------------

_RULEPACK_FOLDERS: dict[str, str] = {
    "bid_leveling": "bid_leveling",
    "spec_submittal_compliance": "compliance",
    "schedule_delivery_risk": "schedule_risk",
    "lead_time_prediction": "lead_time",
    "vendor_prequalification": "prequal",
    "product_discovery": "product_discovery",
    "vendor_discovery": "vendor_discovery",
    "reviewer_challenger": "reviewer",
    "private_deployment": "deployment",
}
_DEFAULT_REGISTRY_SOURCES: tuple[str, ...] = (
    "sam_exclusions",
    "synthetic_vendor_discovery",
    "doe_oe_transformer_supply_2024",
    "bls_ppi",
    "energystar_ups",
)


def _models_for_runtime(
    config_dir: Path, runtime: DeploymentRuntime | None, profile_id: str
) -> ModelsFile:
    """`models.yaml`, plus the runtime profile's model registry when models.yaml has no block for
    the active profile. An entry whose provider has no capabilities block in models.yaml is left
    out (its alias is MODEL_UNAVAILABLE): capabilities are never invented."""
    from amber.core.llm.models import ModelsFile, load_models

    models = load_models(config_dir / "models.yaml")
    if runtime is None or profile_id in models.profiles:
        return models
    profile_entries = {
        e.alias: e for e in runtime.profile.file.model_registry if e.provider in models.capabilities
    }
    return ModelsFile(
        version=models.version,
        capabilities=dict(models.capabilities),
        costs=list(models.costs),
        profiles={**models.profiles, profile_id: profile_entries},
    )


def _source_policies(config_dir: Path) -> dict[str, Any]:
    from urllib.parse import urlsplit

    import yaml

    from amber.core.fetch.terms import SourcePolicy

    path = config_dir / "sources.yaml"
    if not path.is_file():
        return {}
    raw_obj: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw_obj, dict):
        return {}
    raw = cast("dict[Any, Any]", raw_obj)
    policies: dict[str, SourcePolicy] = {}

    def walk(node: Mapping[Any, Any], source_id: str) -> None:
        url = node.get("url")
        if isinstance(url, str) and url:
            host = (urlsplit(url).hostname or "").lower().rstrip(".")
            if host and host not in policies:
                storage = node.get("storage_allowed", False)
                storage_allowed: Literal[True, False, "transient"] = (
                    "transient"
                    if storage == "transient"
                    else bool(storage == "snapshot" or storage is True)
                )
                policies[host] = SourcePolicy.model_validate(
                    {
                        "host": host,
                        "source_id": source_id,
                        "terms_checked_at": node.get("terms_checked_at"),
                        "automation_allowed": node.get("automation_allowed") is True,
                        "storage_allowed": storage_allowed,
                        "benchmark_allowed": node.get("benchmark_allowed") is True,
                    }
                )
        for key, child in node.items():
            if isinstance(child, dict):
                walk(cast("Mapping[Any, Any]", child), str(key))

    walk(raw, "sources")
    return policies


class ProductionRunWiring:
    """Production `RunWiring` composing store-backed adapters, guarded LLM & fetch, and
    deployment runtime profile view (DOC3-overall §3.0, §3.9)."""

    def __init__(
        self,
        *,
        store: Store,
        runtime: DeploymentRuntime | None = None,
        config_dir: Path = CONFIG_ROOT,
        data_dir: Path,
        snapshots_dir: Path | None = None,
        clock: Clock | None = None,
        active_profile_id: str | None = None,
        registry_source_ids: tuple[str, ...] = _DEFAULT_REGISTRY_SOURCES,
        llm_retries: int = 0,
    ) -> None:
        from datetime import UTC, datetime

        from amber.core.evidence import DocumentReader
        from amber.core.ingest import OriginalStore, load_ingest_config
        from amber.core.store import (
            StoreBlobStore,
            StoreDocumentRepoPort,
            StoreSnapshotRegistrySource,
        )
        from amber.core.store import schema as st

        load_specialists()

        class _WallClock:
            def now(self) -> datetime:
                return datetime.now(UTC)

            def today(self):  # type: ignore[no-untyped-def]
                return self.now().date()

        self._store = store
        self._runtime = runtime
        self._config_dir = config_dir
        self._data_dir = data_dir
        self._snapshots_dir = snapshots_dir
        self._clock: Clock = clock or (runtime.clock if runtime is not None else _WallClock())
        self._profile_id = active_profile_id or (
            runtime.profile.file.profile_id if runtime is not None else "cloud"
        )
        self._blob_store = StoreBlobStore(store, self._clock)
        self._docs_repo = StoreDocumentRepoPort(store)
        originals_dir = data_dir / "originals"
        originals_dir.mkdir(parents=True, exist_ok=True)
        self._originals = OriginalStore(originals_dir)
        self._ingest_config = load_ingest_config(config_dir / "ingest.yaml")
        self._document_reader_cls = DocumentReader
        self._scope_table = st.scope

        models = _models_for_runtime(config_dir, runtime, self._profile_id)
        self._llm = build_llm_gateway(
            models, self._profile_id, runtime=runtime, retries=llm_retries
        )
        self._registries = Registries(
            {
                sid: StoreSnapshotRegistrySource(store, source_id=sid, snapshots_dir=snapshots_dir)
                for sid in registry_source_ids
            }
        )
        self._policies = _source_policies(config_dir)

    @property
    def clock(self) -> Clock:
        return self._clock

    def profile(self, profile_id: str) -> ProfileView:
        if self._runtime is not None and profile_id == self._runtime.profile.file.profile_id:
            return self._runtime.profile.view
        raise KeyError(f"profile {profile_id!r} is not active in this process")

    def scopes(self, request: Request, access: Access) -> frozenset[str]:
        _ = access
        from sqlalchemy import select

        found = {request.project_id}
        with self._store.read() as conn:
            rows = conn.execute(
                select(self._scope_table.c.scope_id).where(
                    self._scope_table.c.project_id == request.project_id
                )
            )
            for row in rows:
                found.add(str(row.scope_id))
        return frozenset(found)

    def mode(self, specialist_id: str, profile: ProfileView) -> Literal["agentic", "pipeline"]:
        """Pipeline for the private-deployment tools (R-DP-1: they refuse any other mode) and
        under `eval_mode: pipeline`; agentic otherwise."""
        if specialist_id == "private_deployment" or profile.flags.get("eval_mode") == "pipeline":
            return "pipeline"
        return "agentic"

    async def record_envelope(self, request: Request, access: Access, env: Envelope) -> None:
        """Persist each completed specialist envelope so downstream readers (including
        `reviewer_challenger` via `ctx.findings`) can read its findings and evidence."""
        from sqlalchemy import select

        from amber.core.store import ResultRepo, ScopeGuard
        from amber.core.store import schema as st

        with self._store.read() as conn:
            seen = conn.execute(
                select(st.result.c.result_id).where(st.result.c.result_id == env.result_id)
            ).first()
        if seen is not None:
            return
        guard = ScopeGuard(scope_ids=self.scopes(request, access), price_view=access.price_view)
        await ResultRepo(self._store).save(guard, request.project_id, env)

    def context(
        self,
        *,
        request: Request,
        specialist_id: SpecialistId,
        tool: str,
        size: TaskSize,
        mode: Literal["agentic", "pipeline"],
        access: Access,
        scope_ids: frozenset[str],
        profile: ProfileView,
        run_id: str,
        events: EventHandle,
        budget: BudgetHandle,
        follow_up_parent: SpecialistId | None,
        depth: int,
    ) -> RunContext:
        from amber.core.fetch.gateway import FetchGateway
        from amber.core.fetch.receipts import ReceiptLedger
        from amber.core.store import SnapshotRepo
        from amber.core.verifier import Verifier, load_prose_min_ratio

        guard = ScopeGuard(scope_ids=frozenset(scope_ids), price_view=access.price_view)
        docs = self._document_reader_cls(
            self._docs_repo, self._originals, self._ingest_config, scope_ids=scope_ids
        )
        findings = GuardedFindings(
            repo=FindingRepo(self._store),
            guard=guard,
            evidence_repo=EvidenceRepo(self._store),
        )
        store_handle = StoreHandle(store=self._store, guard=guard, write_scope=request.project_id)
        blobs = RunBlobs(self._blob_store, scope_id=request.project_id)
        prose_ratio = load_prose_min_ratio(self._config_dir / "ingest.yaml")
        snapshots = SnapshotRepo(self._store)
        snapshot = snapshots.get(request.snapshot_id) if request.snapshot_id else None
        is_sam = snapshot is not None and (
            snapshot.manifest.get("source_id") == SAM_EXCLUSIONS
            or ("verifier_manifest_path" in snapshot.manifest and tool == "prequal.assess_vendors")
        )
        providers = dict(self._registries.by_id)
        registry_manifest = None
        if is_sam:
            provider = providers.pop(SAM_EXCLUSIONS, None)
            if (
                provider is not None
                and self._snapshots_dir is not None
                and request.mode != "ONLINE"
                and tool == "prequal.assess_vendors"
                and snapshot is not None
            ):
                from amber.core.contract.tasks.prequal import AssessVendorsTask

                try:
                    task = AssessVendorsTask.model_validate(request.task)
                    capture = load_registered_sam(
                        self._snapshots_dir,
                        snapshot.snapshot_id,
                        snapshot.manifest,
                        as_of=task.as_of_date or self._clock.today(),
                    )
                except (OSError, ValueError) as exc:
                    logging.getLogger(__name__).warning("SAM snapshot unavailable: %s", exc)
                else:
                    providers[SAM_EXCLUSIONS] = capture
                    registry_manifest = capture.verifier_manifest()
        verifier = Verifier(docs, prose_min_ratio=prose_ratio, manifest=registry_manifest)

        fetch: FetchGateway | None = None
        if self._snapshots_dir is not None and not is_sam:
            fetch = FetchGateway.from_scoped_snapshot(
                request,
                snapshots=snapshots,
                root=self._snapshots_dir,
                policies=self._policies,
                ledger=ReceiptLedger(),
                documents=self._docs_repo,
                originals=self._originals,
                scope_id=request.project_id,
                clock=self._clock.now,
            )

        return build_run_context(
            request=request,
            specialist_id=specialist_id,
            tool=tool,
            size=size,
            mode=mode,
            access=access,
            scope_ids=scope_ids,
            profile=profile,
            jurisdiction=load_jurisdiction(request.jurisdiction_profile_id, root=self._config_dir),
            rulepack=load_rulepack(
                _RULEPACK_FOLDERS.get(specialist_id, specialist_id), root=self._config_dir
            ),
            clock=self._clock,
            llm=self._llm,
            docs=docs,
            findings=findings,
            store=store_handle,
            registries=Registries(providers),
            events=events,
            blobs=blobs,
            verifier=cast("VerifierHandle", verifier),
            fetch=fetch,
            budget=budget,
            run_id=run_id,
            follow_up_parent=follow_up_parent,
            depth=depth,
        )
