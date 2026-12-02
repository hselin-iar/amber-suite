"""Code-only reviewer harness: real shell, real verifier, a findings store fake, and an LLM
gateway that fails the test on any call (DOC3-RC §P.13 row 7: zero model calls)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, cast

from amber.core.contract.base import SCHEMA_VERSION
from amber.core.contract.envelope import Access, Envelope, Request
from amber.core.contract.evidence import Evidence
from amber.core.contract.finding import Confidence, Finding, Value
from amber.core.llm import LLMGateway
from amber.core.specialist import BudgetCaps, DocumentReader, ProfileView
from amber.core.store import ScopeViolation
from amber.core.store.repos import EventContext
from amber.core.verifier import Claim, Verifier, VerifierResult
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
from tests.integration.toy.toy import NoRegistries, NoStore

SCOPE_A, SCOPE_B, SCOPE_OTHER = "SCOPE-PKG", "SCOPE-VENDOR", "SCOPE-ELSEWHERE"


class ModelCalled(AssertionError):
    """The code-only path made a model call."""


class NoModelGateway:
    """Every attribute access is a model use; the code lane must make none."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name: str) -> Any:
        self.calls.append(name)
        raise ModelCalled(f"ctx.llm.{name} used on the code-only path")


@dataclass(frozen=True)
class Outcome:
    evidence_id: str
    verified: bool
    message: str
    checks: Mapping[str, Any]


def _outcome(r: VerifierResult) -> Outcome:
    """`VerifierResult.checks` is keyed by `CheckName`; the shell's protocol reads `str` keys."""
    return Outcome(r.evidence_id, r.verified, r.message, {str(k): v for k, v in r.checks.items()})


class RealVerifier:
    """The real verifier behind `ctx.verifier`: computed evidence re-runs its calc, no docs."""

    def __init__(self) -> None:
        self._inner = Verifier(None, prose_min_ratio=Decimal(90))

    def verify(
        self, evidence: Evidence, claim: Any = None, *, finding_id: str | None = None
    ) -> Outcome:
        assert claim is None or isinstance(claim, Claim)
        return _outcome(self._inner.verify(evidence, claim, finding_id=finding_id))

    def verify_finding(
        self,
        finding: Finding,
        evidence: Mapping[str, Evidence],
        claims: Mapping[str, Any] | None = None,
    ) -> Sequence[Outcome]:
        return [_outcome(r) for r in self._inner.verify_finding(finding, evidence, claims)]


class NoDocs:
    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"ctx.docs.{name} used on the code-only path")


@dataclass
class StoreFindings:
    """`ctx.findings` over stored findings with their scopes; other scopes raise like core."""

    rows: dict[str, tuple[str, Finding]] = field(default_factory=lambda: {})
    scopes: frozenset[str] = frozenset({SCOPE_A, SCOPE_B})

    def add(self, finding: Finding, scope: str = SCOPE_A) -> Finding:
        self.rows[finding.finding_id] = (scope, finding)
        return finding

    def get(self, finding_id: str) -> Finding:
        scope, finding = self.rows[finding_id]
        if scope not in self.scopes:
            raise ScopeViolation(f"{finding_id} is outside the run's scopes")
        return finding

    def for_result(self, result_id: str) -> list[Finding]:
        return []


def producer_finding(
    finding_id: str,
    wire_type: str,
    *,
    payload: Mapping[str, Any] | None = None,
    values: Mapping[str, Any] | None = None,
    severity: str = "review",
    freshness: str = "fresh",
    evidence_ids: list[str] | None = None,
    kind: str = "extraction",
) -> Finding:
    return Finding.model_validate(
        {
            "finding_id": finding_id,
            "subject_key": f"SK-{finding_id.removeprefix('F-')}",
            "type": wire_type,
            "statement": f"{wire_type} (synthetic)",
            "severity": severity,
            "values": [
                Value(field=k, value=v, status="ok").model_dump(mode="json")
                for k, v in (values or {}).items()
            ],
            "confidence": Confidence(
                band="high", kind=cast(Any, kind), calibration="uncalibrated", method="code"
            ).model_dump(mode="json"),
            "evidence_ids": ["E-SYNPRODUCER0000000000000001"]
            if evidence_ids is None
            else evidence_ids,
            "freshness": freshness,
            "payload": dict(payload or {}),
        }
    )


def profile() -> ProfileView:
    caps = BudgetCaps(tools=10, tokens=40_000, wall_ms=60_000, cost_usd=Decimal(1))
    return ProfileView(
        id="cloud",
        hash="0" * 64,
        kind="cloud",
        version=1,
        location_policy="CLOUD_ALLOWED",
        web_mode="OFFLINE_SNAPSHOT",
        max_budgets={"small": caps, "medium": caps, "large": caps},
        handoff_gate="auto",
        max_parallel_units=4,
    )


def request(task: Mapping[str, Any], *, price_view: bool = False) -> Request:
    return Request(
        schema_version=SCHEMA_VERSION,
        request_id="REQ-SYN-RV-CC-1",
        correlation_id="COR-SYN-RV-CC-1",
        caller="amber",
        project_id="P-SYN-DC1",
        package_id="SYN-DC1-GEN",
        jurisdiction_profile_id="private_us_conservative",
        deployment_profile_id="cloud",
        task=dict(task),
        access=Access(roles=["procurement_manager"], price_view=price_view),
    )


@dataclass
class Run:
    envelope: Envelope
    llm: NoModelGateway
    sink: FakeEventSink


async def run_tool(
    findings: StoreFindings,
    task: Mapping[str, Any],
    *,
    tool: str = "reviewer.check_consistency",
    price_view: bool = False,
    req: Request | None = None,
) -> Run:
    clock = FakeClock()
    sink = FakeEventSink()
    req = req or request(task, price_view=price_view)
    run_id = "RUN-SYN-RV-CC-1"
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
    llm = NoModelGateway()
    assert req.access is not None
    ctx = build_run_context(
        request=req,
        specialist_id="reviewer_challenger",
        tool=tool,
        size="small",
        mode="agentic",
        access=req.access,
        scope_ids=findings.scopes,
        profile=profile(),
        jurisdiction=load_jurisdiction("private_us_conservative"),
        rulepack=load_rulepack("reviewer"),
        clock=clock,
        llm=cast(LLMGateway, llm),
        docs=cast(DocumentReader, NoDocs()),
        findings=findings,
        store=NoStore(),
        registries=NoRegistries(),
        events=events,
        blobs=RunBlobs(FakeBlobStore(), SCOPE_A),
        verifier=RealVerifier(),
        run_id=run_id,
    )
    env = await ReviewerSpecialist().run(tool, ctx.request, ctx)
    return Run(envelope=env, llm=llm, sink=sink)
