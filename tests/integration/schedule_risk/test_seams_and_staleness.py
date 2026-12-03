"""Schedule risk B7 integration tests: inbound/outbound seams & item-level staleness."""

from __future__ import annotations

import asyncio
import dataclasses
from datetime import date
from decimal import Decimal
from pathlib import Path

from amber.core.contract import Access, Region
from amber.core.contract.decisions import HumanDecision
from amber.core.contract.envelope import HandoffRequest
from amber.core.contract.events import StaleCause
from amber.core.contract.registries import DecisionKind
from amber.core.contract.tasks.compliance import CheckCandidateTask, CheckSubmittalTask
from amber.core.contract.tasks.lead_time import CheckQuoteTask, EstimateLeadTimeTask
from amber.core.contract.tasks.product_discovery import FindAlternativesTask
from amber.core.contract.tasks.schedule_risk import (
    DeliveryItem,
    ItemRating,
    ScenarioInput,
)
from amber.core.contract.tasks.vendor_discovery import FindVendorsTask
from amber.core.store import (
    DecisionRepo,
    EventContext,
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
from amber.core.wiring import StoreHandle
from amber.specialists.bid_leveling import handoffs as bl_handoffs
from amber.specialists.compliance.rules import handoffs as sc_handoffs
from amber.specialists.schedule_risk import ScheduleRiskSpecialist
from amber.specialists.schedule_risk import handoffs as sr_handoffs
from amber.specialists.schedule_risk.models import RegisterRow
from tests.integration.schedule_risk.replays import (
    BASE_XER,
    DOC_LOG,
    DOC_SCHED,
    SR_SCENARIOS,
    _FixedClock,  # pyright: ignore[reportPrivateUsage]
    _lt_finding,  # pyright: ignore[reportPrivateUsage]
    _MemoryDocs,  # pyright: ignore[reportPrivateUsage]
    _MemoryFindings,  # pyright: ignore[reportPrivateUsage]
    build_context,
)


def _dual_item_xer() -> str:
    # Add second procurement delivery line A-5110 for ITM-UPS-2 while sharing A-FIN
    return BASE_XER.replace(
        "%R\t104\t1\t10\tA-FIN\tProject Finish\tTT_FinMile\t10\t0\t0\t\t\n",
        (
            "%R\t104\t1\t10\tA-FIN\tProject Finish\tTT_FinMile\t10\t0\t0\t\t\n"
            "%R\t201\t1\t10\tA-5110\tDeliver UPS 263353\tTT_Task\t10\t80\t80\t\t\n"
        ),
    ).replace(
        "%R\t4\t104\t103\t1\t1\tPR_FS\t0\n",
        "%R\t4\t104\t103\t1\t1\tPR_FS\t0\n%R\t5\t104\t201\t1\t1\tPR_FS\t0\n",
    )


def test_outbound_sr_ho_1_through_6_validate_against_real_receivers() -> None:
    item = DeliveryItem(
        item_id="ITM-GEN-1",
        description="2 MW Generator",
        spec_section="26 32 13",
        equipment_class="generator_diesel",
        product_id="PRD-1",
        quantity=1,
        rating=ItemRating(value=Decimal("2000"), unit="kW"),
        ship_to_region=Region(country="US", iso_3166_2="US-VA", postal_code="20147"),
        trade_code="ELECTRICAL",
        long_lead=True,
        submittal_id="SUB-263213-01",
        requirement_set_id="RS-GEN-1",
        procurement_log_document_ids=["DOC-LOG-1"],
        candidate_document_ids=["DOC-CAND-1"],
        candidate_product_id="PRD-ALT-1",
    )
    reg = RegisterRow(
        document_id="DOC-LOG-1",
        submittal_id="SUB-263213-01",
        revision="R1",
        status="under_review",
        submitted_on=date(2026, 11, 10),
        approved_on=None,
        po_date=None,
        evidence_ids=(),
    )
    ho1, oi1 = sr_handoffs.build_sr_ho_1(item, needed_by_date=date(2027, 3, 1), finding_ids=["F-1"])
    assert ho1 is not None
    assert oi1 is None
    EstimateLeadTimeTask.model_validate(ho1.task)

    sc = ScenarioInput(
        scenario_label="BIDDER_A",
        item_id="ITM-GEN-1",
        delivery_weeks_low=Decimal("20"),
        delivery_weeks_high=Decimal("24"),
        delivery_clock_start="PO_PLACED",
        delivery_evidence_id="EV-DEL-A",
        delivery_finding_id="F-DC-A",
    )
    ho2, oi2 = sr_handoffs.build_sr_ho_2(item, sc, quote_document_id="DOC-Q-A", finding_ids=["F-1"])
    assert ho2 is not None
    assert oi2 is None
    CheckQuoteTask.model_validate(ho2.task)

    ho3, oi3 = sr_handoffs.build_sr_ho_3(
        item, register_row=reg, submittal_document_ids=["DOC-SUB-1"], finding_ids=["F-1"]
    )
    assert ho3 is not None
    assert oi3 is None
    CheckSubmittalTask.model_validate(ho3.task)

    ho4, oi4 = sr_handoffs.build_sr_ho_4(item, needed_by_date=date(2027, 3, 1), finding_ids=["F-1"])
    assert ho4 is not None
    assert oi4 is None
    FindAlternativesTask.model_validate(ho4.task)

    ho5, oi5 = sr_handoffs.build_sr_ho_5(item, finding_ids=["F-1"])
    assert ho5 is not None
    assert oi5 is None
    FindVendorsTask.model_validate(ho5.task)

    ho6, oi6 = sr_handoffs.build_sr_ho_6(item, finding_ids=["F-1"])
    assert ho6 is not None
    assert oi6 is None
    CheckCandidateTask.model_validate(ho6.task)


def test_inbound_bl_ho_3_and_sc_ho_1_and_lt_ho_1(tmp_path: Path) -> None:
    spec = ScheduleRiskSpecialist()

    # 1) BL-HO-3 -> RunDeliveryScenariosTask
    bl_ho3: HandoffRequest = bl_handoffs.build_bl_ho_3(
        need_by_date=date(2027, 6, 1),
        schedule_document_id=DOC_SCHED,
        scenarios=[
            {
                "scenario_label": "SCEN_ALPHA",
                "item_id": "ITM-GEN",
                "company_id": "CMP-A",
                "delivery_weeks_low": Decimal("18"),
                "delivery_weeks_high": Decimal("22"),
                "delivery_clock_start": "PO_PLACED",
                "delivery_clock_phrase": "ARO",
                "delivery_evidence_id": "EV-BL-A",
                "delivery_finding_id": "F-BL-A",
            }
        ],
        caller_finding_ids=["F-BL-A"],
    )
    scen_task = {
        **bl_ho3.task,
        "items": [
            {
                "item_id": "ITM-GEN",
                "description": "Deliver Generator",
                "spec_section": "26 32 13",
                "equipment_class": "generator_diesel",
                "quantity": 1,
                "activity_refs": ["A-4110", "A-4120"],
                "lead_time_result_id": "R-LT-FAST",
            }
        ],
    }
    base_ctx, _ = build_context(
        SR_SCENARIOS["assess_no_impact"], mode="pipeline", llm=None, work_dir=tmp_path
    )
    ctx_bl = dataclasses.replace(
        base_ctx,
        tool="schedule_risk.run_delivery_scenarios",
        request=base_ctx.request.model_copy(update={"task": scen_task}),
    )
    env_bl = asyncio.run(spec.run("schedule_risk.run_delivery_scenarios", ctx_bl.request, ctx_bl))
    assert env_bl.errors == []
    assert any(f.type == "scenario_result" for f in env_bl.findings)

    # 2) SC-HO-1 -> AssessDeliveryRiskTask + LT-HO-1 finding consumed
    sc_ho1 = sc_handoffs.build_sc_ho1(
        [{"item_id": "ITM-GEN", "compliance_result_id": "RES-COMP-1", "submittal_id": "SUB-1"}],
        ["F-SC-1"],
    )
    sc_task = {
        **sc_ho1.task,
        "schedule_document_id": DOC_SCHED,
        "items": [
            {
                **sc_ho1.task["items"][0],
                "spec_section": "26 32 13",
                "equipment_class": "generator_diesel",
                "quantity": 1,
                "activity_refs": ["A-4110", "A-4120"],
                "lead_time_result_id": "R-LT-FAST",
            }
        ],
    }
    ctx_sc = dataclasses.replace(
        base_ctx,
        tool="schedule_risk.assess_delivery_risk",
        request=base_ctx.request.model_copy(update={"task": sc_task}),
    )
    env_sc = asyncio.run(spec.run("schedule_risk.assess_delivery_risk", ctx_sc.request, ctx_sc))
    assert env_sc.errors == []
    assert any(f.type == "delivery_risk_class" for f in env_sc.findings)


def test_item_staleness_invalidates_one_item_and_scenarios_only(tmp_path: Path) -> None:
    async def _run() -> None:
        store = await open_store(sqlite_url(tmp_path / "sr_stale.db"))
        try:
            guard = ScopeGuard.for_run(["SCOPE-1"], Access(roles=["scheduler"], price_view=False))
            sh = StoreHandle(store, guard, "SCOPE-1")
            docs = _MemoryDocs(tmp_path / "xer", _dual_item_xer())
            findings_reader = _MemoryFindings(
                {
                    "RES-LT-1": [_lt_finding(14, 21)],
                    "RES-LT-2": [_lt_finding(14, 21)],
                }
            )
            task = {
                "schedule_document_id": DOC_SCHED,
                "items": [
                    {
                        "item_id": "ITM-GEN-1",
                        "description": "Deliver Generator",
                        "spec_section": "26 32 13",
                        "equipment_class": "generator_diesel",
                        "quantity": 1,
                        "activity_refs": ["A-4110"],
                        "lead_time_result_id": "RES-LT-1",
                    },
                    {
                        "item_id": "ITM-UPS-2",
                        "description": "Deliver UPS",
                        "spec_section": "26 33 53",
                        "equipment_class": "ups_static",
                        "quantity": 1,
                        "activity_refs": ["A-5110"],
                        "lead_time_result_id": "RES-LT-2",
                    },
                ],
                "scenarios": [
                    {
                        "scenario_label": "SCEN_GEN",
                        "item_id": "ITM-GEN-1",
                        "delivery_weeks_low": "2",
                        "delivery_weeks_high": "3",
                        "delivery_clock_start": "PO_PLACED",
                        "delivery_evidence_id": "EV-S1",
                    },
                    {
                        "scenario_label": "SCEN_UPS",
                        "item_id": "ITM-UPS-2",
                        "delivery_weeks_low": "2",
                        "delivery_weeks_high": "3",
                        "delivery_clock_start": "PO_PLACED",
                        "delivery_evidence_id": "EV-S2",
                    },
                ],
            }
            base_ctx, _ = build_context(
                SR_SCENARIOS["assess_no_impact"], mode="pipeline", llm=None, work_dir=tmp_path
            )
            ctx = dataclasses.replace(
                base_ctx,
                tool="schedule_risk.run_delivery_scenarios",
                request=base_ctx.request.model_copy(
                    update={
                        "request_id": "REQ-SR-STALE",
                        "document_ids": [DOC_SCHED, DOC_LOG],
                        "task": task,
                    }
                ),
                docs=docs,
                findings=findings_reader,
                store=sh,
                run_id="RUN-SR-STALE",
            )
            spec = ScheduleRiskSpecialist()
            env = await spec.run("schedule_risk.run_delivery_scenarios", ctx.request, ctx)
            assert env.errors == []

            rrepo = ResultRepo(store)
            await rrepo.save(guard, "SCOPE-1", env)

            gen_cls = next(
                f
                for f in env.findings
                if f.type == "delivery_risk_class" and f.payload.get("item_id") == "ITM-GEN-1"
            )
            ups_cls = next(
                f
                for f in env.findings
                if f.type == "delivery_risk_class" and f.payload.get("item_id") == "ITM-UPS-2"
            )
            gen_scen = next(
                f
                for f in env.findings
                if f.type == "scenario_result" and f.payload.get("item_id") == "ITM-GEN-1"
            )
            ups_scen = next(
                f
                for f in env.findings
                if f.type == "scenario_result" and f.payload.get("item_id") == "ITM-UPS-2"
            )

            st = Staleness(store)
            ev_ctx = EventContext(
                correlation_id=env.correlation_id,
                request_id=env.request_id,
                run_id=env.run.run_id,
                span_id="SP-SR",
                specialist="schedule_delivery_risk",
                scope_id="SCOPE-1",
                clock=_FixedClock(),
            )
            # New lead_time result for ITM-GEN-1 ONLY invalidates ITM-GEN-1 + SCEN_GEN!
            stale = await st.invalidate(
                Ref(id="RES-LT-1", kind="result"),
                StaleCause(kind="result", ref="RES-LT-1", version_hash="v2"),
                ev_ctx,
            )
            stale_ids = {r.id for r in stale}
            assert gen_cls.finding_id in stale_ids
            assert gen_scen.finding_id in stale_ids
            assert ups_cls.finding_id not in stale_ids
            assert ups_scen.finding_id not in stale_ids

            frepo = FindingRepo(store)
            stale_set = set(frepo.stale(guard))
            assert gen_cls.finding_id in stale_set
            assert gen_scen.finding_id in stale_set
            assert ups_cls.finding_id not in stale_set
            assert ups_scen.finding_id not in stale_set

            # Unchanged recompute of gen_cls stops propagation and revives gen_scen!
            await st.record_edges(Ref(id=gen_cls.finding_id, kind="finding"), [])
            await st.record_edges(
                Ref(id=gen_scen.finding_id, kind="finding"),
                [ParentRef(id=gen_cls.finding_id, kind="finding", hash=output_hash(gen_cls))],
            )
            rec = await st.recomputed(gen_cls.finding_id, output_hash(gen_cls), ev_ctx)
            assert rec.early_cutoff is True
            assert gen_scen.finding_id in rec.revived
        finally:
            await store.stop()
            store.close()

    asyncio.run(_run())


def test_sr_staleness_distinct_config_hashes_decisions_and_po_logs(tmp_path: Path) -> None:
    from datetime import UTC, datetime

    from sqlalchemy import select

    from amber.core.store import schema as core_schema

    async def _run() -> None:
        store = await open_store(sqlite_url(tmp_path / "sr_dec_stale.db"))
        try:
            guard = ScopeGuard.for_run(["SCOPE-1"], Access(roles=["scheduler"], price_view=False))
            sh = StoreHandle(store, guard, "SCOPE-1")
            drepo = DecisionRepo(store)
            await drepo.append(
                guard,
                "SCOPE-1",
                HumanDecision(
                    decision_id="DEC-LINK-1",
                    kind=DecisionKind.LINK_CONFIRMATION,
                    subject_ref="ITM-GEN-1",
                    subject_hash="h-gen",
                    decided_by="user@test",
                    decided_at=datetime(2026, 11, 20, 12, 0, tzinfo=UTC),
                    decision={
                        "item_id": "ITM-GEN-1",
                        "chain_stage": "DELIVER",
                        "activity_ref": "A-4110",
                        "schedule_version_id": "SCH-V1",
                    },
                    reasons=["Confirmed delivery milestone"],
                ),
            )
            docs = _MemoryDocs(tmp_path / "xer", _dual_item_xer())
            findings_reader = _MemoryFindings({"RES-LT-1": [_lt_finding(14, 21)]})
            task = {
                "schedule_document_id": DOC_SCHED,
                "items": [
                    {
                        "item_id": "ITM-GEN-1",
                        "description": "Deliver Generator",
                        "spec_section": "26 32 13",
                        "equipment_class": "generator_diesel",
                        "quantity": 1,
                        "activity_refs": ["A-4110"],
                        "lead_time_result_id": "RES-LT-1",
                        "procurement_log_document_ids": [DOC_LOG],
                    }
                ],
            }
            base_ctx, _ = build_context(
                SR_SCENARIOS["assess_no_impact"], mode="pipeline", llm=None, work_dir=tmp_path
            )
            ctx = dataclasses.replace(
                base_ctx,
                tool="schedule_risk.assess_delivery_risk",
                request=base_ctx.request.model_copy(
                    update={
                        "request_id": "REQ-SR-DEC",
                        "document_ids": [DOC_SCHED, DOC_LOG],
                        "task": task,
                    }
                ),
                docs=docs,
                findings=findings_reader,
                store=sh,
                run_id="RUN-SR-DEC",
            )
            spec = ScheduleRiskSpecialist()
            env = await spec.run("schedule_risk.assess_delivery_risk", ctx.request, ctx)
            assert env.errors == []
            assert any(d.kind == "decision" and d.ref_id == "DEC-LINK-1" for d in env.depends_on)

            await ResultRepo(store).save(guard, "SCOPE-1", env)

            # Distinct config hashes for schedule_risk.yaml vs dcma_pam_200_1.yaml
            edge_tbl = core_schema.edge
            with store.read() as conn:
                cfg_rows = conn.execute(
                    select(edge_tbl.c.parent_id, edge_tbl.c.parent_hash).where(
                        edge_tbl.c.parent_kind == "config"
                    )
                ).all()
            cfg_hashes = {str(pid): str(ph) for pid, ph in cfg_rows}
            assert "config/rulepacks/schedule_risk.yaml" in cfg_hashes
            assert "config/schedule_risk/dcma_pam_200_1.yaml" in cfg_hashes
            assert (
                cfg_hashes["config/rulepacks/schedule_risk.yaml"]
                != cfg_hashes["config/schedule_risk/dcma_pam_200_1.yaml"]
            )

            gen_cls = next(
                f
                for f in env.findings
                if f.type == "delivery_risk_class" and f.payload.get("item_id") == "ITM-GEN-1"
            )
            st = Staleness(store)
            ev_ctx = EventContext(
                correlation_id=env.correlation_id,
                request_id=env.request_id,
                run_id=env.run.run_id,
                span_id="SP-SR",
                specialist="schedule_delivery_risk",
                scope_id="SCOPE-1",
                clock=_FixedClock(),
            )
            stale_po = await st.invalidate(
                Ref(id=DOC_LOG, kind="document"),
                StaleCause(kind="document", ref=DOC_LOG, version_hash="po-v2"),
                ev_ctx,
            )
            assert gen_cls.finding_id in {r.id for r in stale_po}
        finally:
            await store.stop()
            store.close()

    asyncio.run(_run())
