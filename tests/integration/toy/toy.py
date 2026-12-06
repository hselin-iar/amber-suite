"""A toy specialist over fake documents that exercises every shell hook (DOC4 A6, A7).

Two scopes, one document each. The pipeline lists documents, reads page 1 of the first one in the
unit's scope, cites a quote and turns it into one finding. `ToySpecialist` keeps the default
`plan_core`; `UnitToySpecialist` plans one unit per scope with the budgets the test asks for.
In agentic mode (A7) the model picks the tool calls and the `claim` code step turns the verified
pass-2 claims into findings; a recorded replay of the same calls gives the same envelope.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar

from amber.core.agent.budget import Budget
from amber.core.agent.loop import CLAIMS
from amber.core.agent.pipeline import CoreOutcome, GateEffect, PipelineSpec, Step, UnitState
from amber.core.agent.two_pass import AgentClaim
from amber.core.contract.base import SCHEMA_VERSION, SpecialistId, StrictModel
from amber.core.contract.envelope import Access, Envelope, Request
from amber.core.contract.evidence import Evidence, Locator
from amber.core.contract.finding import Confidence, Finding, Value
from amber.core.contract.ids import evidence_id, finding_id, subject_key
from amber.core.contract.registries import EvidenceSide, EvidenceTier, TolerantDataClass
from amber.core.ingest.models import DocumentRecord, PageData, TableData, Token
from amber.core.llm import LLMGateway, load_models
from amber.core.specialist import (
    BaseSpecialist,
    BudgetCaps,
    CorePlan,
    CoreUnit,
    Phase,
    ProfileView,
    RunContext,
    ToolEntry,
)
from amber.core.store.repos import EventContext
from amber.core.tools.base import ToolSet, record_evidence
from amber.core.tools.shared import shared_toolset
from amber.core.wiring import (
    CONFIG_ROOT,
    RunBlobs,
    RunEvents,
    build_run_context,
    load_jurisdiction,
    load_rulepack,
    sink_writer,
)
from tests.fakes import FakeBlobStore, FakeClock, FakeEventSink

TOY_ID: SpecialistId = "reviewer_challenger"
"""A real SpecialistId is required by the locked Literal; the toy is never registered globally."""
TOY_TOOL = "toy.read_value"
SCOPE_A, SCOPE_B = "S-A", "S-B"
DOC_A, DOC_B = "D-A", "D-B"
FORBIDDEN_KEY = "award_to"


class ToyTask(StrictModel):
    label: str


# --- fakes behind the RunContext protocols --------------------------------------------------------


@dataclass
class FakeDocs:
    """Run-wide document reader over in-memory pages (scope-checked like A4's reader)."""

    scope_ids: frozenset[str]
    texts: Mapping[str, tuple[str, str]]
    """document_id -> (scope_id, page 1 text)."""

    def document(self, document_id: str) -> DocumentRecord:
        scope, _ = self.texts[document_id]
        if scope not in self.scope_ids:
            raise PermissionError(document_id)
        return DocumentRecord(
            document_id=document_id,
            scope_id=scope,
            doc_type="spec",
            version="1",
            document_version_hash="sha-" + document_id,
            path=None,
            page_count=1,
        )

    def page_count(self, document_id: str) -> int:
        return 1

    def page(self, document_id: str, page_no: int) -> PageData:
        self.document(document_id)
        text = self.texts[document_id][1]
        return PageData(
            document_id=document_id,
            page_no=page_no,
            width=612.0,
            height=792.0,
            rotation=0,
            route="text",
            tokens=(),
            text=text,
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
            evidence_id=evidence_id([document_id, locator.page, quote]),
            tier=EvidenceTier.DOCUMENT_TEXT,
            side=EvidenceSide.REQUIREMENT,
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


@dataclass(frozen=True)
class FakeResult:
    evidence_id: str
    verified: bool
    message: str
    checks: Mapping[str, Any]


class FakeVerifier:
    """V1-V4 stand-in: evidence verifies when it exists and carries a quote, and (V3) a claimed
    text value occurs in the quote."""

    def verify(
        self, evidence: Evidence, claim: Any = None, *, finding_id: str | None = None
    ) -> FakeResult:
        if not evidence.quote:
            return FakeResult(evidence.evidence_id, False, "quote not found", {})
        value = getattr(claim, "value", None)
        if isinstance(value, str) and value not in evidence.quote:
            reason = f"quote says {evidence.quote!r}, claim says {value!r}"
            check = {"status": "fail", "reason": reason, "repairable": True}
            return FakeResult(evidence.evidence_id, False, f"V3 failed: {reason}", {"V3": check})
        return FakeResult(evidence.evidence_id, True, "ok", {})

    def verify_finding(
        self,
        finding: Finding,
        evidence: Mapping[str, Evidence],
        claims: Mapping[str, Any] | None = None,
    ) -> Sequence[FakeResult]:
        out: list[FakeResult] = []
        for ev_id in finding.evidence_ids:
            ev = evidence.get(ev_id)
            out.append(
                self.verify(ev) if ev is not None else FakeResult(ev_id, False, "missing", {})
            )
        return out


class NoFindings:
    def get(self, finding_id: str) -> Finding:
        raise KeyError(finding_id)

    def for_result(self, result_id: str) -> list[Finding]:
        return []


class NoRegistries:
    def sources(self) -> list[str]:
        return []

    async def query(self, source_id: str, query: Mapping[str, str]) -> list[Mapping[str, Any]]:
        raise KeyError(source_id)


@dataclass(frozen=True)
class NoStore:
    write_scope: str = SCOPE_A

    def repo(self, repo_type: Any) -> Any:
        raise RuntimeError("the toy has no tables")


# --- the toy -------------------------------------------------------------------------------------


def _first_doc(state: UnitState) -> str:
    listed = state.observations["list"]
    return listed.documents[0].document_id


def _finding(ev: Evidence, value: str) -> Finding:
    doc = ev.document_id or ""
    subject = {"document_id": doc}
    return Finding(
        finding_id=finding_id("toy_value", subject, [ev.evidence_id]),
        subject_key=subject_key("toy", subject),
        type="toy_value",
        statement=f"{doc} states the rating",
        severity="info",
        values=[Value(field="rating", value=value, status="ok", evidence_ids=[ev.evidence_id])],
        confidence=Confidence(
            band="high", kind="extraction", calibration="uncalibrated", method="toy.code"
        ),
        evidence_ids=[ev.evidence_id],
    )


def _claim(ctx: RunContext, state: UnitState) -> list[str]:
    """Code step: one finding per verified claim (agentic), or one citing the evidence recorded
    by the `cite` step (pipeline)."""
    if ctx.mode == "agentic":
        claims: list[AgentClaim] = state.observations.get(CLAIMS, [])
        for claim in claims:
            ev = state.evidence[claim.evidence_ids[0]]
            state.findings.append(_finding(ev, claim.value or ev.quote))
        return [c.claim_id for c in claims]
    ev: Evidence = state.observations["cite"]
    record_evidence(ev)
    state.findings.append(_finding(ev, ev.quote))
    return [ev.evidence_id]


PIPELINE = PipelineSpec(
    steps=(
        Step("list", "list_documents"),
        Step("read", "read_page", args=lambda s: {"document_id": _first_doc(s), "page": 1}),
        Step(
            "cite",
            "cite",
            args=lambda s: {
                "document_id": _first_doc(s),
                "locator": {"page": 1, "bbox": None},
                "quote": "rated 480 V",
            },
        ),
        Step("claim", _claim),
    )
)


@dataclass
class ToyRules:
    version: str = "toy-1.0.0"
    seen: list[str] = field(default_factory=lambda: [])
    gate: GateEffect | None = None

    def apply(self, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
        self.seen.extend(f.finding_id for f in outcome.findings)
        if self.gate is not None:
            outcome.gates.append(self.gate)
        return outcome


class ToySpecialist(BaseSpecialist):
    id: ClassVar[SpecialistId] = TOY_ID
    version: ClassVar[str] = "0.0.1"
    tools: ClassVar[Mapping[str, ToolEntry]] = {
        TOY_TOOL: ToolEntry(ToyTask, ("toy_value",), "small", "Read a rated value (toy).")
    }

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.rules_pack = ToyRules()
        self.empty_toolset = False

    def toolset(self, ctx: RunContext) -> ToolSet:
        return ToolSet.empty() if self.empty_toolset else shared_toolset()

    def pipeline(self, tool: str) -> PipelineSpec:
        return PIPELINE

    def rules(self) -> ToyRules:
        return self.rules_pack

    def pre_validate(self, raw_task: dict[str, Any], ctx: RunContext) -> Envelope | None:
        self.calls.append("pre_validate")
        if FORBIDDEN_KEY in raw_task:
            return self.policy_blocked(ctx, f"forbidden key {FORBIDDEN_KEY}", field="/task")
        return None

    async def pre_core(self, tool: str, task: StrictModel, ctx: RunContext) -> Any:
        self.calls.append("pre_core")
        return {"label": getattr(task, "label", None)}

    async def post_core(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
        self.calls.append("post_core")
        return outcome

    def assemble(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> Envelope:
        self.calls.append("assemble")
        return super().assemble(tool, outcome, ctx)


class UnitToySpecialist(ToySpecialist):
    """One unit per scope; `unit_tools` gives each unit's tool-call cap."""

    def __init__(self, unit_tools: Mapping[str, int]) -> None:
        super().__init__()
        self.unit_tools = dict(unit_tools)

    def plan_core(self, ctx: RunContext) -> CorePlan:
        self.calls.append("plan_core")
        units = [
            CoreUnit(
                unit_id=scope,
                scope_ids=frozenset({scope}),
                sub_budget=ctx.budget.child(
                    Budget(tools=tools, tokens=1000, cost=None, wall_ms=60_000)
                ),
            )
            for scope, tools in self.unit_tools.items()
        ]
        phase = Phase(
            name="per_scope",
            toolset_phase="core",
            prompt_ids=[],
            budget_share=Decimal(1),
            per_unit=True,
        )
        return CorePlan(phases=[phase], units=units)


# --- context building -----------------------------------------------------------------------------


def profile(max_parallel_units: int = 4) -> ProfileView:
    caps = BudgetCaps(tools=10, tokens=10_000, wall_ms=60_000)
    return ProfileView(
        id="cloud",
        hash="0" * 64,
        kind="cloud",
        version=1,
        location_policy="CLOUD_ALLOWED",
        web_mode="OFFLINE_SNAPSHOT",
        max_budgets={"small": caps, "medium": caps, "large": caps},
        handoff_gate="auto",
        max_parallel_units=max_parallel_units,
    )


def request(task: dict[str, Any], document_ids: list[str] | None = None) -> Request:
    return Request(
        schema_version=SCHEMA_VERSION,
        request_id="REQ-1",
        correlation_id="COR-1",
        caller="amber",
        project_id="P-1",
        package_id=None,
        document_ids=document_ids if document_ids is not None else [DOC_A, DOC_B],
        jurisdiction_profile_id="private_us_conservative",
        deployment_profile_id="cloud",
        task=task,
    )


@dataclass
class Harness:
    ctx: RunContext
    sink: FakeEventSink
    blobs: FakeBlobStore
    clock: FakeClock


def make_context(
    task: dict[str, Any],
    *,
    mode: str = "pipeline",
    texts: Mapping[str, tuple[str, str]] | None = None,
    max_parallel_units: int = 4,
    llm: LLMGateway | None = None,
    sink: FakeEventSink | None = None,
) -> Harness:
    clock = FakeClock()
    sink = sink if sink is not None else FakeEventSink()
    blob_store = FakeBlobStore()
    scopes = frozenset({SCOPE_A, SCOPE_B})
    texts = texts or {
        DOC_A: (SCOPE_A, "Switchgear rated 480 V, 3 phase."),
        DOC_B: (SCOPE_B, "Generator rated 480 V standby."),
    }
    req = request(task)
    run_id = "RUN-TOY"
    events = RunEvents(
        EventContext(
            run_id=run_id,
            request_id=req.request_id,
            correlation_id=req.correlation_id,
            scope_id=SCOPE_A,
            clock=clock,
            span_id="SP-1",
            actor="agent",
            specialist=TOY_ID,
            node_id="N-toy",
        ),
        sink_writer(sink),
    )
    ctx = build_run_context(
        request=req,
        specialist_id=TOY_ID,
        tool=TOY_TOOL,
        size="small",
        mode="agentic" if mode == "agentic" else "pipeline",
        access=Access(roles=["estimator"], price_view=False),
        scope_ids=scopes,
        profile=profile(max_parallel_units),
        jurisdiction=load_jurisdiction("private_us_conservative"),
        rulepack=load_rulepack("reviewer"),
        clock=clock,
        # environ={}: no BYOK key is ever visible, so a test never reaches a real endpoint
        llm=llm or LLMGateway(load_models(CONFIG_ROOT / "models.yaml"), "cloud", environ={}),
        docs=FakeDocs(scopes, texts),
        findings=NoFindings(),
        store=NoStore(),
        registries=NoRegistries(),
        events=events,
        blobs=RunBlobs(blob_store, SCOPE_A),
        verifier=FakeVerifier(),
        run_id=run_id,
    )
    return Harness(ctx=ctx, sink=sink, blobs=blob_store, clock=clock)
