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
import io
import itertools
import logging
import os
import re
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
from amber.core.ports import BlobStore, Clock, EventSink, RegistrySource, SearchHit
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
    "UploadRejected",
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


_UPLOAD_SIDES: dict[str, str] = {
    "spec": "requirement",
    "rfq": "requirement",
    "submittal": "claim",
    "vendor_sheet": "claim",
    "datasheet": "claim",
    "nameplate": "claim",
}
"""Evidence side of the document types uploads get that are not themselves a side."""


def _upload_aware_reader() -> type[Any]:
    """The evidence `DocumentReader`, with `cite` knowing the side of an uploaded type."""
    from amber.core.evidence import DocumentReader as EvidenceReader

    class _UploadAwareReader(EvidenceReader):
        def cite(self, document_id: str, *args: Any, **kwargs: Any) -> Evidence:
            doc_type = self.document(document_id).doc_type
            kwargs["side"] = kwargs.get("side") or _UPLOAD_SIDES.get(doc_type)
            return super().cite(document_id, *args, **kwargs)

    return _UploadAwareReader


class UploadRejected(ValueError):
    """An upload that is not a readable document of an accepted format."""


def _check_upload(data: bytes) -> None:
    """Accept PDF, PNG, JPEG, Primavera XER and MS Project XML; each must open."""
    from amber.core.ingest import DocumentEncrypted, image_media_type, is_pdf

    if is_pdf(data):
        from amber.core.ingest.register import pdf_page_count

        try:
            pdf_page_count(data)
        except DocumentEncrypted as exc:
            raise UploadRejected("the PDF needs a password; upload an unlocked copy") from exc
        except Exception as exc:
            raise UploadRejected("the PDF is damaged and cannot be opened") from exc
        return
    if image_media_type(data) in ("image/png", "image/jpeg"):
        from PIL import Image

        try:
            with Image.open(io.BytesIO(data)) as im:
                im.load()
        except Exception as exc:
            raise UploadRejected("the image is damaged and cannot be opened") from exc
        return
    head = data[:4096].lstrip(b"\xef\xbb\xbf \t\r\n")
    if head.startswith(b"ERMHDR") or (
        head.startswith(b"<") and b"schemas.microsoft.com/project" in head
    ):
        return
    raise UploadRejected("accepted formats are PDF, PNG, JPEG, XER and MS Project XML")


class _GeminiSearchProvider:
    """`SearchProvider` over the gateway's grounded search."""

    provider = "gemini_google_search"

    def __init__(self, gateway: Any, ctx: Any) -> None:
        self._gateway = gateway
        self._ctx = ctx

    async def search(self, query: str, *, max_results: int) -> list[SearchHit]:
        out = await self._gateway.search_web("mid", query, ctx=self._ctx, max_results=max_results)
        if out.quota_exceeded or out.error:
            raise RuntimeError("SOURCE_UNAVAILABLE")
        # The model's summary is not any one page's text, so it is never a hit's snippet.
        return [
            SearchHit(url=src.url, title=src.title, snippet=src.snippet, rank=idx + 1)
            for idx, src in enumerate(out.sources[:max_results])
        ]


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


def _openai_single_key_entries() -> dict[Any, Any]:
    """`byok:openai` entries for all chat/VLM/reviewer roles, keyed by `OPENAI_API_KEY`; used only
    when `AMBER_LLM_PROVIDER=openai`."""
    from amber.core.contract.registries import RoleAlias
    from amber.core.contract.tasks.deployment import ModelEntry

    base_url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    small_model = os.environ.get("AMBER_SMALL_MODEL", "gpt-4.1-mini")
    mid_model = os.environ.get("AMBER_MID_MODEL", "gpt-4.1")
    strong_model = os.environ.get("AMBER_STRONG_MODEL", "gpt-4.1")
    vlm_model = os.environ.get("AMBER_VLM_MODEL", "gpt-4.1")
    reviewer_model = os.environ.get("AMBER_REVIEWER_MODEL", "o4-mini")
    # The same model is the same family, whatever the environment claims.
    reviewer_family = (
        "gpt-4"
        if reviewer_model == strong_model
        else os.environ.get(
            "AMBER_REVIEWER_FAMILY",
            "o-series" if re.match(r"o\d", reviewer_model) else "gpt-4",
        )
    )
    common: dict[str, Any] = {
        "location": "CLOUD",
        "provider": "byok:openai",
        "base_url": base_url,
        "api_key_env": "OPENAI_API_KEY",
        "ctx_tokens": 128000,
        "licence": "provider-terms (OpenAI-compatible BYOK)",
        "decision_ref": "user-single-key-override",
        "basis": "Single-key OpenAI-compatible runtime override via OPENAI_API_KEY",
    }
    return {
        RoleAlias.SMALL: ModelEntry.model_validate(
            {**common, "alias": "small", "model_id": small_model, "family": "gpt-4"}
        ),
        RoleAlias.MID: ModelEntry.model_validate(
            {**common, "alias": "mid", "model_id": mid_model, "family": "gpt-4"}
        ),
        RoleAlias.STRONG: ModelEntry.model_validate(
            {**common, "alias": "strong", "model_id": strong_model, "family": "gpt-4"}
        ),
        RoleAlias.VLM: ModelEntry.model_validate(
            {**common, "alias": "vlm", "model_id": vlm_model, "family": "gpt-4"}
        ),
        RoleAlias.REVIEWER: ModelEntry.model_validate(
            {**common, "alias": "reviewer", "model_id": reviewer_model, "family": reviewer_family}
        ),
    }


