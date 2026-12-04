"""Model-lane reviewer harness (DOC3-RC §P.13 rows 9-10): the real shell, AgentLoop, pipeline,
gateway, adapter and SDK over scripted replies; paged synthetic documents; a findings store that
serves cited evidence (`ctx.findings.evidence`, CR-DOC3-reviewer_challenger-02); and a verifier
that re-runs computed evidence and checks document quotes against the page text (V1-V2).

Replays live in `fixtures/llm/reviewer/` and are recorded, never hand-written:
`uv run python -m tests.integration.reviewer.rv_replays`.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType
from typing import Any, cast

import httpx

from amber.core.contract.base import SCHEMA_VERSION
from amber.core.contract.envelope import Access, Envelope, Request
from amber.core.contract.evidence import Evidence, Locator
from amber.core.contract.finding import Finding
from amber.core.contract.ids import evidence_id
from amber.core.contract.registries import EvidenceSide, EvidenceTier, TolerantDataClass
from amber.core.ingest.models import DocumentRecord, PageData, TableData, Token
from amber.core.llm import LLMGateway, ReplayTransport
from amber.core.llm.egress_stub import StubEgressGuard, stub_http_client_factory
from amber.core.specialist import BudgetCaps, ProfileView, RunContext, SpecialistStore
from amber.core.store import ScopeViolation
from amber.core.store.repos import EventContext
from amber.core.verifier import Verifier
from amber.core.wiring import (
    RunBlobs,
    RunEvents,
    build_run_context,
    load_jurisdiction,
    load_rulepack,
    sink_writer,
)
from amber.specialists.reviewer import ReviewerSpecialist
from tests.fakes import FakeBlobStore, FakeClock, FakeEventSink
from tests.integration.reviewer.rv_harness import SCOPE_A, SCOPE_B, StoreFindings
from tests.integration.toy.toy import NoRegistries, NoStore
from tests.unit.llm.helpers import ENV, counter_ids, fixed_clock, standard_models

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "llm" / "reviewer"
DOC_SPEC, DOC_QUOTE = "D-SYN-RV-SPEC", "D-SYN-RV-QUOTE"

PAGES: dict[str, tuple[str, list[str]]] = {
    DOC_SPEC: (
        SCOPE_A,
        [
            "Section 26 13 13. General requirements for medium-voltage switchgear.",
            "Switchgear shall be rated 480 V, 3 phase, 4 wire.",
            "Short-circuit rating: 65 kA symmetrical at 480 V.",
            "Enclosure: NEMA 1 indoor, unless noted otherwise on drawing E-101.",
            "Submittals: shop drawings and product data.",
        ],
    ),
    DOC_QUOTE: (
        SCOPE_B,
        [
            "Quotation SYN-Q-88 for switchgear line items.",
            "Offered: switchgear rated 480 V, 3 phase. Lead time 14 weeks ARO.",
        ],
    ),
}


@dataclass(frozen=True)
class PagedDocs:
    """`ctx.docs` over synthetic multi-page documents (scope-checked like A4's reader)."""

    scope_ids: frozenset[str]
    pages: Mapping[str, tuple[str, list[str]]] = field(default_factory=lambda: PAGES)

    def document(self, document_id: str) -> DocumentRecord:
        scope, pages = self.pages[document_id]
        if scope not in self.scope_ids:
            raise ScopeViolation(document_id)
        return DocumentRecord(
            document_id=document_id,
            scope_id=scope,
            doc_type="spec",
            version="1",
            document_version_hash="sha-" + document_id,
            path=None,
            page_count=len(pages),
        )

    def page_count(self, document_id: str) -> int:
        return len(self.pages[document_id][1])

    def page(self, document_id: str, page_no: int) -> PageData:
        self.document(document_id)
        pages = self.pages[document_id][1]
        if not 1 <= page_no <= len(pages):
            raise LookupError(f"{document_id} has no page {page_no}")
        return PageData(
            document_id=document_id,
            page_no=page_no,
            width=612.0,
            height=792.0,
            rotation=0,
            route="text",
            tokens=(),
            text=pages[page_no - 1],
        )

    def tokens(self, document_id: str, page_no: int) -> tuple[Token, ...]:
        return ()

    def tables(self, document_id: str) -> tuple[TableData, ...]:
        return ()

    def cite(
        self,
        document_id: str,
        locator: Locator,
        quote: str | None = None,
        data_class: TolerantDataClass | None = None,
        *,
        side: str | None = None,
        tier: str | None = None,
        claim_supported: str | None = None,
    ) -> Evidence:
        text = self.page(document_id, locator.page).text
        quote = quote or ""
        found = bool(quote) and quote in text
        return Evidence(
            evidence_id=evidence_id([document_id, locator.page, quote, side]),
            tier=EvidenceTier.DOCUMENT_TEXT,
            side=EvidenceSide(side) if side else EvidenceSide.CLAIM,
            document_id=document_id,
            document_version_hash="sha-" + document_id,
            locator=locator,
            content_hash="c-" + document_id,
            quote=quote if found else "",
            verified=False,
            claim_supported=claim_supported,
        )

    def open_original(self, document_id: str) -> Path:
        raise FileNotFoundError(document_id)


def doc_evidence(document_id: str, page: int, quote: str, *, verified: bool = True) -> Evidence:
    """A producer's cited quote (as the store returns it)."""
    return Evidence(
        evidence_id=evidence_id(["producer", document_id, page, quote]),
        tier=EvidenceTier.DOCUMENT_TEXT,
        side=EvidenceSide.CLAIM,
        document_id=document_id,
        document_version_hash="sha-" + document_id,
        locator=Locator(page=page, bbox=None),
        content_hash="c-" + document_id,
        quote=quote,
        verified=verified,
    )


@dataclass
class EvidenceFindings(StoreFindings):
    """`StoreFindings` plus the evidence port (`FindingEvidenceReader`)."""

    cited: dict[str, tuple[str, Evidence]] = field(default_factory=lambda: {})

    def add_cited(
        self, finding: Finding, evidence: Sequence[Evidence], scope: str = SCOPE_A
    ) -> Finding:
        finding = finding.model_copy(update={"evidence_ids": [e.evidence_id for e in evidence]})
        for e in evidence:
            self.cited[e.evidence_id] = (scope, e)
        return self.add(finding, scope)

    def evidence(self, evidence_id: str) -> Evidence:
        scope, ev = self.cited[evidence_id]
        if scope not in self.scopes:
            raise ScopeViolation(f"{evidence_id} is outside the run's scopes")
        return ev


@dataclass(frozen=True)
class _Outcome:
    evidence_id: str
    verified: bool
    message: str
    checks: Mapping[str, Any]


class MixedVerifier:
    """Computed evidence: the real verifier (re-runs the calc). Document evidence: V1-V2 against
    the synthetic page text."""

    def __init__(self, docs: PagedDocs) -> None:
        self._real = Verifier(None, prose_min_ratio=Decimal(90))
        self._docs = docs

    def verify(
        self, evidence: Evidence, claim: Any = None, *, finding_id: str | None = None
    ) -> _Outcome:
        if evidence.document_id is None:
            r = self._real.verify(evidence, claim, finding_id=finding_id)
            return _Outcome(
                r.evidence_id, r.verified, r.message, {str(k): v for k, v in r.checks.items()}
            )
        assert evidence.locator is not None
        text = self._docs.page(evidence.document_id, evidence.locator.page).text
        ok = bool(evidence.quote) and evidence.quote in text
        return _Outcome(evidence.evidence_id, ok, "ok" if ok else "V2 quote not on page", {})

    def verify_finding(
        self,
        finding: Finding,
        evidence: Mapping[str, Evidence],
        claims: Mapping[str, Any] | None = None,
    ) -> list[_Outcome]:
        out: list[_Outcome] = []
        for eid in finding.evidence_ids:
            ev = evidence.get(eid)
            out.append(
                _Outcome(eid, False, "V1 evidence missing", {})
                if ev is None
                else self.verify(ev, finding_id=finding.finding_id)
            )
        return out


def profile(*, private: bool = False, tools: int = 20) -> ProfileView:
    caps = BudgetCaps(tools=tools, tokens=200_000, wall_ms=600_000, cost_usd=Decimal(5))
    return ProfileView(
        id="private" if private else "cloud",
        hash="0" * 64,
        kind="private" if private else "cloud",
        version=1,
        location_policy="LOCAL_ONLY" if private else "CLOUD_ALLOWED",
        web_mode="OFFLINE_SNAPSHOT",
        max_budgets={"small": caps, "medium": caps, "large": caps},
        handoff_gate="auto",
        max_parallel_units=1,  # scripted replies are consumed in order: one unit at a time
    )


def request(task: Mapping[str, Any], *, profile_id: str = "cloud") -> Request:
    return Request(
        schema_version=SCHEMA_VERSION,
        request_id="REQ-SYN-RV-10B",
        correlation_id="COR-SYN-RV-10B",
        caller="amber",
        project_id="P-SYN-DC1",
        package_id="SYN-DC1-GEN",
        document_ids=[DOC_SPEC, DOC_QUOTE],
        jurisdiction_profile_id="private_us_conservative",
        deployment_profile_id=profile_id,
        task=dict(task),
        access=Access(roles=["procurement_manager"], price_view=False),
    )


class CheckerRouter(httpx.AsyncBaseTransport):
    """Sends `checker` service calls to the fake checker and every other call to `inner`, so
    one `RecordingTransport` keeps both and the replay serves both."""

    def __init__(self, inner: httpx.AsyncBaseTransport, checker: httpx.AsyncBaseTransport) -> None:
        self._inner, self._checker = inner, checker

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        target = self._checker if request.url.host == "checker" else self._inner
        return await target.handle_async_request(request)


def rulepack(settings: Mapping[str, Any] | None = None) -> Any:
    """The reviewer rule pack, with test overrides (a new hash, so the config cache reloads)."""
    view = load_rulepack("reviewer")
    if not settings:
        return view
    values = {**view.values, **settings}
    digest = hashlib.sha256(repr(sorted(values.items())).encode()).hexdigest()
    return replace(view, values=MappingProxyType(values), hash=digest)


def gateway_over(transport: Any, profile_id: str) -> LLMGateway:
    return LLMGateway(
        standard_models(),
        profile_id,
        get_http_client=stub_http_client_factory(StubEgressGuard(), transport),
        environ=ENV,
        clock=fixed_clock(),
        new_id=counter_ids(),
    )


def replay_gateway(name: str, profile_id: str) -> tuple[LLMGateway, ReplayTransport]:
    replay = ReplayTransport.load(FIXTURES / f"{name}.json")
    return gateway_over(replay, profile_id), replay


@dataclass
class ModelRun:
    envelope: Envelope
    sink: FakeEventSink
    ctx: RunContext


def make_ctx(
    findings: StoreFindings,
    task: Mapping[str, Any],
    *,
    tool: str,
    mode: str,
    llm: LLMGateway,
    private: bool = False,
    tools: int = 20,
    sink: FakeEventSink | None = None,
    settings: Mapping[str, Any] | None = None,
    store: SpecialistStore | None = None,
) -> RunContext:
    clock = FakeClock()
    sink = sink if sink is not None else FakeEventSink()
    profile_id = "private" if private else "cloud"
    req = request(task, profile_id=profile_id)
    run_id = "RUN-SYN-RV-10B"
    events = RunEvents(
        EventContext(
            run_id=run_id,
            request_id=req.request_id,
            correlation_id=req.correlation_id,
            scope_id=SCOPE_A,
            clock=clock,
            span_id="SP-1",
            actor="agent",
            specialist="reviewer_challenger",
            node_id="N-rv",
        ),
        sink_writer(sink),
    )
    docs = PagedDocs(findings.scopes)
    assert req.access is not None
    return build_run_context(
        request=req,
        specialist_id="reviewer_challenger",
        tool=tool,
        size="small",
        mode="agentic" if mode == "agentic" else "pipeline",
        access=req.access,
        scope_ids=findings.scopes,
        profile=profile(private=private, tools=tools),
        jurisdiction=load_jurisdiction("private_us_conservative"),
        rulepack=rulepack(settings),
        clock=clock,
        llm=llm,
        docs=docs,
        findings=findings,
        store=store if store is not None else NoStore(),
        registries=NoRegistries(),
        events=events,
        blobs=RunBlobs(FakeBlobStore(), SCOPE_A),
        verifier=cast(Any, MixedVerifier(docs)),
        run_id=run_id,
    )


async def run_model_tool(
    findings: StoreFindings,
    task: Mapping[str, Any],
    *,
    tool: str,
    mode: str,
    llm: LLMGateway,
    private: bool = False,
    tools: int = 20,
    settings: Mapping[str, Any] | None = None,
    store: SpecialistStore | None = None,
) -> ModelRun:
    sink = FakeEventSink()
    ctx = make_ctx(
        findings,
        task,
        tool=tool,
        mode=mode,
        llm=llm,
        private=private,
        tools=tools,
        sink=sink,
        settings=settings,
        store=store,
    )
    env = await ReviewerSpecialist().run(tool, ctx.request, ctx)
    return ModelRun(envelope=env, sink=sink, ctx=ctx)


__all__ = [
    "DOC_QUOTE",
    "DOC_SPEC",
    "FIXTURES",
    "SCOPE_A",
    "SCOPE_B",
    "CheckerRouter",
    "EvidenceFindings",
    "MixedVerifier",
    "ModelRun",
    "PagedDocs",
    "doc_evidence",
    "gateway_over",
    "make_ctx",
    "replay_gateway",
    "rulepack",
    "run_model_tool",
]
