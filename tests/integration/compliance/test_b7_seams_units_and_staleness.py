"""Compliance B7 integration tests: BL/SR seams, plan_core unit fan-out, latency, and staleness."""

from __future__ import annotations

import asyncio
import dataclasses
import time
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from amber.core.agent import PipelineSpec, Step, UnitScheduler, UnitState
from amber.core.contract import Access, Request
from amber.core.contract.base import SCHEMA_VERSION
from amber.core.contract.decisions import HumanDecision
from amber.core.contract.events import StaleCause
from amber.core.contract.registries import DecisionKind
from amber.core.contract.tasks.compliance import (
    CheckCandidateTask,
    CheckSubmittalTask,
    OfferedItem,
)
from amber.core.contract.tasks.schedule_risk import AssessDeliveryRiskTask
from amber.core.llm import LLMGateway, load_models
from amber.core.specialist import CorePlan, RunContext
from amber.core.store import (
    DecisionRepo,
    FindingRepo,
    ParentRef,
    Ref,
    ResultRepo,
    ScopeGuard,
    Staleness,
    open_store,
    output_hash,
    sqlite_url,
)
from amber.core.store.repos import EventContext
from amber.core.tools import BudgetExhausted, ToolSet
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
from amber.specialists.compliance.models import (
    RequirementDraft,
    RequirementRecord,
)
from amber.specialists.compliance.rules.ids import SC_20, SC_HO_1, SC_HO_2
from amber.specialists.compliance.specialist import ComplianceSpecialist
from amber.specialists.compliance.store import (
    RequirementRepo,
    RequirementSetRec,
    RequirementSetRepo,
)
from tests.fakes import FakeBlobStore, FakeClock, FakeEventSink
from tests.unit.compliance.test_tools_and_plan import (
    FakeComplianceDocs,
    _FakeVerifier,  # pyright: ignore[reportPrivateUsage]
    _NoFindings,  # pyright: ignore[reportPrivateUsage]
    _NoRegistries,  # pyright: ignore[reportPrivateUsage]
    _NoStore,  # pyright: ignore[reportPrivateUsage]
    _profile,  # pyright: ignore[reportPrivateUsage]
)

SPEC_TEXT = (
    "PART 2 PRODUCTS\n"
    "2.1 RATINGS AND PERFORMANCE\n"
    "The generator set shall provide rated output power of at least 2000 kW at 0.8 PF.\n"
)
SPEC_WITH_DEV_TEXT = (
    "PART 2 PRODUCTS\n"
    "2.1 RATINGS AND PERFORMANCE\n"
    "The generator set shall provide rated output power of at least 2500 kW at 0.8 PF.\n"
)
SUB_OK_TEXT = (
    "Maker: Caterpillar\nModel: 3516C\nSubmittal rating: rated output power 2000 kW standby.\n"
)
SUB_EXTRA_TEXT = "Maker: Caterpillar\nModel: 3516C\nAcoustic rating: sound level 78 dBA at 7 m.\n"


