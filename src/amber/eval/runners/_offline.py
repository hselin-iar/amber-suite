"""Shared deterministic offline runner infrastructure for Track B eval (DOC4 B8).

Builds real `RunContext` instances with SQLite stores (`Store` + `ScopeGuard`), real
`DocumentIngest` (`InMemoryDocumentRepo` + `OriginalStore` + `DocumentReader`), real `Verifier`
(or bypass ONLY for ablation A1 `verifier=False`), and an in-process `LLMGateway` that opens zero
network sockets and imports zero HTTP/LLM SDKs.
"""

from __future__ import annotations

import hashlib
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

from pydantic import BaseModel

from amber.core.agent.budget import BudgetHandle, budget_for
from amber.core.contract import SCHEMA_VERSION, Access, Finding, Request
from amber.core.contract.events import RunEvent, TraceBlobRef
from amber.core.contract.evidence import Evidence
from amber.core.contract.registries import DataClass, RoleAlias
from amber.core.evidence import DocumentReader
from amber.core.ingest import (
    InMemoryDocumentRepo,
    OriginalStore,
    Provenance,
    load_ingest_config,
    register_document,
)
from amber.core.llm.capabilities import Capabilities
from amber.core.llm.gateway import ChatResult, LlmCallContext, LLMGateway
from amber.core.llm.models import ModelEntry, ModelsFile
from amber.core.specialist import (
    BudgetCaps,
    FindingReader,
    ProfileView,
    RunContext,
    VerifierHandle,
)
from amber.core.store import EventContext, ScopeGuard, open_store, sqlite_url
from amber.core.verifier import Verifier
from amber.core.wiring import (
    CONFIG_ROOT,
    RunBlobs,
    RunEvents,
    StoreHandle,
    build_run_context,
    load_jurisdiction,
    load_rulepack,
    sink_writer,
)
from amber.eval.ablations import AblationUnsupported, RunConfig
from amber.generator.case import Case

__all__ = [
    "OfflineEvalGateway",
    "build_case_context",
    "check_supported_flags",
    "offline_models",
]

_SUPPORTED_FLAGS = frozenset({"verifier", "trigger_mode"})
_FIXED_TIME = datetime(2026, 11, 18, 12, 0, 0, tzinfo=UTC)
_FIXED_DATE = date(2026, 11, 18)


def check_supported_flags(config: RunConfig) -> None:
    """Refuse ablation flags this runner cannot faithfully execute (DOC4 A9)."""
    for key, val in config.flags.items():
        if key not in _SUPPORTED_FLAGS:
            raise AblationUnsupported(
                f"flag {key}={val!r} ({config.ablation}) is not supported offline"
            )
        if key == "verifier" and val not in (True, False):
            raise AblationUnsupported(f"unsupported verifier flag {val!r}")


def _offline_entry(alias: RoleAlias, profile: str) -> ModelEntry:
    loc = "LOCAL" if profile == "private" else "CLOUD"
    if loc == "LOCAL":
        return ModelEntry(
            alias=alias,
            location="LOCAL",
            provider="llamacpp",
            base_url="http://llm:8080/v1",
            api_key_env=None,
            model_id=f"eval-offline-{alias.value}",
            family="eval-offline",
            weights_sha256="sha256:" + "0" * 64,
            ctx_tokens=65536,
            licence="Apache-2.0",
            decision_ref="eval-offline",
            basis="eval_offline_deterministic",
        )
    return ModelEntry(
        alias=alias,
        location="CLOUD",
        provider="byok:eval_offline",
        base_url="https://eval-offline.invalid/v1",
        api_key_env="AMBER_OFFLINE_EVAL",
        model_id=f"eval-offline-{alias.value}",
        family="eval-offline",
        ctx_tokens=65536,
        licence="Apache-2.0",
        decision_ref="eval-offline",
        basis="eval_offline_deterministic",
    )


def offline_models(profile: str) -> ModelsFile:
    entries = {role: _offline_entry(role, profile) for role in RoleAlias}
    cap = Capabilities(
        json_schema=True,
        tools=True,
        logprobs=False,
        vision=False,
        max_context=65536,
        reasoning=False,
        basis="eval_offline_deterministic",
    )
    return ModelsFile(
        version=1,
        capabilities={"byok:eval_offline": cap, "llamacpp": cap},
        costs=[],
        profiles={profile: entries},
    )


