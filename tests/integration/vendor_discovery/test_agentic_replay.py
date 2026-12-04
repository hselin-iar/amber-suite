"""Agentic recorded-replay tests for vendor_discovery (DOC4 C8, DOC3 §P.4, §P.11)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from amber.core.agent import BudgetHandle, budget_for
from amber.core.contract.registries import ErrorCode, OpenItemReason
from amber.core.ingest import Cell, DocumentRecord, PageData, TableData
from amber.core.llm import ReplayTransport
from amber.core.specialist import BudgetCaps, RunContext
from amber.specialists.vendor_discovery.specialist import VendorDiscoverySpecialist
from tests.integration.toy.replays import gateway_over
from tests.integration.toy.toy import DOC_A, SCOPE_A, make_context

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "llm" / "vendor_discovery"


def _task() -> dict[str, object]:
    return {
        "need": {
            "kind": "PRODUCT_CLASS",
            "equipment_class": "ats",
            "scope_summary": "Transfer switches",
        },
        "region": {"anchor": {"country": "US", "iso_3166_2": "US-VA"}},
        "roles": ["STOCKING_DISTRIBUTOR"],
        "source_classes": ["PROJECT_LIST"],
    }


def _run_replay(name: str, *, tools_cap: int = 10) -> tuple[RunContext, ReplayTransport]:
    text = "Dealer Name\nSynthetic Supply"
    replay = ReplayTransport.load(FIXTURES / f"{name}.json")
    caps = BudgetCaps(tools=tools_cap, tokens=20_000, wall_ms=60_000)
    harness = make_context(_task(), mode="agentic", texts={DOC_A: (SCOPE_A, text)})
    profile = harness.ctx.profile.model_copy(
        update={"max_budgets": {"small": caps, "medium": caps, "large": caps}}
    )
    ctx = replace(
        harness.ctx,
        specialist_id="vendor_discovery",
        tool="vendor_discovery.find_vendors",
        size="medium",
        mode="agentic",
        llm=gateway_over(replay, "cloud"),
        profile=profile,
        budget=BudgetHandle(budget_for("medium", profile.max_budgets), clock=harness.clock),
        scope_ids=frozenset({SCOPE_A}),
        request=harness.ctx.request.model_copy(
            update={"snapshot_id": "SYN-SNAPSHOT", "document_ids": [DOC_A]}
        ),
    )
    return ctx, replay


@pytest.mark.asyncio
async def test_vd_agentic_complete_replay_matches_pipeline_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ag_ctx, replay = _run_replay("find_vendors_agentic_complete")
    spec = VendorDiscoverySpecialist()
    ag_env = await spec.run(ag_ctx.tool, ag_ctx.request, ag_ctx)
    assert ag_env.status == "partial", ag_env.errors
    assert ag_env.run.mode == "agentic"
    assert replay.remaining == 0
    assert "vd_lead@v1#" in ag_env.run.prompt_version
    (ag_lead,) = ag_env.findings
    assert ag_lead.type == "vendor_discovery.vendor_lead_unranked"
    assert ag_lead.payload["surface_name"] == "Synthetic Supply"
    assert all(ev.verified for ev in ag_env.evidence)
    assert ag_env.run.budget_used["tools"] >= 3
    assert ag_env.run.budget_used["tokens"] > 0

    pipe_h = make_context(
        _task(), mode="pipeline", texts={DOC_A: (SCOPE_A, "Dealer Name\nSynthetic Supply")}
    )
    original_page = pipe_h.ctx.docs.page
    original_doc = pipe_h.ctx.docs.document
    table = TableData(
        table_id="SYN-VENDOR-LIST",
        page_no=1,
        header=(Cell("Dealer Name"),),
        rows=((Cell("Synthetic Supply"),),),
    )

    def _pipe_page(_reader: object, document: str, number: int) -> PageData:
        return replace(original_page(document, number), tables=(table,))

    def _pipe_doc(_reader: object, document: str) -> DocumentRecord:
        return replace(original_doc(document), doc_type="project_vendor_list")

    monkeypatch.setattr(type(pipe_h.ctx.docs), "page", _pipe_page)
    monkeypatch.setattr(type(pipe_h.ctx.docs), "document", _pipe_doc)
    pipe_ctx = replace(
        pipe_h.ctx,
        specialist_id="vendor_discovery",
        tool="vendor_discovery.find_vendors",
        size="medium",
        mode="pipeline",
        scope_ids=frozenset({SCOPE_A}),
        request=pipe_h.ctx.request.model_copy(
            update={"snapshot_id": "SYN-SNAPSHOT", "document_ids": [DOC_A]}
        ),
    )
    pipe_env = await spec.run(pipe_ctx.tool, pipe_ctx.request, pipe_ctx)
    assert pipe_env.run.mode == "pipeline"
    assert ag_env.status == pipe_env.status
    (pipe_lead,) = pipe_env.findings
    assert ag_lead.type == pipe_lead.type
    assert ag_lead.subject_key == pipe_lead.subject_key
    assert ag_lead.payload["surface_name"] == pipe_lead.payload["surface_name"]
    assert ag_lead.payload["identity_status"] == pipe_lead.payload["identity_status"]


@pytest.mark.asyncio
async def test_vd_agentic_budget_exhaustion_sets_budget_error_and_open_item() -> None:
    ctx, replay = _run_replay("find_vendors_agentic_budget", tools_cap=2)
    env = await VendorDiscoverySpecialist().run(ctx.tool, ctx.request, ctx)
    assert replay.remaining == 0
    assert env.status == "abstained"
    assert any(err.code == ErrorCode.BUDGET_EXHAUSTED for err in env.errors)
    assert any(oi.reason_code == OpenItemReason.EVIDENCE_INSUFFICIENT for oi in env.open_items)
    assert not env.findings


@pytest.mark.asyncio
async def test_vd_agentic_refuses_fabricated_document_target() -> None:
    ctx, replay = _run_replay("find_vendors_agentic_bad_target")
    env = await VendorDiscoverySpecialist().run(ctx.tool, ctx.request, ctx)
    assert replay.remaining == 0
    assert env.status == "partial", env.errors
    assert any(
        check.check_id == "AGENT_TOOL_TARGET" and check.result == "fail" for check in env.checks_run
    )
    (lead,) = env.findings
    assert lead.payload["surface_name"] == "Synthetic Supply"
    assert not any("Fabricated" in str(f.payload) for f in env.findings)