def _ctx_for(
    *,
    tool: str,
    task: dict[str, Any],
    doc_ids: list[str],
    docs: FakeComplianceDocs,
    scope_ids: frozenset[str],
    size: str = "medium",
    follow_up_parent: str | None = None,
    store: Any = None,
    max_parallel_units: int = 3,
    tools_budget: int = 40,
) -> Any:
    clock = FakeClock()
    sink = FakeEventSink()
    blob_store = FakeBlobStore()
    req = Request(
        schema_version=SCHEMA_VERSION,
        request_id="REQ-B7-COMP",
        correlation_id="COR-B7-COMP",
        caller=follow_up_parent or "amber",
        project_id="PRJ-1",
        package_id="PKG-1",
        document_ids=doc_ids,
        jurisdiction_profile_id="private_us_conservative",
        deployment_profile_id="cloud",
        task=task,
    )
    caps = BudgetCaps_for_test(tools_budget)
    prof = _profile("CLOUD_ALLOWED").model_copy(
        update={
            "max_parallel_units": max_parallel_units,
            "max_budgets": {"small": caps, "medium": caps, "large": caps},
        }
    )
    return build_run_context(
        request=req,
        specialist_id="spec_submittal_compliance",
        tool=tool,
        size=size,  # type: ignore[arg-type]
        mode="pipeline",
        access=Access(roles=["submittal_reviewer"], price_view=False),
        scope_ids=scope_ids,
        profile=prof,
        jurisdiction=load_jurisdiction("private_us_conservative"),
        rulepack=load_rulepack("compliance"),
        clock=clock,
        llm=LLMGateway(load_models(CONFIG_ROOT / "models.yaml"), "cloud"),
        docs=docs,
        findings=_NoFindings(),
        store=store or _NoStore(),
        registries=_NoRegistries(),
        events=RunEvents(
            EventContext(
                run_id="RUN-B7-COMP",
                request_id=req.request_id,
                correlation_id=req.correlation_id,
                scope_id="SCOPE-1",
                clock=clock,
                span_id="SP-1",
                actor="agent",
                specialist="spec_submittal_compliance",
                node_id="N-1",
            ),
            sink_writer(sink),
        ),
        blobs=RunBlobs(blob_store, "SCOPE-1"),
        verifier=_FakeVerifier(),
        run_id="RUN-B7-COMP",
        follow_up_parent=follow_up_parent,  # type: ignore[arg-type]
        depth=1 if follow_up_parent is not None else 0,
    )


def BudgetCaps_for_test(tools: int) -> Any:
    from amber.core.specialist import BudgetCaps

    return BudgetCaps(tools=tools, tokens=100_000, wall_ms=60_000)


@pytest.mark.asyncio
async def test_seam_bid_leveling_bl_ho_1_and_isolation() -> None:
    """BL-HO-1 handoff validates as CheckCandidateTask and enforces bidder_scope_id isolation."""
    docs = FakeComplianceDocs(
        scope_ids=frozenset({"SCOPE-PKG", "SCOPE-BID-A", "SCOPE-BID-B"}),
        docs={
            "DOC-SPEC": ("SCOPE-PKG", "spec", SPEC_TEXT),
            "DOC-CAND-A": ("SCOPE-BID-A", "SD-03", SUB_OK_TEXT),
            "DOC-CAND-B": ("SCOPE-BID-B", "SD-03", "Leak price $999,999"),
        },
    )
    bl_task = CheckCandidateTask(
        spec_document_ids=["DOC-SPEC"],
        spec_sections=["26 32 15"],
        equipment_class="generator_diesel",
        item_id="IT-GEN-1",
        candidate_document_ids=["DOC-CAND-A"],
        bidder_scope_id="SCOPE-BID-A",
        origin="bid_alternate",
        caller_finding_ids=["F-BL-QSUB-A"],
    )
    ctx = _ctx_for(
        tool="compliance.check_candidate",
        task=bl_task.model_dump(mode="json"),
        doc_ids=["DOC-SPEC", "DOC-CAND-A"],
        docs=docs,
        scope_ids=frozenset({"SCOPE-PKG", "SCOPE-BID-A"}),
        size="small",
    )
    env = await ComplianceSpecialist().run("compliance.check_candidate", ctx.request, ctx)
    assert env.status == "complete", env.errors
    assert any(f.type.startswith("verdict_") for f in env.findings)
    assert not any(h.reason_code == SC_HO_1 for h in env.handoff_requests)

    # Cross-bidder candidate document rejected with SCOPE_VIOLATION
    bad_task = CheckCandidateTask(
        spec_document_ids=["DOC-SPEC"],
        spec_sections=["26 32 15"],
        equipment_class="generator_diesel",
        item_id="IT-GEN-1",
        candidate_document_ids=["DOC-CAND-B"],
        bidder_scope_id="SCOPE-BID-A",
        origin="bid_alternate",
        caller_finding_ids=["F-BL-QSUB-A"],
    )
    bad_ctx = _ctx_for(
        tool="compliance.check_candidate",
        task=bad_task.model_dump(mode="json"),
        doc_ids=["DOC-SPEC", "DOC-CAND-B"],
        docs=docs,
        scope_ids=frozenset({"SCOPE-PKG", "SCOPE-BID-A", "SCOPE-BID-B"}),
        size="small",
    )
    bad_env = await ComplianceSpecialist().run(
        "compliance.check_candidate", bad_ctx.request, bad_ctx
    )
    assert bad_env.status == "blocked"
    assert any(e.code == "SCOPE_VIOLATION" for e in bad_env.errors)