class OfflineEvalGateway(LLMGateway):
    """In-process `LLMGateway` for deterministic offline eval runs (zero sockets)."""

    async def chat(
        self,
        role: RoleAlias | str,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None = None,
        response_schema: type[BaseModel] | Mapping[str, Any] | None = None,
        *,
        ctx: LlmCallContext,
        purpose: str = "llm.chat",
        prompt_version: str = "unversioned",
        two_step: bool | None = None,
        max_output_tokens: int | None = None,
        temperature: float | None = None,
        data_class: DataClass = DataClass.INTERNAL,
        field_paths: Sequence[str] = (),
        on_delta: Any = None,
    ) -> ChatResult:
        del (
            messages,
            tools,
            ctx,
            purpose,
            prompt_version,
            two_step,
            max_output_tokens,
            on_delta,
            temperature,
            data_class,
            field_paths,
        )
        entry = self._entry(role)
        parsed: Any = None
        text = "done"
        if response_schema is not None:
            parsed = {"claims": []}
            text = '{"claims":[]}'
        return ChatResult(
            role=entry.alias,
            provider=entry.provider,
            model_id=entry.model_id,
            location=entry.location,
            text=text,
            parsed=parsed,
            tool_calls=[],
            finish_reason="stop",
            tokens_in=0,
            tokens_out=0,
            latency_ms=0,
            cost_estimate=Decimal(0),
            call_ids=[],
            two_step=(entry.location == "LOCAL"),
            repairs=0,
        )


class EvalClock:
    def now(self) -> datetime:
        return _FIXED_TIME

    def today(self) -> date:
        return _FIXED_DATE


class _MemoryBlobStore:
    def __init__(self) -> None:
        self._items: dict[str, bytes] = {}

    def put(self, data: bytes, *, scope_id: str, data_class: DataClass) -> TraceBlobRef:
        del scope_id
        sha = hashlib.sha256(data).hexdigest()
        ref = f"blob://eval/{len(self._items)}/{sha[:12]}"
        self._items[ref] = data
        return TraceBlobRef(ref=ref, sha256=sha, bytes=len(data), data_class=data_class)

    def get(self, ref: str) -> bytes:
        return self._items[ref]


class _ListEventSink:
    def __init__(self) -> None:
        self.events: list[RunEvent] = []

    def append(self, event: RunEvent) -> None:
        self.events.append(event)


class _DictFindings(FindingReader):
    def __init__(self, findings: Sequence[Finding] = ()) -> None:
        self._by_id = {f.finding_id: f for f in findings}
        self._all = list(findings)

    def get(self, finding_id: str) -> Finding:
        if finding_id not in self._by_id:
            raise KeyError(finding_id)
        return self._by_id[finding_id]

    def for_result(self, result_id: str) -> list[Finding]:
        del result_id
        return list(self._all)


class _EmptyRegistries:
    def sources(self) -> list[str]:
        return []

    async def query(self, source_id: str, query: Mapping[str, str]) -> list[Mapping[str, Any]]:
        del source_id, query
        return []


@dataclass(frozen=True)
class _BypassOutcome:
    evidence_id: str
    verified: bool = True
    message: str = "bypassed (ablation A1)"
    checks: Mapping[str, Any] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        object.__setattr__(self, "checks", {"ablation": "A1"})


class _BypassVerifier:
    """No-verifier stub used exclusively for ablation A1 (`flags={'verifier': False}`)."""

    def verify(
        self, evidence: Evidence, claim: Any = None, *, finding_id: str | None = None
    ) -> _BypassOutcome:
        del claim, finding_id
        return _BypassOutcome(evidence_id=evidence.evidence_id)

    def verify_finding(
        self,
        finding: Finding,
        evidence: Mapping[str, Evidence],
        claims: Mapping[str, Any] | None = None,
    ) -> Sequence[_BypassOutcome]:
        del evidence, claims
        return [_BypassOutcome(evidence_id=eid) for eid in finding.evidence_ids]