def _models_for_runtime(
    config_dir: Path, runtime: DeploymentRuntime | None, profile_id: str
) -> ModelsFile:
    """`models.yaml`, plus the runtime profile's model registry when models.yaml has no block for
    the active profile. An entry whose provider has no capabilities block in models.yaml is left
    out (its alias is MODEL_UNAVAILABLE): capabilities are never invented."""
    from amber.core.llm.models import ModelsFile, load_models

    models = load_models(config_dir / "models.yaml")
    if (
        runtime is None
        and profile_id in ("cloud", "hybrid")
        and "byok:openai" in models.capabilities
        and os.environ.get("AMBER_LLM_PROVIDER", "").strip().lower() == "openai"
    ):
        entries = _openai_single_key_entries()
        capabilities = dict(models.capabilities)
        # Some OpenAI-compatible endpoints accept `json_schema` and ignore it.
        if os.environ.get("AMBER_OPENAI_JSON_SCHEMA", "").strip().lower() == "false":
            capabilities["byok:openai"] = capabilities["byok:openai"].model_copy(
                update={"json_schema": False}
            )
        return ModelsFile(
            version=models.version,
            capabilities=capabilities,
            costs=list(models.costs),
            profiles={**models.profiles, profile_id: entries},
        )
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
        self._document_reader_cls = _upload_aware_reader()
        self._scope_table = st.scope
        self._artifacts: dict[str, tuple[bytes, str]] = {}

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

    @property
    def llm(self) -> Any:
        return self._llm

    async def register_upload(
        self,
        *,
        data: bytes,
        doc_type: str = "auto",
        filename: str | None = None,
        project_id: str = "PRJ-DEMO",
        document_id: str | None = None,
    ) -> Any:
        """Persist an upload. A quote gets its own scope in the project (one bidder per scope);
        everything else goes into `scope_id=project_id`."""
        from sqlalchemy import select

        from amber.core.ingest import Provenance, classify_uploaded_document, register_document

        _check_upload(data)
        resolved_type = (
            classify_uploaded_document(data, filename=filename)
            if doc_type in ("", "auto")
            else doc_type
        )

        known = self._docs_repo.by_hash(hashlib.sha256(data).hexdigest())
        if known is not None:
            return known
        scope_ids = [project_id]
        if resolved_type in ("quote", "bid"):
            scope_ids.append(f"{project_id}.BID-{hashlib.sha256(data).hexdigest()[:16]}")
        for scope_id in scope_ids:
            with self._store.read() as conn:
                existing_scope = conn.execute(
                    select(self._scope_table.c.scope_id).where(
                        self._scope_table.c.scope_id == scope_id
                    )
                ).first()
            if existing_scope is None:
                insert = self._scope_table.insert().values(
                    scope_id=scope_id, project_id=project_id, bidder_or_vendor_id=None
                )
                await self._store.write(lambda c, stmt=insert: c.execute(stmt))
        rec = register_document(
            self._docs_repo,
            self._originals,
            scope_id=scope_ids[-1],
            data=data,
            doc_type=resolved_type,
            version=filename,
            document_id=document_id,
            provenance=Provenance(origin="user"),
        )
        await self._store.write(lambda _c: None)
        return rec

    def list_documents(self) -> list[dict[str, Any]]:
        """Return metadata for all documents registered in the store."""
        from sqlalchemy import select

        from amber.core.ingest import image_media_type, is_pdf
        from amber.core.store import schema as st

        out: list[dict[str, Any]] = []
        with self._store.read() as conn:
            scope_rows = conn.execute(select(self._scope_table)).fetchall()
            scope_proj = {str(s.scope_id): str(s.project_id) for s in scope_rows}
            rows = conn.execute(select(st.document)).fetchall()
        for r in rows:
            media_type = "application/octet-stream"
            try:
                head = self._originals.read(str(r.document_version_hash))[:64]
                media_type = image_media_type(head) or (
                    "application/pdf" if is_pdf(head) else "text/plain"
                )
            except KeyError:
                pass
            raw_prov: Any = cast(Any, r).provenance
            prov: dict[str, Any] = (
                cast(dict[str, Any], raw_prov) if isinstance(raw_prov, dict) else {}
            )
            sid = str(r.scope_id)
            out.append(
                {
                    "document_id": str(r.document_id),
                    "title": str(r.version or r.document_id),
                    "doc_type": str(r.doc_type),
                    "scope_id": sid,
                    "project_id": scope_proj.get(sid, sid),
                    "pages": int(r.page_count or 1),
                    "source": str(prov.get("origin", "store")),
                    "original": True,
                    "media_type": media_type,
                }
            )
        return out

    def read_original(self, document_id: str) -> tuple[bytes, str] | None:
        """Return `(raw_bytes, media_type)` for `document_id`, or `None` if absent."""
        from amber.core.ingest import image_media_type, is_pdf

        try:
            rec = self._docs_repo.get(document_id)
            raw = self._originals.read(rec.document_version_hash)
        except KeyError:
            return None
        mt = image_media_type(raw[:64]) or (
            "application/pdf" if is_pdf(raw[:1024]) else "application/xml"
        )
        return raw, mt

    def render_page_png(
        self,
        document_id: str,
        page_no: int = 1,
        *,
        bbox: tuple[float, float, float, float] | None = None,
        dpi: int | None = None,
        box_1000: tuple[float, float, float, float] | None = None,
    ) -> bytes | None:
        """Render a document page (or crop region) to PNG bytes; None when it cannot be."""
        from amber.core.ingest import crop_region

        try:
            rec = self._docs_repo.get(document_id)
            path = self._originals.path(rec.document_version_hash)
            return crop_region(
                path, page_no, bbox, dpi=dpi or self._ingest_config.ui_dpi, box_1000=box_1000
            )
        except Exception:  # unknown document, page past the end, or not a renderable format
            return None

    def document_text(self, document_id: str, max_pages: int = 5) -> str:
        """Text of the first pages (OCR for images); empty when it cannot be read."""
        return "\n".join(self.document_pages(document_id, max_pages))

    def document_pages(self, document_id: str, max_pages: int = 12) -> list[str]:
        """Text of each of the first pages (OCR for images); empty when it cannot be read."""
        from amber.core.ingest import is_image, parse_page
        from amber.core.ingest.ocr import ocr_words
        from amber.core.ingest.render import render_page

        try:
            rec = self._docs_repo.get(document_id)
            path = self._originals.path(rec.document_version_hash)
            with path.open("rb") as fh:
                head = fh.read(32)
            if is_image(head):
                words = ocr_words(render_page(path, 1, self._ingest_config.ui_dpi))
                return [" ".join(w[0] for w in words)]
            pages = range(1, min(int(rec.page_count or 1), max_pages) + 1)
            return [parse_page(rec, path, p, self._ingest_config).text for p in pages]
        except Exception:
            return []

    def search_page_bbox(
        self,
        document_id: str,
        query: str,
        page_no: int | None = None,
    ) -> tuple[int, tuple[float, float, float, float], str, str] | None:
        """Locate `query` using parsed PDF/OCR token boxes (or OCR on images).

        Returns `(matched_page, bbox, matched_text, source)` where `bbox` is in the coordinate
        frame expected by `crop_region` (PDF points for PDFs, pixels for images).
        """
        from amber.core.evidence.locator import bbox_union, span_to_tokens
        from amber.core.ingest import is_image, parse_page
        from amber.core.ingest.ocr import ocr_words
        from amber.core.ingest.render import render_page

        q = re.sub(r"\s+", " ", query).strip()
        if not q:
            return None
        try:
            rec = self._docs_repo.get(document_id)
            path = self._originals.path(rec.document_version_hash)
        except KeyError:
            return None
        total = int(rec.page_count or 1)
        pages_order = list(range(1, total + 1))
        if page_no is not None and 1 <= page_no <= total:
            pages_order = [page_no, *[p for p in pages_order if p != page_no]]

        with path.open("rb") as fh:
            img_doc = is_image(fh.read(32))

        def _norm_tok(s: str) -> str:
            return re.sub(r"[^a-z0-9./+-]+", "", s.casefold())

        q_words = [w for w in (_norm_tok(part) for part in re.split(r"\s+", q)) if w]
        # Whole tokens only: "500 kW" is not inside "2500 kW" or "1,500 kW".
        needle = re.compile(
            r"(?<!\w)(?<!\d[.,])"
            + r"\s+".join(re.escape(part) for part in q.casefold().split())
            + r"(?!\w)(?![.,]\d)"
        )

        for pg in pages_order:
            if img_doc:
                try:
                    words = ocr_words(render_page(path, pg, self._ingest_config.ui_dpi))
                except Exception:
                    words = []
                if not words:
                    continue
                img_tokens = [(w_text, w_box) for w_text, w_box, _conf, _line in words]
                joined = " ".join(w[0] for w in img_tokens)
                found = needle.search(joined.casefold())
                if found is not None:
                    idx, end_idx = found.span()
                    pos = 0
                    matched_boxes: list[tuple[float, float, float, float]] = []
                    matched_words: list[str] = []
                    for w_text, w_box in img_tokens:
                        w_end = pos + len(w_text)
                        if pos < end_idx and w_end > idx:
                            matched_boxes.append(w_box)
                            matched_words.append(w_text)
                        pos = w_end + 1
                    if matched_boxes:
                        return pg, bbox_union(matched_boxes), " ".join(matched_words), "ocr_match"
                if q_words:
                    normed = [_norm_tok(w[0]) for w in img_tokens]
                    for i in range(len(normed) - len(q_words) + 1):
                        if normed[i : i + len(q_words)] == q_words:
                            sl = img_tokens[i : i + len(q_words)]
                            return (
                                pg,
                                bbox_union([b for _t, b in sl]),
                                " ".join(t for t, _b in sl),
                                "ocr_match",
                            )
                continue

            try:
                page = parse_page(rec, path, pg, self._ingest_config)
            except Exception:
                continue
            text = page.text
            found = needle.search(text.casefold())
            if found is not None:
                start, end = found.span()
                toks = span_to_tokens(page.tokens, (start, end))
                boxes = [t.bbox for t in toks if t.bbox is not None]
                if boxes:
                    return pg, bbox_union(boxes), text[start:end], "token_match"
            if q_words and page.tokens:
                toks_with_box = [t for t in page.tokens if t.bbox is not None]
                normed = [_norm_tok(t.text) for t in toks_with_box]
                n_q = len(q_words)
                for i in range(len(normed) - n_q + 1):
                    if normed[i : i + n_q] == q_words:
                        sl = toks_with_box[i : i + n_q]
                        return (
                            pg,
                            bbox_union([t.bbox for t in sl if t.bbox is not None]),
                            " ".join(t.text for t in sl),
                            "token_match",
                        )
                # Also allow a collapsed alphanumeric match across 1..min(6, n_q+2) adjacent tokens
                q_joined = "".join(q_words)
                if len(q_joined) >= 3:
                    for i in range(len(normed)):
                        acc = ""
                        for j in range(i, min(len(normed), i + max(6, n_q + 2))):
                            acc += normed[j]
                            if acc == q_joined:
                                sl = toks_with_box[i : j + 1]
                                return (
                                    pg,
                                    bbox_union([t.bbox for t in sl if t.bbox is not None]),
                                    " ".join(t.text for t in sl),
                                    "token_match",
                                )
                            if len(acc) > len(q_joined):
                                break
        return None

    def resolve_locator_bbox(
        self,
        document_id: str,
        locator: Any,
        quote: str | None = None,
    ) -> tuple[int, tuple[float, float, float, float]] | None:
        """Resolve a specialist `Locator` (with or without explicit `bbox`) to `(page, bbox)`."""
        if getattr(locator, "bbox", None) is not None:
            return int(locator.page), tuple(locator.bbox)
        from amber.core.evidence.locator import bbox_union, resolve
        from amber.core.ingest import document_tables, parse_page

        try:
            rec = self._docs_repo.get(document_id)
            path = self._originals.path(rec.document_version_hash)
            pg = int(locator.page)
            page = parse_page(rec, path, pg, self._ingest_config)
            tables = (
                document_tables(rec, path, self._ingest_config)
                if getattr(locator, "table_id", None) is not None
                else ()
            )
            resolved = resolve(page, locator, tables)
            boxes = [t.bbox for t in resolved.tokens if t.bbox is not None] or [
                c.bbox for c in resolved.cells if c.bbox is not None
            ]
            if boxes:
                return pg, bbox_union(boxes)
        except Exception:
            pass
        if quote:
            found = self.search_page_bbox(
                document_id, quote, page_no=getattr(locator, "page", None)
            )
            if found is not None:
                return found[0], found[1]
        return None

    def find_frozen_criteria_set(self, project_id: str) -> tuple[str, str] | None:
        """Return `(criteria_set_id, hash)` for the latest frozen prequal criteria set in scope."""
        from sqlalchemy import desc, select

        from amber.core.store.schema_prequal import prequal_criteria_set

        with self._store.read() as conn:
            row = conn.execute(
                select(prequal_criteria_set.c.criteria_set_id, prequal_criteria_set.c.hash)
                .where(
                    prequal_criteria_set.c.scope_id == project_id,
                    prequal_criteria_set.c.frozen_at.is_not(None),
                    prequal_criteria_set.c.hash.is_not(None),
                )
                .order_by(desc(prequal_criteria_set.c.version))
                .limit(1)
            ).first()
        if row is None or not row[1]:
            return None
        return str(row[0]), str(row[1])

    def list_project_finding_ids(self, project_id: str, limit: int = 40) -> list[str]:
        """Return recent non-reviewer finding IDs persisted under `project_id`."""
        from sqlalchemy import select

        from amber.core.store import schema as st

        with self._store.read() as conn:
            rows = conn.execute(
                select(st.finding.c.finding_id)
                .where(
                    st.finding.c.scope_id == project_id,
                    st.finding.c.specialist != "reviewer_challenger",
                )
                .limit(limit)
            ).fetchall()
        return [str(r[0]) for r in rows]

    def save_artifact(self, data: bytes, *, media_type: str = "image/png") -> str:
        aid = "ART-" + digest26({"sha256": hashlib.sha256(data).hexdigest(), "mt": media_type})
        self._artifacts[aid] = (data, media_type)
        return aid

    def read_artifact(self, artifact_id: str) -> tuple[bytes, str] | None:
        return self._artifacts.get(artifact_id)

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
        # Open item ids are content-derived: a repeated question raises the same item again.
        with self._store.read() as conn:
            stored = set(
                conn.execute(
                    select(st.open_item.c.open_item_id).where(
                        st.open_item.c.open_item_id.in_([o.open_item_id for o in env.open_items])
                    )
                ).scalars()
            )
        fresh = [o for o in env.open_items if o.open_item_id not in stored]
        env = env.model_copy(update={"open_items": fresh})
        await ResultRepo(self._store).save(guard, request.project_id, env)

    def list_run_ids(self) -> list[str]:
        from sqlalchemy import select

        from amber.core.store import schema as st

        with self._store.read() as conn:
            rows = conn.execute(select(st.run_event.c.run_id).distinct()).fetchall()
        return [str(r[0]) for r in rows]

    def load_result(self, result_id: str, access: Access | None = None) -> Envelope | None:
        from sqlalchemy import select

        from amber.core.store import ResultRepo, ScopeGuard
        from amber.core.store import schema as st

        with self._store.read() as conn:
            row = conn.execute(
                select(st.result.c.scope_id).where(st.result.c.result_id == result_id)
            ).first()
        if row is None:
            return None
        scope_id = str(row[0])
        pv = bool(access.price_view) if access is not None else False
        try:
            return ResultRepo(self._store).get(
                ScopeGuard(scope_ids=frozenset({scope_id}), price_view=pv), result_id
            )
        except Exception:
            return None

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
        if self._snapshots_dir is not None and not is_sam and request.mode != "ONLINE":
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

        ctx = build_run_context(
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
        if fetch is None and request.mode == "ONLINE" and profile.web_mode == "ONLINE":
            online_fetch = FetchGateway.from_online_search(
                policies=self._policies,
                ledger=ReceiptLedger(),
                clock=self._clock.now,
                search_provider=_GeminiSearchProvider(self._llm, ctx),
            )
            from dataclasses import replace as _dc_replace

            return _dc_replace(ctx, fetch=online_fetch)
        return ctx