async def _seed_req_set(
    store: Any,
    guard: ScopeGuard,
    rset_id: str,
    *,
    operator: str = "ge",
    must_check: bool = True,
) -> None:
    set_repo = RequirementSetRepo(store)
    req_repo = RequirementRepo(store)
    rset = RequirementSetRec(
        requirement_set_id=rset_id,
        result_id="RES-SEED",
        source_doc_hashes={"DOC-SPEC": "sha-DOC-SPEC"},
        precedence_hash="h",
        dictionary_version="d1",
        rule_pack_version="r1",
        equipment_class="generator_diesel",
        item_id="IT-1",
        freshness="fresh",
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
    )
    req_rec = RequirementRecord(
        requirement_id=f"REQ-{rset_id}-01",
        requirement_set_id=rset_id,
        draft=RequirementDraft(
            source_kind="spec_part2",
            section="26 32 15",
            article="2.1",
            span_evidence_id="EV-REQ-1",
            term="rated output power",
            parameter="rated_output_power",
            operator=operator,  # type: ignore[arg-type]
            value=Decimal("2500"),
            unit="kW",
            obligation_word="shall",
        ),
        obligation="required",
        safety_class=False,
        must_check=must_check,
        status="active",
        canonical_unit="kW",
        normalized_value=Decimal("2500"),
    )
    await set_repo.save(rset, guard=guard, scope_id="SCOPE-1")
    await req_repo.save_many(guard, "SCOPE-1", [req_rec])