class _IndexedEvalVerifier:
    """Wrap real Verifier while indexing verified evidence for V1 computed-input lookup."""

    def __init__(self, docs: DocumentReader) -> None:
        self._ev_by_id: dict[str, Evidence] = {}
        self._inner = Verifier(docs, evidence_lookup=self._ev_by_id.get)

    def verify(
        self, evidence: Evidence, claim: Any = None, *, finding_id: str | None = None
    ) -> Any:
        out = self._inner.verify(evidence, claim, finding_id=finding_id)
        if getattr(out, "verified", False):
            self._ev_by_id[evidence.evidence_id] = evidence.model_copy(update={"verified": True})
        return out

    def verify_finding(
        self,
        finding: Finding,
        evidence: Mapping[str, Evidence],
        claims: Mapping[str, Any] | None = None,
    ) -> Sequence[Any]:
        for eid, ev in evidence.items():
            if ev.verified:
                self._ev_by_id[eid] = ev
        return self._inner.verify_finding(finding, evidence, claims)


class EvalWorkspace:
    """Context manager holding per-run store, temporary directory, and RunContext."""

    def __init__(
        self,
        case: Case,
        config: RunConfig,
        repeat: int,
        *,
        specialist_folder: str,
        doc_scopes: Mapping[str, str] | None = None,
        doc_types: Mapping[str, str] | None = None,
        upstream_findings: Sequence[Finding] = (),
        roles: Sequence[str] = ("reviewer",),
        price_view: bool = False,
        size: str = "medium",
        max_parallel_units: int = 2,
        llm_factory: Callable[[ModelsFile, str], LLMGateway] | None = None,
    ) -> None:
        self._case = case
        self._config = config
        self._repeat = repeat
        self._folder = specialist_folder
        self._doc_scopes = dict(doc_scopes or {})
        self._doc_types = dict(doc_types or {})
        self._upstream = list(upstream_findings)
        self._roles = list(roles)
        self._price_view = price_view
        self._size = size
        self._max_parallel = max_parallel_units
        self._llm_factory = llm_factory
        self._tmp: tempfile.TemporaryDirectory[str] | None = None
        self._store: Any = None
        self.ctx: RunContext | None = None

    async def __aenter__(self) -> RunContext:
        check_supported_flags(self._config)
        self._tmp = tempfile.TemporaryDirectory(prefix="amber_eval_")
        root = Path(self._tmp.name)

        store = await open_store(sqlite_url(root / "eval.db"))
        self._store = store

        doc_repo = InMemoryDocumentRepo()
        originals = OriginalStore(root / "originals")
        scopes: set[str] = {"SCOPE-1"}
        prov = Provenance(
            origin="synthetic",
            generator_version=self._case.provenance.generator_version,
            seed=self._case.provenance.seed,
        )
        for doc in self._case.documents:
            sid = self._doc_scopes.get(doc.document_id, "SCOPE-1")
            scopes.add(sid)
            dtype = self._doc_types.get(doc.document_id, doc.media_type)
            pcount = (
                (doc.content.decode("utf-8", errors="replace").count("\f") + 1)
                if doc.media_type.startswith("text/") and dtype != "schedule"
                else None
            )
            register_document(
                doc_repo,
                originals,
                scope_id=sid,
                data=doc.content,
                doc_type=dtype,
                provenance=prov,
                document_id=doc.document_id,
                page_count=pcount,
            )

        scope_set = frozenset(scopes)
        ingest_dir = root / "ingest"
        ingest_dir.mkdir(parents=True, exist_ok=True)
        docs = DocumentReader(
            doc_repo, originals, load_ingest_config(), scope_ids=scope_set, temp_dir=ingest_dir
        )
        verifier: VerifierHandle = (
            cast(VerifierHandle, _BypassVerifier())
            if self._config.flags.get("verifier") is False
            else cast(VerifierHandle, _IndexedEvalVerifier(docs))
        )
        req_dict = dict(self._case.request)
        req_dict.setdefault("schema_version", SCHEMA_VERSION)
        req_dict.setdefault("request_id", f"REQ-{self._case.case_id}-r{self._repeat}")
        req_dict.setdefault("correlation_id", f"COR-{self._case.case_id}-r{self._repeat}")
        req_dict.setdefault("caller", "eval")
        req_dict.setdefault("project_id", "PRJ-EVAL")
        req_dict.setdefault("package_id", f"PKG-{self._case.case_id}")
        req_dict.setdefault("document_ids", [d.document_id for d in self._case.documents])
        req_dict.setdefault("jurisdiction_profile_id", "private_us_conservative")
        req_dict["deployment_profile_id"] = self._config.profile

        req = Request.model_validate(req_dict)
        caps = BudgetCaps(tools=200, tokens=200_000, wall_ms=120_000)
        profile = ProfileView(
            id=self._config.profile,
            hash="sha256:" + hashlib.sha256(self._config.profile.encode("utf-8")).hexdigest(),
            kind="private" if self._config.profile == "private" else "cloud",
            version=1,
            location_policy="LOCAL_ONLY" if self._config.profile == "private" else "CLOUD_ALLOWED",
            web_mode="OFFLINE_SNAPSHOT",
            max_budgets={"small": caps, "medium": caps, "large": caps},
            handoff_gate="auto",
            max_parallel_units=self._max_parallel,
        )
        jur_id = str(req.jurisdiction_profile_id or "private_us_conservative")
        jur = load_jurisdiction(jur_id, CONFIG_ROOT)
        rp = load_rulepack(self._folder, CONFIG_ROOT)
        access = Access(roles=self._roles, price_view=self._price_view)
        guard = ScopeGuard.for_run(scope_set, access)
        sink = _ListEventSink()
        blob_store = _MemoryBlobStore()
        clock = EvalClock()
        models_cfg = offline_models(self._config.profile)
        llm = (
            self._llm_factory(models_cfg, self._config.profile)
            if self._llm_factory is not None
            else OfflineEvalGateway(models_cfg, self._config.profile)
        )
        run_id = f"RUN-{self._case.case_id}-r{self._repeat}"

        ctx = build_run_context(
            request=req,
            specialist_id=self._case.specialist,
            tool=self._case.tool,
            size=self._size,  # type: ignore[arg-type]
            mode=self._config.mode,
            access=access,
            scope_ids=scope_set,
            profile=profile,
            jurisdiction=jur,
            rulepack=rp,
            clock=clock,
            llm=llm,
            budget=BudgetHandle(budget_for("large", profile.max_budgets), clock=clock),
            docs=docs,
            findings=_DictFindings(self._upstream),
            store=StoreHandle(store, guard, "SCOPE-1"),
            registries=_EmptyRegistries(),
            events=RunEvents(
                EventContext(
                    run_id=run_id,
                    request_id=req.request_id,
                    correlation_id=req.correlation_id,
                    scope_id="SCOPE-1",
                    clock=clock,
                    span_id="SP-EVAL",
                    actor="agent",
                    specialist=self._case.specialist,
                    node_id="N-EVAL",
                ),
                sink_writer(sink),
            ),
            blobs=RunBlobs(blob_store, "SCOPE-1"),
            verifier=verifier,
            run_id=run_id,
        )
        self.ctx = ctx
        return ctx

    async def __aexit__(self, *_: Any) -> None:
        if self._store is not None:
            await self._store.stop()
            self._store.close()
        if self._tmp is not None:
            self._tmp.cleanup()


def build_case_context(
    case: Case,
    config: RunConfig,
    repeat: int,
    *,
    specialist_folder: str,
    doc_scopes: Mapping[str, str] | None = None,
    doc_types: Mapping[str, str] | None = None,
    upstream_findings: Sequence[Finding] = (),
    roles: Sequence[str] = ("reviewer",),
    price_view: bool = False,
    size: str = "medium",
    max_parallel_units: int = 2,
    llm_factory: Callable[[ModelsFile, str], LLMGateway] | None = None,
) -> EvalWorkspace:
    """Create an async context manager yielding a complete offline `RunContext` for `case`."""
    return EvalWorkspace(
        case,
        config,
        repeat,
        specialist_folder=specialist_folder,
        doc_scopes=doc_scopes,
        doc_types=doc_types,
        upstream_findings=upstream_findings,
        roles=roles,
        price_view=price_view,
        size=size,
        max_parallel_units=max_parallel_units,
        llm_factory=llm_factory,
    )
