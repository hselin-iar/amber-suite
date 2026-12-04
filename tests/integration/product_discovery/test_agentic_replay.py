"""Agentic recorded-replay tests for product_discovery (DOC4 C8, DOC3 §P.4, §P.11)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from amber.core.agent import BudgetHandle, budget_for
from amber.core.contract.registries import ErrorCode, OpenItemReason
from amber.core.evidence import ScopeViolation
from amber.core.llm import ReplayTransport
from amber.core.specialist import BudgetCaps, RunContext
from amber.core.tools import Tool
from amber.core.wiring import EventContext, RunEvents, sink_writer
from amber.specialists.product_discovery.specialist import ProductDiscoverySpecialist
from tests.fakes import FakeEventSink
from tests.integration.toy.replays import gateway_over
from tests.integration.toy.toy import SCOPE_A, SCOPE_B, FakeDocs, make_context

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "llm" / "product_discovery"
DOC_SPEC = "D-SPEC"
SCOPE_SPEC = "S-SPEC"
DOC_M1 = "D-M1"
DOC_M2 = "D-M2"


def _spec_and_docs() -> dict[str, tuple[str, str]]:
    return {
        DOC_SPEC: (SCOPE_SPEC, "Section 26 32 13\nStandby rating MUST be >= 2000 kW."),
        DOC_M1: (SCOPE_A, "Maker Alpha Model ALP-2000\nStandby rating: 2000 kW at 480 V."),
        DOC_M2: (SCOPE_B, "Maker Beta Model BET-2000\nStandby rating: 2000 kW at 480 V."),
    }


def _build_ctx(
    replay_name: str,
    tool: str,
    task: dict[str, object],
    texts: dict[str, tuple[str, str]],
    *,
    tools_cap: int = 12,
    max_parallel_units: int = 1,
) -> tuple[RunContext, ReplayTransport, FakeEventSink]:
    replay = ReplayTransport.load(FIXTURES / f"{replay_name}.json")
    caps = BudgetCaps(tools=tools_cap, tokens=40_000, wall_ms=60_000)
    harness = make_context(task, mode="agentic", texts=texts, max_parallel_units=max_parallel_units)
    profile = harness.ctx.profile.model_copy(
        update={
            "max_budgets": {"small": caps, "medium": caps, "large": caps},
            "max_parallel_units": max_parallel_units,
        }
    )
    scopes = frozenset({SCOPE_SPEC, SCOPE_A, SCOPE_B})
    req = harness.ctx.request.model_copy(
        update={"snapshot_id": "SYN-SNAPSHOT", "document_ids": list(texts)}
    )
    sink = FakeEventSink()
    events = RunEvents(
        EventContext(
            run_id=harness.ctx.run_id,
            request_id=req.request_id,
            correlation_id=req.correlation_id,
            scope_id=SCOPE_SPEC,
            clock=harness.clock,
            span_id="SP-1",
            actor="agent",
            specialist="product_discovery",
            node_id="N-pd",
        ),
        sink_writer(sink),
    )
    ctx = replace(
        harness.ctx,
        specialist_id="product_discovery",
        tool=tool,
        size="small" if tool == "product_discovery.compare_candidates" else "medium",
        mode="agentic",
        llm=gateway_over(replay, "cloud"),
        docs=FakeDocs(scopes, texts),
        scope_ids=scopes,
        events=events,
        profile=profile,
        budget=BudgetHandle(budget_for("small", profile.max_budgets), clock=harness.clock),
        request=req,
    )
    return ctx, replay, sink


@pytest.mark.asyncio
async def test_pd_agentic_find_alternatives_pipeline_parity() -> None:
    docs = _spec_and_docs()
    find_texts = {DOC_SPEC: docs[DOC_SPEC], DOC_M1: docs[DOC_M1]}
    task: dict[str, object] = {
        "item_id": "ITEM-SYN",
        "equipment_class": "generator_diesel",
        "spec_ref": {"document_id": DOC_SPEC, "section": "26 32 13"},
        "reason": "LATE",
        "requested_followups": [],
    }
    ctx, replay, _sink = _build_ctx(
        "pd_agentic_parity", "product_discovery.find_alternatives", task, find_texts
    )
    spec = ProductDiscoverySpecialist()
    env = await spec.run(ctx.tool, ctx.request, ctx)
    assert replay.remaining == 0
    assert env.status == "partial", env.errors
    assert env.run.mode == "agentic"
    assert "pd_lead@v1#" in env.run.prompt_version
    (cand,) = [f for f in env.findings if f.type == "product_discovery.candidate_product"]
    assert cand.payload["maker_entity_text"] == "Maker Alpha"
    assert cand.payload["model"] == "ALP-2000"
    assert all(ev.verified for ev in env.evidence)


@pytest.mark.asyncio
async def test_pd_compare_candidates_cross_candidate_scope_canary() -> None:
    docs = _spec_and_docs()
    task: dict[str, object] = {
        "item_id": "ITEM-SYN-CMP",
        "equipment_class": "generator_diesel",
        "spec_ref": {"document_id": DOC_SPEC, "section": "26 32 13"},
        "reason": "LATE",
        "candidates": [
            {
                "maker_text": "Maker Alpha",
                "model_text": "ALP-2000",
                "datasheet_document_id": DOC_M1,
            },
            {
                "maker_text": "Maker Beta",
                "model_text": "BET-2000",
                "datasheet_document_id": DOC_M2,
            },
        ],
        "requested_followups": [],
    }
    ctx, replay, _sink = _build_ctx(
        "pd_compare_scope_canary", "product_discovery.compare_candidates", task, docs
    )
    spec = ProductDiscoverySpecialist()
    plan = spec.plan_core(ctx)
    assert plan.units is not None
    assert len(plan.units) == 2
    assert plan.units[0].scope_ids == frozenset({SCOPE_SPEC, SCOPE_A})
    assert plan.units[1].scope_ids == frozenset({SCOPE_SPEC, SCOPE_B})
    # Direct Tool.check_document canary: cand-0 unit scope refuses cand-1's DOC_M2
    cand0_ctx = replace(ctx, scope_ids=plan.units[0].scope_ids)
    Tool.check_document(cand0_ctx, DOC_M1)
    with pytest.raises(ScopeViolation):
        Tool.check_document(cand0_ctx, DOC_M2)

    # Full run refuses cross-candidate read in AgentLoop and releases zero findings
    env = await spec.run(ctx.tool, ctx.request, ctx)
    assert replay.remaining == 0
    assert env.status == "blocked"
    assert any(err.code == ErrorCode.SCOPE_VIOLATION for err in env.errors)
    assert not env.findings
    assert not any("Maker Beta" in str(ev.quote) for ev in env.evidence)


@pytest.mark.asyncio
async def test_pd_compare_candidates_budget_exhaustion_is_partial_with_open_item() -> None:
    docs = _spec_and_docs()
    task: dict[str, object] = {
        "item_id": "ITEM-SYN-CMP",
        "equipment_class": "generator_diesel",
        "spec_ref": {"document_id": DOC_SPEC, "section": "26 32 13"},
        "reason": "LATE",
        "candidates": [
            {
                "maker_text": "Maker Alpha",
                "model_text": "ALP-2000",
                "datasheet_document_id": DOC_M1,
            },
            {
                "maker_text": "Maker Beta",
                "model_text": "BET-2000",
                "datasheet_document_id": DOC_M2,
            },
        ],
        "requested_followups": [],
    }
    ctx, replay, _sink = _build_ctx(
        "pd_compare_budget_partial",
        "product_discovery.compare_candidates",
        task,
        docs,
        tools_cap=4,
    )
    env = await ProductDiscoverySpecialist().run(ctx.tool, ctx.request, ctx)
    assert replay.remaining == 0
    assert env.status == "partial", env.errors
    assert any(err.code == ErrorCode.BUDGET_EXHAUSTED for err in env.errors)
    assert any(oi.reason_code == OpenItemReason.EVIDENCE_INSUFFICIENT for oi in env.open_items)
    assert len(env.findings) == 1
    assert env.findings[0].payload["model"] == "ALP-2000"


@pytest.mark.asyncio
async def test_pd_agentic_fabrication_gate_catches_ungrounded_claim() -> None:
    docs = _spec_and_docs()
    find_texts = {DOC_SPEC: docs[DOC_SPEC], DOC_M1: docs[DOC_M1]}
    task: dict[str, object] = {
        "item_id": "ITEM-SYN",
        "equipment_class": "generator_diesel",
        "spec_ref": {"document_id": DOC_SPEC, "section": "26 32 13"},
        "reason": "LATE",
        "requested_followups": [],
    }
    ctx, replay, sink = _build_ctx(
        "pd_fabrication_gate", "product_discovery.find_alternatives", task, find_texts
    )
    env = await ProductDiscoverySpecialist().run(ctx.tool, ctx.request, ctx)
    assert replay.remaining == 0
    assert env.status == "partial", env.errors
    assert any(
        c.check_id == "AGENT_CLAIM" and c.result == "fail" and c.location == "pd-fake"
        for c in env.checks_run
    )
    assert any(
        c.check_id == "PD-V1" and c.result == "fail" and c.location == "pd-fake"
        for c in env.checks_run
    )
    verifications = [
        e for e in sink.events if e.kind == "domain.product_discovery.candidate_verification"
    ]
    assert verifications
    assert all(not gate["passed"] for event in verifications for gate in event.payload["gates"])
    assert [f.payload["model"] for f in env.findings] == ["ALP-2000"]
    assert not any("XYZ-999" in str(f.payload) for f in env.findings)


@pytest.mark.asyncio
async def test_pd_compare_candidates_by_product_isolates_scopes() -> None:
    from amber.core.contract import Finding
    from amber.core.contract.tasks.product_discovery import CandidateProductPayload
    from amber.specialists.product_discovery.domain.identity import product_id as _product_id
    from amber.specialists.product_discovery.domain.normalize import normalize_text as _norm_text

    class _LocalFindings:
        def __init__(self, findings: dict[str, Finding]) -> None:
            self._findings = findings

        def get(self, finding_id: str) -> Finding:
            return self._findings[finding_id]

        def for_result(self, result_id: str) -> list[Finding]:
            del result_id
            return []

    docs = _spec_and_docs()
    prod_id = _product_id(_norm_text("Maker Alpha"), "ALP-2000", None)
    task: dict[str, object] = {
        "item_id": "ITEM-SYN-PROD",
        "equipment_class": "generator_diesel",
        "spec_ref": {"document_id": DOC_SPEC, "section": "26 32 13"},
        "reason": "LATE",
        "origin_finding_ids": ["F-UP-PD-1"],
        "candidates": [{"product_id": prod_id}],
        "requested_followups": [],
    }
    ctx, _replay, _sink = _build_ctx(
        "pd_agentic_parity", "product_discovery.compare_candidates", task, docs
    )
    upstream_finding = Finding.model_validate(
        {
            "finding_id": "F-UP-PD-1",
            "specialist": "product_discovery",
            "type": "product_discovery.candidate_product",
            "subject_key": f"product:{prod_id}",
            "severity": "info",
            "statement": "Maker Alpha datasheet verified in prior run.",
            "evidence_ids": ["E-UP-1"],
            "confidence": {
                "band": "medium",
                "kind": "extraction",
                "calibration": "uncalibrated",
                "method": "product_document_text",
            },
            "payload": CandidateProductPayload(
                product_id=prod_id,
                product_version="v1",
                maker_entity_text="Maker Alpha",
                model="ALP-2000",
                identity_status="VERIFIED_USER_DOCUMENT",
                verify_span_evidence_id="E-UP-1",
                source_kind="USER_DOCUMENT",
                source_document_id=DOC_M1,
                gate_report_ref="blob://upstream/1",
            ).model_dump(mode="json"),
        }
    )
    ctx_pipe = replace(
        ctx,
        mode="pipeline",
        findings=_LocalFindings({"F-UP-PD-1": upstream_finding}),
    )
    spec = ProductDiscoverySpecialist()
    plan = spec.plan_core(ctx_pipe)
    assert plan.units is not None
    assert len(plan.units) == 1
    assert plan.units[0].scope_ids == frozenset({SCOPE_SPEC, SCOPE_A})
    assert SCOPE_B not in plan.units[0].scope_ids

    env = await spec.run(ctx_pipe.tool, ctx_pipe.request, ctx_pipe)
    assert env.status == "partial", env.errors
    cands = [f for f in env.findings if f.type == "product_discovery.candidate_product"]
    assert len(cands) == 1
    assert cands[0].payload["product_id"] == prod_id
    assert cands[0].payload["maker_entity_text"] == "Maker Alpha"