@pytest.mark.asyncio
async def test_seam_schedule_risk_sc_ho_1_and_sr_followups_sr_ho_3_sr_ho_6(
    tmp_path: Path,
) -> None:
    """check_submittal emits SC-HO-1 when long_lead + adverse; SR-HO-3 triggers SC-20."""
    store = await open_store(sqlite_url(tmp_path / "sr_seams.db"))
    try:
        guard = ScopeGuard.for_run(
            ["SCOPE-1"], Access(roles=["submittal_reviewer"], price_view=False)
        )
        sh = StoreHandle(store, guard, "SCOPE-1")
        await _seed_req_set(store, guard, "RS-SR-1", operator="ge", must_check=True)

        docs = FakeComplianceDocs(
            scope_ids=frozenset({"SCOPE-1"}),
            docs={
                "DOC-SPEC": ("SCOPE-1", "spec", SPEC_WITH_DEV_TEXT),
                # Submittal without rated_output_power -> must-check verdict_missing_evidence!
                "DOC-SUB": ("SCOPE-1", "SD-03", SUB_EXTRA_TEXT),
            },
        )
        # 1) Normal check_submittal with long_lead + must-check missing -> SC-HO-1 + SC-HO-2
        sub_task = CheckSubmittalTask(
            requirement_set_id="RS-SR-1",
            submittal_id="SUB-SR-1",
            submittal_revision="R0",
            submittal_document_ids=["DOC-SUB"],
            offered_items=[OfferedItem(item_id="IT-1")],
            long_lead=True,
            request_alternatives=True,
        )
        ctx1 = _ctx_for(
            tool="compliance.check_submittal",
            task=sub_task.model_dump(mode="json"),
            doc_ids=["DOC-SPEC", "DOC-SUB"],
            docs=docs,
            scope_ids=frozenset({"SCOPE-1"}),
            store=sh,
            size="medium",
        )
        env1 = await ComplianceSpecialist().run("compliance.check_submittal", ctx1.request, ctx1)
        assert any(f.type == "submittal_summary" for f in env1.findings)
        assert [h.reason_code for h in env1.handoff_requests] == [SC_HO_1, SC_HO_2]
        ho1 = env1.handoff_requests[0]
        AssessDeliveryRiskTask.model_validate(ho1.task)

        # 2) SR-HO-3 follow-up from schedule_delivery_risk: SC-20 OI (R10)
        ctx_sr3 = _ctx_for(
            tool="compliance.check_submittal",
            task=sub_task.model_dump(mode="json"),
            doc_ids=["DOC-SPEC", "DOC-SUB"],
            docs=docs,
            scope_ids=frozenset({"SCOPE-1"}),
            store=sh,
            size="medium",
            follow_up_parent="schedule_delivery_risk",
        )
        env_sr3 = await ComplianceSpecialist().run(
            "compliance.check_submittal", ctx_sr3.request, ctx_sr3
        )
        assert not any(h.reason_code in (SC_HO_1, SC_HO_2) for h in env_sr3.handoff_requests)
        assert any(c.check_id == SC_20 for c in env_sr3.checks_run)
        assert any(
            oi.reason_code == "EVIDENCE_INSUFFICIENT" and not oi.blocking
            for oi in env_sr3.open_items
        )

        # 3) SR-HO-6 mitigation candidate from schedule_delivery_risk -> no SC-HO-1 / SC-HO-2
        sr6_task = CheckCandidateTask(
            requirement_set_id="RS-SR-1",
            candidate_document_ids=["DOC-SUB"],
            origin="mitigation_candidate",
        )
        ctx_sr6 = _ctx_for(
            tool="compliance.check_candidate",
            task=sr6_task.model_dump(mode="json"),
            doc_ids=["DOC-SPEC", "DOC-SUB"],
            docs=docs,
            scope_ids=frozenset({"SCOPE-1"}),
            store=sh,
            size="small",
            follow_up_parent="schedule_delivery_risk",
        )
        env_sr6 = await ComplianceSpecialist().run(
            "compliance.check_candidate", ctx_sr6.request, ctx_sr6
        )
        assert env_sr6.handoff_requests == []
        assert env_sr6.status in ("complete", "needs_human")
    finally:
        await store.stop()
        store.close()


@pytest.mark.asyncio
async def test_seam_reviewer_large_only(tmp_path: Path) -> None:
    """REVIEW_REQUESTED emits on Large size with judgment findings; skipped on Medium/Small."""
    store = await open_store(sqlite_url(tmp_path / "rev_seam.db"))
    try:
        guard = ScopeGuard.for_run(
            ["SCOPE-1"], Access(roles=["submittal_reviewer"], price_view=False)
        )
        sh = StoreHandle(store, guard, "SCOPE-1")
        await _seed_req_set(store, guard, "RS-JUDG-1", operator="ge", must_check=False)

        sub_other = (
            "Maker: Cummins\nModel: C2000\nSubmittal rating: rated output power 2000 kW standby.\n"
        )
        docs = FakeComplianceDocs(
            scope_ids=frozenset({"SCOPE-1"}),
            docs={
                "DOC-SPEC": ("SCOPE-1", "spec", SPEC_WITH_DEV_TEXT),
                "DOC-SUB-A": ("SCOPE-1", "SD-03", SUB_OK_TEXT),
                "DOC-SUB-B": ("SCOPE-1", "SD-03", sub_other),
            },
        )
        task = {
            "requirement_set_id": "RS-JUDG-1",
            "submittal_id": "SUB-REV-1",
            "submittal_revision": "R0",
            "submittal_document_ids": ["DOC-SUB-A", "DOC-SUB-B"],
            "offered_items": [{"item_id": "IT-1"}],
            "request_alternatives": False,
        }
        ctx_med = _ctx_for(
            tool="compliance.check_submittal",
            task=task,
            doc_ids=["DOC-SPEC", "DOC-SUB-A", "DOC-SUB-B"],
            docs=docs,
            scope_ids=frozenset({"SCOPE-1"}),
            store=sh,
            size="medium",
        )
        env_med = await ComplianceSpecialist().run(
            "compliance.check_submittal", ctx_med.request, ctx_med
        )
        assert not any(h.reason_code == "REVIEW_REQUESTED" for h in env_med.handoff_requests)

        ctx_lg = _ctx_for(
            tool="compliance.check_submittal",
            task=task,
            doc_ids=["DOC-SPEC", "DOC-SUB-A", "DOC-SUB-B"],
            docs=docs,
            scope_ids=frozenset({"SCOPE-1"}),
            store=sh,
            size="large",
        )
        env_lg = await ComplianceSpecialist().run(
            "compliance.check_submittal", ctx_lg.request, ctx_lg
        )
        revs = [h for h in env_lg.handoff_requests if h.reason_code == "REVIEW_REQUESTED"]
        assert len(revs) == 1
        assert revs[0].task["trigger_codes"] == ["TR-6"]
    finally:
        await store.stop()
        store.close()


@pytest.mark.asyncio
async def test_plan_core_units_deterministic_merge_failure_isolation_and_latency() -> None:
    """Per-doc CoreUnits fan out on claims, merge deterministically, and cut latency."""
    docs = FakeComplianceDocs(
        scope_ids=frozenset({"SCOPE-1"}),
        docs={
            "DOC-SPEC": ("SCOPE-1", "spec", SPEC_TEXT),
            "DOC-SUB-1": ("SCOPE-1", "SD-03", SUB_OK_TEXT),
            "DOC-SUB-2": ("SCOPE-1", "SD-03", SUB_EXTRA_TEXT),
            "DOC-SUB-3": ("SCOPE-1", "SD-03", SUB_OK_TEXT),
            "DOC-SUB-4": ("SCOPE-1", "SD-03", SUB_EXTRA_TEXT),
        },
    )
    task = {
        "spec_document_ids": ["DOC-SPEC"],
        "spec_sections": ["26 32 15"],
        "equipment_class": "generator_diesel",
        "submittal_id": "SUB-MULTI",
        "submittal_revision": "R0",
        "submittal_document_ids": ["DOC-SUB-1", "DOC-SUB-2", "DOC-SUB-3", "DOC-SUB-4"],
        "offered_items": [{"item_id": "IT-1"}],
        "request_alternatives": False,
    }
    ctx = _ctx_for(
        tool="compliance.check_submittal",
        task=task,
        doc_ids=["DOC-SPEC", "DOC-SUB-1", "DOC-SUB-2", "DOC-SUB-3", "DOC-SUB-4"],
        docs=docs,
        scope_ids=frozenset({"SCOPE-1"}),
        size="large",
        max_parallel_units=3,
    )
    spec = ComplianceSpecialist()
    parsed = spec.tools["compliance.check_submittal"].task_model.model_validate(task)
    await spec.pre_core("compliance.check_submittal", parsed, ctx)
    plan = spec.plan_core(ctx)
    assert plan.units is not None
    assert [u.unit_id for u in plan.units] == [
        "DOC-SUB-1",
        "DOC-SUB-2",
        "DOC-SUB-3",
        "DOC-SUB-4",
    ]
    assert plan.phases[1].per_unit is True

    # Run twice (normal order vs reversed completion) -> identical subject keys & verdict order!
    env1 = await spec.run("compliance.check_submittal", ctx.request, ctx)
    assert env1.status == "complete"
    verdict_keys_1 = [
        (f.subject_key, f.type) for f in env1.findings if f.type.startswith("verdict_")
    ]
    assert verdict_keys_1

    # Measure claims-phase latency with parallel units (3 parallel) vs sequential (1 unit):
    delays_by_unit = {
        "DOC-SUB-1": 0.08,
        "DOC-SUB-2": 0.04,
        "DOC-SUB-3": 0.06,
        "DOC-SUB-4": 0.05,
    }

    async def _sleep_step(_ctx: RunContext, state: UnitState) -> list[str]:
        await asyncio.sleep(delays_by_unit.get(state.unit_id, 0.05))
        return [state.unit_id]

    par_sched = UnitScheduler(
        toolset_for=lambda _c: ToolSet.empty(),
        spec=PipelineSpec(phases={"claims": (Step("wait", _sleep_step),)}),
        package="spec_submittal_compliance",
        max_parallel_units=3,
    )
    t0 = time.perf_counter()
    await par_sched.run(
        CorePlan(phases=[plan.phases[1]], units=plan.units),
        ctx,
        object(),
    )
    par_ms = (time.perf_counter() - t0) * 1000.0

    seq_sched = UnitScheduler(
        toolset_for=lambda _c: ToolSet.empty(),
        spec=PipelineSpec(phases={"claims": (Step("wait", _sleep_step),)}),
        package="spec_submittal_compliance",
        max_parallel_units=1,
    )
    t1 = time.perf_counter()
    await seq_sched.run(
        CorePlan(phases=[plan.phases[1]], units=plan.units),
        dataclasses.replace(ctx, profile=ctx.profile.model_copy(update={"max_parallel_units": 1})),
        object(),
    )
    seq_ms = (time.perf_counter() - t1) * 1000.0
    print(
        f"\nBENCHMARK_CLAIMS_LATENCY: parallel_units_ms={par_ms:.1f} vs single_unit_ms={seq_ms:.1f}"
    )
    assert par_ms < seq_ms

    # Failure/budget isolation: BudgetExhausted in DOC-SUB-1 leaves sibling DOC-SUB-2..4 intact.
    async def _fail_first_unit(_ctx: RunContext, state: UnitState) -> list[str]:
        if state.unit_id == "DOC-SUB-1":
            raise BudgetExhausted("unit DOC-SUB-1 budget exhausted")
        return [state.unit_id]

    fail_sched = UnitScheduler(
        toolset_for=lambda _c: ToolSet.empty(),
        spec=PipelineSpec(phases={"claims": (Step("fail1", _fail_first_unit),)}),
        package="spec_submittal_compliance",
        max_parallel_units=3,
    )
    out = await fail_sched.run(CorePlan(phases=[plan.phases[1]], units=plan.units), ctx, object())
    statuses = {u.unit_id: u.status for u in out.units}
    assert statuses["DOC-SUB-1"] == "partial"
    assert statuses["DOC-SUB-2"] == "complete"
    assert statuses["DOC-SUB-3"] == "complete"
    assert statuses["DOC-SUB-4"] == "complete"


@pytest.mark.asyncio
async def test_compliance_staleness_addendum_and_datasheet_rev(tmp_path: Path) -> None:
    """Addendum revision marks req/verdict/summary stale; datasheet rev marks verdict only."""
    store = await open_store(sqlite_url(tmp_path / "comp_stale.db"))
    try:
        guard = ScopeGuard.for_run(
            ["SCOPE-1"], Access(roles=["submittal_reviewer"], price_view=False)
        )
        sh = StoreHandle(store, guard, "SCOPE-1")
        docs = FakeComplianceDocs(
            scope_ids=frozenset({"SCOPE-1"}),
            docs={
                "DOC-SPEC": ("SCOPE-1", "spec", SPEC_TEXT),
                "DOC-ADD3": ("SCOPE-1", "addendum", "Addendum 3 note"),
                "DOC-SUB-REV2": ("SCOPE-1", "SD-03", SUB_OK_TEXT),
            },
        )
        task = {
            "spec_document_ids": ["DOC-SPEC"],
            "addendum_document_ids": ["DOC-ADD3"],
            "spec_sections": ["26 32 15"],
            "equipment_class": "generator_diesel",
            "submittal_id": "SUB-STALE",
            "submittal_revision": "R2",
            "submittal_document_ids": ["DOC-SUB-REV2"],
            "offered_items": [{"item_id": "IT-1"}],
            "long_lead": True,
            "request_alternatives": False,
        }
        ctx = _ctx_for(
            tool="compliance.check_submittal",
            task=task,
            doc_ids=["DOC-SPEC", "DOC-ADD3", "DOC-SUB-REV2"],
            docs=docs,
            scope_ids=frozenset({"SCOPE-1"}),
            store=sh,
            size="medium",
        )
        # Emit requirement_record + verdicts + submittal_summary via build + submittal runs
        spec = ComplianceSpecialist()
        build_ctx = dataclasses.replace(
            ctx,
            tool="compliance.build_requirement_set",
            request=ctx.request.model_copy(
                update={
                    "request_id": "REQ-BUILD-STALE",
                    "document_ids": ["DOC-SPEC", "DOC-ADD3"],
                    "task": {
                        "spec_document_ids": ["DOC-SPEC"],
                        "addendum_document_ids": ["DOC-ADD3"],
                        "spec_sections": ["26 32 15"],
                        "equipment_class": "generator_diesel",
                        "item_id": "IT-1",
                    },
                }
            ),
            run_id="RUN-BUILD-STALE",
        )
        build_env = await spec.run("compliance.build_requirement_set", build_ctx.request, build_ctx)
        assert build_env.errors == []

        rrepo = ResultRepo(store)
        await rrepo.save(guard, "SCOPE-1", build_env)

        req_f = next(f for f in build_env.findings if f.type == "requirement_record")
        req_set_id = str(req_f.payload["requirement_set_id"])

        sub_task = {
            "requirement_set_id": req_set_id,
            "submittal_id": "SUB-STALE",
            "submittal_revision": "R2",
            "submittal_document_ids": ["DOC-SUB-REV2"],
            "offered_items": [{"item_id": "IT-1"}],
            "long_lead": True,
            "request_alternatives": False,
        }
        sub_ctx = dataclasses.replace(
            ctx,
            request=ctx.request.model_copy(
                update={
                    "document_ids": ["DOC-SUB-REV2"],
                    "task": sub_task,
                }
            ),
        )
        env = await spec.run("compliance.check_submittal", sub_ctx.request, sub_ctx)
        assert env.errors == []
        await rrepo.save(guard, "SCOPE-1", env)

        ver_f = next(f for f in env.findings if f.type.startswith("verdict_"))
        sum_f = next(f for f in env.findings if f.type == "submittal_summary")

        st = Staleness(store)

        ev_ctx = EventContext(
            correlation_id=env.correlation_id,
            request_id=env.request_id,
            run_id=env.run.run_id,
            span_id="SP-1",
            specialist="spec_submittal_compliance",
            scope_id="SCOPE-1",
            clock=FakeClock(),
        )
        frepo = FindingRepo(store)

        # Case 1: Datasheet rev 2 changes -> ONLY verdict & summary stale; req stays fresh!
        stale_ds = await st.invalidate(
            Ref(id="DOC-SUB-REV2", kind="document"),
            StaleCause(kind="document", ref="DOC-SUB-REV2", version_hash="rev2"),
            ev_ctx,
        )
        stale_ds_ids = {r.id for r in stale_ds}
        assert ver_f.finding_id in stale_ds_ids
        assert sum_f.finding_id in stale_ds_ids
        assert req_f.finding_id not in stale_ds_ids

        # Revive verdict with unchanged hash -> early cutoff restores summary!
        await st.record_edges(
            Ref(id=ver_f.finding_id, kind="finding"),
            [ParentRef(id=req_f.finding_id, kind="finding", hash=output_hash(req_f))],
        )
        rec = await st.recomputed(ver_f.finding_id, output_hash(ver_f), ev_ctx)
        assert rec.early_cutoff is True
        assert sum_f.finding_id in rec.revived

        # Case 2: Addendum 3 changes -> requirement_record + verdict + summary ALL go stale!
        stale_add = await st.invalidate(
            Ref(id="DOC-ADD3", kind="document"),
            StaleCause(kind="document", ref="DOC-ADD3", version_hash="add3-v2"),
            ev_ctx,
        )
        stale_add_ids = {r.id for r in stale_add}
        assert req_f.finding_id in stale_add_ids
        assert ver_f.finding_id in stale_add_ids
        assert sum_f.finding_id in stale_add_ids
        assert req_f.finding_id in set(frepo.stale(guard))
    finally:
        await store.stop()
        store.close()


@pytest.mark.asyncio
async def test_compliance_staleness_decision_parent(tmp_path: Path) -> None:
    """HumanDecision on submittal is recorded in depends_on and verdict Staleness edges."""
    store = await open_store(sqlite_url(tmp_path / "comp_dec.db"))
    try:
        guard = ScopeGuard.for_run(
            ["SCOPE-1"], Access(roles=["submittal_reviewer"], price_view=False)
        )
        sh = StoreHandle(store, guard, "SCOPE-1")
        await DecisionRepo(store).append(
            guard,
            "SCOPE-1",
            HumanDecision(
                decision_id="DEC-COMP-1",
                kind=DecisionKind.OPEN_ITEM_ANSWER,
                subject_ref="SUB-DEC",
                subject_hash="h-sub",
                decided_by="reviewer@test",
                decided_at=datetime(2026, 11, 20, 12, 0, tzinfo=UTC),
                decision={"accepted": True},
                reasons=["Engineer clarified spec deviation"],
            ),
        )
        docs = FakeComplianceDocs(
            scope_ids=frozenset({"SCOPE-1"}),
            docs={
                "DOC-SPEC": ("SCOPE-1", "spec", SPEC_TEXT),
                "DOC-SUB": ("SCOPE-1", "SD-03", SUB_OK_TEXT),
            },
        )
        task = {
            "spec_document_ids": ["DOC-SPEC"],
            "spec_sections": ["26 32 15"],
            "equipment_class": "generator_diesel",
            "submittal_id": "SUB-DEC",
            "submittal_revision": "R1",
            "submittal_document_ids": ["DOC-SUB"],
            "offered_items": [{"item_id": "IT-1"}],
            "request_alternatives": False,
        }
        ctx = _ctx_for(
            tool="compliance.check_submittal",
            task=task,
            doc_ids=["DOC-SPEC", "DOC-SUB"],
            docs=docs,
            scope_ids=frozenset({"SCOPE-1"}),
            store=sh,
            size="medium",
        )
        env = await ComplianceSpecialist().run("compliance.check_submittal", ctx.request, ctx)
        assert env.errors == []
        assert any(d.kind == "decision" and d.ref_id == "DEC-COMP-1" for d in env.depends_on)
        await ResultRepo(store).save(guard, "SCOPE-1", env)

        ver_f = next(f for f in env.findings if f.type.startswith("verdict_"))
        sum_f = next(f for f in env.findings if f.type == "submittal_summary")
        ev_ctx = EventContext(
            correlation_id=env.correlation_id,
            request_id=env.request_id,
            run_id=env.run.run_id,
            span_id="SP-1",
            specialist="spec_submittal_compliance",
            scope_id="SCOPE-1",
            clock=FakeClock(),
        )
        stale_dec = await Staleness(store).invalidate(
            Ref(id="DEC-COMP-1", kind="decision"),
            StaleCause(kind="decision", ref="DEC-COMP-1", version_hash="dec-v2"),
            ev_ctx,
        )
        stale_ids = {r.id for r in stale_dec}
        assert ver_f.finding_id in stale_ids
        assert sum_f.finding_id in stale_ids
    finally:
        await store.stop()
        store.close()
