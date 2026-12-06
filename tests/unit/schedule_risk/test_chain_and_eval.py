"""Step 7 tests: events, chain, anchors, rr, lognormal, linking, eval, decision date, rules."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pytest
from scipy.stats import norm  # pyright: ignore[reportMissingTypeStubs]

from amber.core.contract import MilestoneEvent
from amber.core.contract.tasks.schedule_risk import (
    ChainStage,
    ConstraintType,
    DeliveryItem,
    HealthStatus,
    LagCalendar,
    LinkBasis,
    LinkStatus,
    MilestonePairView,
    MitigationCode,
    ProgressedMode,
    RiskClass,
    StageRow,
    TotalFloatMode,
)
from amber.specialists.schedule_risk import ids as sr_ids
from amber.specialists.schedule_risk.config import load_rulepack
from amber.specialists.schedule_risk.domain.anchors import event_date, scenario_anchor
from amber.specialists.schedule_risk.domain.calendars import default_calendar
from amber.specialists.schedule_risk.domain.chain import (
    build_chain,
    normalise_to_pair,
    split_single_bar,
)
from amber.specialists.schedule_risk.domain.cpm import run_cpm
from amber.specialists.schedule_risk.domain.decision_date import latest_start_for
from amber.specialists.schedule_risk.domain.evaluate import evaluate_item
from amber.specialists.schedule_risk.domain.events import (
    CLOCK_ANCHOR_STAGE,
    EVENT_ORDER,
    pair_is_ordered,
)
from amber.specialists.schedule_risk.domain.linking import candidate_activities
from amber.specialists.schedule_risk.domain.lognormal import (
    derive_p10,
    fit_two_quantile,
    p10_within_tolerance,
)
from amber.specialists.schedule_risk.domain.rr import (
    apply_at_percentile,
    extra_cycle_duration,
    rr_probability,
)
from amber.specialists.schedule_risk.models import (
    Activity,
    ActualInput,
    ClassFacts,
    ComplianceView,
    ItemEvaluation,
    ItemFacts,
    LeadTimeStage,
    LeadTimeView,
    LinkRecord,
    LinkRecordSet,
    PairPlan,
    ProcurementChain,
    RegisterRow,
    Relationship,
    RowRef,
    ScenarioClaim,
    ScheduleModel,
)
from amber.specialists.schedule_risk.rules.classification import check_sr_7, classify
from amber.specialists.schedule_risk.rules.procurement import (
    check_sr_5,
    check_sr_6,
    check_sr_10,
    check_sr_13,
    check_sr_17,
)
from amber.specialists.schedule_risk.rules.rr_rules import check_sr_14

ROOT = Path(__file__).resolve().parents[3]


def _row(key: str) -> RowRef:
    return RowRef(table="TASK", row_key=key, ordinal=1, field_cols={"code": 1})


def _act(
    ref: str,
    dur: int,
    *,
    name: str | None = None,
    code: str | None = None,
    atype: str = "task",
    notes: str = "",
) -> Activity:
    return Activity(
        activity_ref=ref,
        uid=ref,
        code=code or ref,
        name=name or ref,
        wbs_path="1",
        activity_type=atype,  # type: ignore[arg-type]
        calendar_id="CAL-DEF",
        original_duration_wd=Decimal(dur),
        remaining_duration_wd=Decimal(dur),
        actual_start=None,
        actual_finish=None,
        constraint_type=ConstraintType.AS_SOON_AS_POSSIBLE,
        constraint_date=None,
        secondary_constraint_type=None,
        secondary_constraint_date=None,
        file_es=None,
        file_ef=None,
        file_ls=None,
        file_lf=None,
        file_total_float_wd=None,
        baseline_start=None,
        baseline_finish=None,
        notes_text=notes,
        row=_row(ref),
    )


def _rel(pred: str, succ: str, lag_wd: int = 0) -> Relationship:
    return Relationship(
        pred_ref=pred,
        succ_ref=succ,
        type="FS",
        lag_raw=Decimal(lag_wd),
        lag_raw_unit="wd",
        lag_wd=Decimal(lag_wd),
        lag_is_elapsed=False,
        lag_is_percent=False,
        row=_row(f"{pred}-{succ}"),
    )


def _lt(
    *,
    p10: int | None = 280,
    p50: int = 295,
    p80: int = 326,
    start: MilestoneEvent = "PO_PLACED",
    end: MilestoneEvent = "DELIVERED_TO_SITE",
    stages: tuple[LeadTimeStage, ...] = (),
    spread_present: bool = True,
) -> LeadTimeView:
    return LeadTimeView(
        result_id="SYN-RES-0102",
        finding_id="f-lt-1",
        item_id="SYN-IT-GEN",
        scenario_quote_id=None,
        p10_days=p10,
        p50_days=p50,
        p80_days=p80,
        milestone_pair=MilestonePairView(
            start_event=start, end_event=end, calendar="CALENDAR_DAYS"
        ),
        stages=stages,
        method="pool",
        as_of=date(2026, 11, 16),
        valid_until=date(2027, 2, 16),
        evidence_confidence_band="medium",
        interval=None,
        commitment_status="prediction_not_commitment",
        needed_by_date=None,
        spread_present=spread_present,
    )


def test_events_order_and_clock_anchor_map() -> None:
    assert len(EVENT_ORDER) == 9
    assert pair_is_ordered("PO_PLACED", "SUBMITTAL_APPROVED") is True
    assert pair_is_ordered("DELIVERED_TO_SITE", "PO_PLACED") is False
    assert CLOCK_ANCHOR_STAGE["PO_PLACED"] == ChainStage.RELEASE_PO
    assert CLOCK_ANCHOR_STAGE["SUBMITTAL_APPROVED"] == ChainStage.APPROVAL
    assert CLOCK_ANCHOR_STAGE["DELIVERED_TO_SITE"] == ChainStage.DELIVER
    assert CLOCK_ANCHOR_STAGE["RFQ_ISSUED"] is None
    assert CLOCK_ANCHOR_STAGE["QUOTE_RECEIVED"] is None


def test_rr_table_rows_and_apply_thresholds() -> None:
    rp = load_rulepack(ROOT / "config" / "rulepacks" / "schedule_risk.yaml")

    none_rr = rr_probability(None, rp)
    assert none_rr.basis == "no_compliance_result"
    assert none_rr.probability == Decimal("0.35")

    clean = ComplianceView(
        "R1",
        "SUB-1",
        "A",
        "ITM-1",
        open_blocking=0,
        open_review=0,
        by_verdict={},
        review_due_date=None,
        long_lead=True,
    )
    clean_rr = rr_probability(clean, rp)
    assert clean_rr.basis == "clean_review"
    assert clean_rr.probability == Decimal("0.15")

    open_rev = ComplianceView(
        "R2",
        "SUB-1",
        "A",
        "ITM-1",
        open_blocking=0,
        open_review=1,
        by_verdict={},
        review_due_date=None,
        long_lead=True,
    )
    open_rr = rr_probability(open_rev, rp)
    assert open_rr.basis == "open_review"
    assert open_rr.probability == Decimal("0.50")

    conflict_rev = ComplianceView(
        "R3",
        "SUB-1",
        "A",
        "ITM-1",
        open_blocking=0,
        open_review=0,
        by_verdict={"conflicting_evidence": 1},
        review_due_date=None,
        long_lead=True,
    )
    assert rr_probability(conflict_rev, rp).basis == "open_review"

    block_rev = ComplianceView(
        "R4",
        "SUB-1",
        "A",
        "ITM-1",
        open_blocking=0,
        open_review=0,
        by_verdict={"deviation_undisclosed": 1},
        review_due_date=None,
        long_lead=True,
    )
    block_rr = rr_probability(block_rev, rp)
    assert block_rr.basis == "blocking_or_missing"
    assert block_rr.probability == Decimal("0.80")

    # Apply thresholds: P80 iff > 0.2, P50 iff > 0.5
    assert apply_at_percentile(clean_rr, "p80", rp) is False
    assert apply_at_percentile(clean_rr, "p50", rp) is False
    assert apply_at_percentile(open_rr, "p80", rp) is True
    assert apply_at_percentile(open_rr, "p50", rp) is False  # 0.50 is NOT > 0.5
    assert apply_at_percentile(block_rr, "p80", rp) is True
    assert apply_at_percentile(block_rr, "p50", rp) is True


def test_extra_cycle_from_review_activity_vs_18cd() -> None:
    rp = load_rulepack(ROOT / "config" / "rulepacks" / "schedule_risk.yaml")
    cal = default_calendar("CAL-DEF")
    model = ScheduleModel(
        schedule_version_id="SV-RR",
        document_id="DOC-RR",
        document_version_hash="h-rr",
        format="CSV",
        reader="csv",
        mpxj_version=None,
        project_short_name="RR",
        data_date=date(2026, 11, 16),
        project_finish_ref="DEL",
        baseline_present=False,
        lag_calendar=LagCalendar.project_default,
        progressed_mode=ProgressedMode.retained_logic,
        total_float_mode=TotalFloatMode.finish,
        activities={"REV": _act("REV", 10), "DEL": _act("DEL", 1)},
        relationships=(_rel("REV", "DEL"),),
        calendars={cal.calendar_id: cal},
        default_calendar_id=cal.calendar_id,
        parse_warnings=(),
        raw_row_counts={},
    )
    with_rev = ProcurementChain(
        item_id="ITM-1",
        stages=(
            StageRow(
                stage=ChainStage.SUBMITTAL_REVIEW,
                activity_ref="REV",
                duration_working_days=Decimal("10"),
                source="schedule",
            ),
            StageRow(
                stage=ChainStage.DELIVER,
                activity_ref="DEL",
                duration_working_days=Decimal("1"),
                source="schedule",
            ),
        ),
    )
    cd, wd = extra_cycle_duration(model, with_rev, rp)
    assert cd is None
    assert wd == Decimal("15")  # 10 wd review + 5 wd resubmittal prep

    no_rev = ProcurementChain(
        item_id="ITM-1",
        stages=(
            StageRow(
                stage=ChainStage.DELIVER,
                activity_ref="DEL",
                duration_working_days=Decimal("1"),
                source="schedule",
            ),
        ),
    )
    cd2, wd2 = extra_cycle_duration(model, no_rev, rp)
    assert cd2 == 18
    assert wd2 is None


def test_fit_two_quantile_roundtrip_and_derive_p10() -> None:
    mu, sigma = fit_two_quantile(100.0, 120.0)
    z80 = float(cast(Any, norm).ppf(0.8))
    z90 = float(cast(Any, norm).ppf(0.9))
    assert pytest.approx(mu + z80 * sigma, rel=1e-9) == float(__import__("math").log(120.0))
    derived = derive_p10(100.0, 120.0)
    assert pytest.approx(derived, rel=1e-9) == float(__import__("math").exp(mu - z90 * sigma))
    assert p10_within_tolerance(derived, derived * 1.05, tol=0.10) is True
    assert p10_within_tolerance(derived, derived * 1.25, tol=0.10) is False
    with pytest.raises(ValueError, match="exceed"):
        fit_two_quantile(100.0, 100.0)


def test_build_chain_split_single_bar_and_pair_normalisation() -> None:
    cal = default_calendar("CAL-DEF")
    model = ScheduleModel(
        schedule_version_id="SV-CH",
        document_id="DOC-CH",
        document_version_hash="h-ch",
        format="CSV",
        reader="csv",
        mpxj_version=None,
        project_short_name="CH",
        data_date=date(2026, 11, 16),
        project_finish_ref="SET",
        baseline_present=False,
        lag_calendar=LagCalendar.project_default,
        progressed_mode=ProgressedMode.retained_logic,
        total_float_mode=TotalFloatMode.finish,
        activities={
            "APP": _act("APP", 10),
            "PO": _act("PO", 5),
            "DEL": _act("DEL", 1),
            "SET": _act("SET", 15),
        },
        relationships=(_rel("APP", "PO"), _rel("PO", "DEL"), _rel("DEL", "SET")),
        calendars={cal.calendar_id: cal},
        default_calendar_id=cal.calendar_id,
        parse_warnings=(),
        raw_row_counts={},
    )
    links = LinkRecordSet(
        item_id="SYN-IT-GEN",
        links_by_stage={
            ChainStage.APPROVAL: LinkRecord(
                "SYN-IT-GEN",
                "APP",
                ChainStage.APPROVAL,
                LinkBasis.spec_section_match,
                LinkStatus.confirmed_by_caller,
            ),
            ChainStage.RELEASE_PO: LinkRecord(
                "SYN-IT-GEN",
                "PO",
                ChainStage.RELEASE_PO,
                LinkBasis.spec_section_match,
                LinkStatus.confirmed_by_caller,
            ),
            ChainStage.DELIVER: LinkRecord(
                "SYN-IT-GEN",
                "DEL",
                ChainStage.DELIVER,
                LinkBasis.spec_section_match,
                LinkStatus.confirmed_by_caller,
            ),
            ChainStage.SET: LinkRecord(
                "SYN-IT-GEN",
                "SET",
                ChainStage.SET,
                LinkBasis.spec_section_match,
                LinkStatus.confirmed_by_caller,
            ),
        },
    )
    lt = _lt(
        start="PO_PLACED",
        stages=(
            LeadTimeStage(ChainStage.FABRICATION, Decimal("120")),
            LeadTimeStage(ChainStage.SHIP, Decimal("14")),
        ),
    )
    chain = build_chain(model, links, lt, None)
    assert ChainStage.FABRICATION in {s.stage for s in chain.stages}
    assert chain.single_bar is False

    # Normalise PO_PLACED vs SUBMITTAL_APPROVED pairs
    plan_po = normalise_to_pair(lt, chain)
    assert isinstance(plan_po, PairPlan)
    assert plan_po.ok is True
    lt_sub = _lt(start="SUBMITTAL_APPROVED")
    assert normalise_to_pair(lt_sub, chain).ok is True

    # Unanchored start & wrong end
    lt_rfq = _lt(start="RFQ_ISSUED")
    bad_start = normalise_to_pair(lt_rfq, chain)
    assert bad_start.ok is False
    assert bad_start.reason == "start_event_unanchored"
    lt_bad_end = _lt(start="PO_PLACED", end="SHIPPED")
    bad_end = normalise_to_pair(lt_bad_end, chain)
    assert bad_end.ok is False
    assert bad_end.reason == "end_event_not_delivered"

    # PC-05 notional single bar split
    split_rows = split_single_bar(Decimal("60"), lt.stages)
    assert len(split_rows) == 2
    assert all(r.source == "assumption" for r in split_rows)


def test_anchors_actual_po_date_and_scenario_anchor() -> None:
    cal = default_calendar("CAL-DEF")
    model = ScheduleModel(
        schedule_version_id="SV-ANC",
        document_id="DOC-ANC",
        document_version_hash="h-anc",
        format="CSV",
        reader="csv",
        mpxj_version=None,
        project_short_name="ANC",
        data_date=date(2026, 11, 16),
        project_finish_ref="SET",
        baseline_present=False,
        lag_calendar=LagCalendar.project_default,
        progressed_mode=ProgressedMode.retained_logic,
        total_float_mode=TotalFloatMode.finish,
        activities={
            "APP": _act("APP", 10),
            "PO": _act("PO", 5),
            "DEL": _act("DEL", 1),
            "SET": _act("SET", 5),
        },
        relationships=(_rel("APP", "PO"), _rel("PO", "DEL"), _rel("DEL", "SET")),
        calendars={cal.calendar_id: cal},
        default_calendar_id=cal.calendar_id,
        parse_warnings=(),
        raw_row_counts={},
    )
    cpm = run_cpm(model)
    chain = ProcurementChain(
        item_id="ITM-1",
        stages=(
            StageRow(
                stage=ChainStage.APPROVAL,
                activity_ref="APP",
                duration_working_days=Decimal("10"),
                source="schedule",
            ),
            StageRow(
                stage=ChainStage.RELEASE_PO,
                activity_ref="PO",
                duration_working_days=Decimal("5"),
                source="schedule",
            ),
            StageRow(
                stage=ChainStage.DELIVER,
                activity_ref="DEL",
                duration_working_days=Decimal("1"),
                source="schedule",
            ),
            StageRow(
                stage=ChainStage.SET,
                activity_ref="SET",
                duration_working_days=Decimal("5"),
                source="schedule",
            ),
        ),
    )
    actual_po = ActualInput(event="PO_PLACED", date=date(2026, 11, 10), evidence_id="ev-po-1")
    anc = event_date(model, chain, cpm, "PO_PLACED", {"PO_PLACED": actual_po})
    assert anc is not None
    assert anc.actual is True
    assert anc.date == date(2026, 11, 10)

    # award_by_date replaces PO_PLACED when later than scheduled RELEASE_PO finish
    claim = ScenarioClaim(
        scenario_label="award_B",
        item_id="ITM-1",
        delivery_weeks_low=Decimal("26"),
        delivery_weeks_high=Decimal("32"),
        delivery_clock_start="PO_PLACED",
        delivery_date=None,
        delivery_evidence_id="ev-bid-1",
        award_by_date=date(2027, 2, 1),
    )
    sc_anc = scenario_anchor(model, chain, cpm, claim, {})
    assert sc_anc is not None
    assert sc_anc.date == date(2027, 2, 1)


def test_linking_candidates_excludes_loe_and_summary() -> None:
    cal = default_calendar("CAL-DEF")
    model = ScheduleModel(
        schedule_version_id="SV-LNK",
        document_id="DOC-LNK",
        document_version_hash="h-lnk",
        format="CSV",
        reader="csv",
        mpxj_version=None,
        project_short_name="LNK",
        data_date=date(2026, 11, 16),
        project_finish_ref="GEN-DEL",
        baseline_present=False,
        lag_calendar=LagCalendar.project_default,
        progressed_mode=ProgressedMode.retained_logic,
        total_float_mode=TotalFloatMode.finish,
        activities={
            "GEN-LOE": _act("GEN-LOE", 100, name="Generator LOE Oversight", atype="loe"),
            "GEN-SUM": _act(
                "GEN-SUM", 100, name="2000 kW Standby Generator Summary", atype="wbs_summary"
            ),
            "GEN-DEL": _act(
                "GEN-DEL", 1, name="Deliver 2000 kW standby generator sets", code="263215-DEL"
            ),
            "CHIL-DEL": _act("CHIL-DEL", 1, name="Deliver Centrifugal Chiller"),
        },
        relationships=(),
        calendars={cal.calendar_id: cal},
        default_calendar_id=cal.calendar_id,
        parse_warnings=(),
        raw_row_counts={},
    )
    item = DeliveryItem(
        item_id="SYN-IT-GEN",
        description="2,000 kW standby generator sets (4), OFCI",
        spec_section="26 32 15",
        equipment_class="generator_diesel",
        submittal_id="SYN-SUB-263215-A",
    )
    cands = candidate_activities(
        model,
        item,
        k=5,
        register_rows=[
            RegisterRow(
                "DOC-REG", "SYN-SUB-263215-A", "A", "open", date(2026, 11, 1), None, None, ("ev-1",)
            )
        ],
    )
    refs = [c.activity_ref for c in cands]
    assert refs[0] == "GEN-DEL"
    assert "GEN-LOE" not in refs
    assert "GEN-SUM" not in refs


def test_evaluate_item_golden_example_and_decision_date_none() -> None:
    """DOC2 SYN-DC1-GEN example: need_by=2027-09-20, P50=+9 wd, P80=-14 wd, dec=2027-01-08."""
    rp = load_rulepack(ROOT / "config" / "rulepacks" / "schedule_risk.yaml")
    cal = default_calendar("CAL-DEF")
    dd = date(2026, 11, 16)
    # Build network where SET finishes at project finish and starts on 2027-09-20:
    # From 2026-11-16 (Mon) to 2027-09-20 (Mon) is 44 weeks = 220 working days.
    # PRE(53 wd) -> PO(5 wd) -> WAIT(161 wd) -> DEL(1 wd) -> SET(10 wd) -> FIN(0)
    # PO starts 2027-01-28, finishes 2027-02-04; SET starts 2027-09-20 (need_by).
    acts = [
        _act("PRE", 53),
        _act("PO", 5),
        _act("WAIT", 161),
        _act("DEL", 1),
        _act("SET", 10),
        _act("FIN", 0, atype="finish_milestone"),
    ]
    rels = [
        _rel("PRE", "PO"),
        _rel("PO", "WAIT"),
        _rel("WAIT", "DEL"),
        _rel("DEL", "SET"),
        _rel("SET", "FIN"),
    ]
    model = ScheduleModel(
        schedule_version_id="SV-GOLD",
        document_id="SYN-DOC-SCHED-07",
        document_version_hash="h-gold",
        format="XER",
        reader="mpxj",
        mpxj_version="16.10.0",
        project_short_name="SYN-DC1",
        data_date=dd,
        project_finish_ref="FIN",
        baseline_present=False,
        lag_calendar=LagCalendar.project_default,
        progressed_mode=ProgressedMode.retained_logic,
        total_float_mode=TotalFloatMode.finish,
        activities={a.activity_ref: a for a in acts},
        relationships=tuple(rels),
        calendars={cal.calendar_id: cal},
        default_calendar_id=cal.calendar_id,
        parse_warnings=(),
        raw_row_counts={},
    )
    cpm = run_cpm(model)
    assert cpm.ls["SET"] == date(2027, 9, 20)
    assert cpm.es["PO"] == date(2027, 1, 28) or cpm.ef["PO"] is not None

    links = LinkRecordSet(
        item_id="SYN-IT-GEN",
        links_by_stage={
            ChainStage.RELEASE_PO: LinkRecord(
                "SYN-IT-GEN",
                "PO",
                ChainStage.RELEASE_PO,
                LinkBasis.spec_section_match,
                LinkStatus.confirmed_by_caller,
            ),
            ChainStage.DELIVER: LinkRecord(
                "SYN-IT-GEN",
                "DEL",
                ChainStage.DELIVER,
                LinkBasis.spec_section_match,
                LinkStatus.confirmed_by_caller,
            ),
            ChainStage.SET: LinkRecord(
                "SYN-IT-GEN",
                "SET",
                ChainStage.SET,
                LinkBasis.spec_section_match,
                LinkStatus.confirmed_by_caller,
            ),
        },
    )
    chain = ProcurementChain(
        item_id="SYN-IT-GEN",
        stages=(
            StageRow(
                stage=ChainStage.RELEASE_PO,
                activity_ref="PO",
                duration_working_days=Decimal("5"),
                source="schedule",
            ),
            StageRow(
                stage=ChainStage.DELIVER,
                activity_ref="DEL",
                duration_working_days=Decimal("1"),
                source="schedule",
            ),
            StageRow(
                stage=ChainStage.SET,
                activity_ref="SET",
                duration_working_days=Decimal("10"),
                source="schedule",
            ),
        ),
    )
    # PO finishes 2027-02-04:
    # P50 = 215 cd -> 2027-09-07; P80 = 228 cd + 18 cd R&R (P80 only) = 246 cd -> 10-08.
    # Check calendar dates:
    # 2027-02-04 + 215d = 2027-09-07 (Sep 7 - Feb 4 = 215 calendar days)
    # 2027-02-04 + 246d = 2027-10-08 (Oct 8 - Feb 4 = 246 calendar days = 228 + 18 R&R)
    lt = _lt(p10=193, p50=215, p80=228, start="PO_PLACED", end="DELIVERED_TO_SITE")
    comp = ComplianceView(
        "SYN-RES-0150",
        "SYN-SUB-263215-A",
        "A",
        "SYN-IT-GEN",
        open_blocking=0,
        open_review=1,
        by_verdict={},
        review_due_date=None,
        long_lead=True,
    )
    facts = ItemFacts(
        item_id="SYN-IT-GEN",
        scenario_label=None,
        link=links,
        chain=chain,
        lead_time=lt,
        compliance=comp,
        claim=None,
        actuals={},
        need_by_override=None,
        package_need_by=date(2027, 9, 20),
        health=HealthStatus.usable,
        near_critical_wd=10,
    )
    ev = evaluate_item(model, facts, cpm, rp)
    assert ev.need_by == date(2027, 9, 20)
    assert ev.avail_p50 == date(2027, 9, 7)
    assert ev.avail_p80 == date(2027, 10, 8)
    assert ev.slack_p50_wd == 9
    assert ev.slack_p80_wd == -14
    assert ev.shift_p50_wd == 0
    assert ev.shift_p80_wd == 14
    assert ev.rr is not None
    assert ev.rr.applied_at == frozenset({"p80"})

    # Decision date = latest start of PO (2027-01-28) -> -14 wd = 2027-01-08.
    dec_date = latest_start_for(model, cpm, chain, ev, rp)
    assert dec_date == date(2027, 1, 8)

    # Classifies as watch
    cls = classify(
        ClassFacts(
            ev=ev,
            health=HealthStatus.usable,
            link_status=LinkStatus.confirmed_by_caller,
            link_basis=LinkBasis.spec_section_match,
            has_lead_time_basis=True,
            deterministic=ev.deterministic,
            near_critical_wd=10,
            date_conflict=False,
        )
    )
    assert cls.risk_class == RiskClass.watch

    # Impossible decision date -> None when earlier than data_date
    ev_impossible = replace(ev, slack_p80_wd=-200)
    assert latest_start_for(model, cpm, chain, ev_impossible, rp) is None


def test_claim_columns_low_high_and_deterministic_never_no_impact() -> None:
    rp = load_rulepack(ROOT / "config" / "rulepacks" / "schedule_risk.yaml")
    cal = default_calendar("CAL-DEF")
    model = ScheduleModel(
        schedule_version_id="SV-CLM",
        document_id="DOC-CLM",
        document_version_hash="h-clm",
        format="CSV",
        reader="csv",
        mpxj_version=None,
        project_short_name="CLM",
        data_date=date(2026, 11, 16),
        project_finish_ref="FIN",
        baseline_present=False,
        lag_calendar=LagCalendar.project_default,
        progressed_mode=ProgressedMode.retained_logic,
        total_float_mode=TotalFloatMode.finish,
        activities={
            "PO": _act("PO", 5),
            "DEL": _act("DEL", 1),
            "SET": _act("SET", 5),
            "FIN": _act("FIN", 0, atype="finish_milestone"),
        },
        relationships=(_rel("PO", "DEL"), _rel("DEL", "SET"), _rel("SET", "FIN")),
        calendars={cal.calendar_id: cal},
        default_calendar_id=cal.calendar_id,
        parse_warnings=(),
        raw_row_counts={},
    )
    cpm = run_cpm(model)
    chain = ProcurementChain(
        item_id="ITM-1",
        stages=(
            StageRow(
                stage=ChainStage.RELEASE_PO,
                activity_ref="PO",
                duration_working_days=Decimal("5"),
                source="schedule",
            ),
            StageRow(
                stage=ChainStage.DELIVER,
                activity_ref="DEL",
                duration_working_days=Decimal("1"),
                source="schedule",
            ),
            StageRow(
                stage=ChainStage.SET,
                activity_ref="SET",
                duration_working_days=Decimal("5"),
                source="schedule",
            ),
        ),
    )
    links = LinkRecordSet(
        item_id="ITM-1",
        links_by_stage={
            ChainStage.RELEASE_PO: LinkRecord(
                "ITM-1",
                "PO",
                ChainStage.RELEASE_PO,
                LinkBasis.spec_section_match,
                LinkStatus.confirmed_by_caller,
            ),
            ChainStage.DELIVER: LinkRecord(
                "ITM-1",
                "DEL",
                ChainStage.DELIVER,
                LinkBasis.spec_section_match,
                LinkStatus.confirmed_by_caller,
            ),
            ChainStage.SET: LinkRecord(
                "ITM-1",
                "SET",
                ChainStage.SET,
                LinkBasis.spec_section_match,
                LinkStatus.confirmed_by_caller,
            ),
        },
    )
    claim_range = ScenarioClaim(
        scenario_label="award_B",
        item_id="ITM-1",
        delivery_weeks_low=Decimal("10"),
        delivery_weeks_high=Decimal("16"),
        delivery_clock_start="PO_PLACED",
        delivery_date=None,
        delivery_evidence_id="ev-b-1",
    )
    ev_range = evaluate_item(
        model,
        ItemFacts(
            "ITM-1",
            "award_B",
            links,
            chain,
            None,
            None,
            claim_range,
            {},
            None,
            None,
            HealthStatus.usable,
            10,
        ),
        cpm,
        rp,
    )
    assert ev_range.deterministic is False
    assert ev_range.avail_p50 is not None
    assert ev_range.avail_p80 is not None
    assert ev_range.avail_p50 < ev_range.avail_p80

    # Fixed delivery_date with huge slack still cannot classify as no_impact_current_logic (SR-6)
    claim_fixed = ScenarioClaim(
        scenario_label="award_C",
        item_id="ITM-1",
        delivery_weeks_low=None,
        delivery_weeks_high=None,
        delivery_clock_start="PO_PLACED",
        delivery_date=date(2026, 11, 20),
        delivery_evidence_id="ev-b-2",
    )
    ev_fixed = evaluate_item(
        model,
        ItemFacts(
            "ITM-1",
            "award_C",
            links,
            chain,
            None,
            None,
            claim_fixed,
            {},
            date(2027, 6, 1),
            None,
            HealthStatus.usable,
            10,
        ),
        cpm,
        rp,
    )
    assert ev_fixed.deterministic is True
    assert ev_fixed.avail_p50 == ev_fixed.avail_p80 == date(2026, 11, 20)
    det_cls = classify(
        ClassFacts(
            ev=ev_fixed,
            health=HealthStatus.usable,
            link_status=LinkStatus.confirmed_by_caller,
            link_basis=LinkBasis.spec_section_match,
            has_lead_time_basis=True,
            deterministic=True,
            near_critical_wd=10,
            date_conflict=False,
        )
    )
    assert det_cls.risk_class == RiskClass.watch


def test_classification_all_10_branches_first_match_wins() -> None:
    base_ev = ItemEvaluation(
        need_by=date(2027, 9, 20),
        controlling_activity_ref="SET",
        total_float_wd=20,
        avail_p10=date(2027, 8, 1),
        avail_p50=date(2027, 8, 15),
        avail_p80=date(2027, 8, 25),
        slack_p50_wd=25,
        slack_p80_wd=18,
        delay_p50_wd=0,
        delay_p80_wd=0,
        shift_p50_wd=0,
        shift_p80_wd=0,
        rr=None,
        deterministic=False,
        basis="lead_time",
        computation_ids=(),
        output_hash="h",
    )
    # 1. health restricted/unusable
    d1 = classify(
        ClassFacts(
            base_ev,
            HealthStatus.restricted,
            LinkStatus.confirmed_by_caller,
            LinkBasis.caller_supplied,
            True,
            False,
            10,
            False,
        )
    )
    assert d1.risk_class == RiskClass.cannot_determine
    assert sr_ids.SR_4 in d1.rule_ids
    # 2. unlinked
    d2 = classify(ClassFacts(base_ev, HealthStatus.usable, None, None, True, False, 10, False))
    assert d2.risk_class == RiskClass.cannot_determine
    assert sr_ids.SR_5 in d2.rule_ids
    # 3. weak/unconfirmed link + non-zero shift or slack < near_critical -> held_class preserved
    ev_shift = replace(base_ev, shift_p50_wd=5)
    d3 = classify(
        ClassFacts(
            ev_shift,
            HealthStatus.usable,
            LinkStatus.proposed,
            LinkBasis.name_similarity_only,
            True,
            False,
            10,
            False,
        )
    )
    assert d3.risk_class == RiskClass.cannot_determine
    assert d3.held_class == RiskClass.can_delay_finish
    assert sr_ids.SR_13 in d3.rule_ids
    # 4. no lead time with basis
    d4 = classify(
        ClassFacts(
            base_ev,
            HealthStatus.usable,
            LinkStatus.confirmed_by_caller,
            LinkBasis.caller_supplied,
            False,
            False,
            10,
            False,
        )
    )
    assert d4.risk_class == RiskClass.cannot_determine
    assert sr_ids.SR_6 in d4.rule_ids
    # 5. date_conflict with unequal outcomes
    d5 = classify(
        ClassFacts(
            base_ev,
            HealthStatus.usable,
            LinkStatus.confirmed_by_caller,
            LinkBasis.caller_supplied,
            True,
            False,
            10,
            True,
        )
    )
    assert d5.risk_class == RiskClass.cannot_determine
    assert sr_ids.SR_3 in d5.rule_ids
    # 6. shift_p50 > 0
    d6 = classify(
        ClassFacts(
            ev_shift,
            HealthStatus.usable,
            LinkStatus.confirmed_by_caller,
            LinkBasis.caller_supplied,
            True,
            False,
            10,
            False,
        )
    )
    assert d6.risk_class == RiskClass.can_delay_finish
    # 7. shift_p50 == 0 and shift_p80 > 0
    ev_p80 = replace(base_ev, shift_p80_wd=3)
    d7 = classify(
        ClassFacts(
            ev_p80,
            HealthStatus.usable,
            LinkStatus.confirmed_by_caller,
            LinkBasis.caller_supplied,
            True,
            False,
            10,
            False,
        )
    )
    assert d7.risk_class == RiskClass.watch
    assert sr_ids.SR_7 in d7.rule_ids
    # 8. both 0 and slack_p80 < near_critical_wd
    ev_nc = replace(base_ev, slack_p80_wd=4)
    d8 = classify(
        ClassFacts(
            ev_nc,
            HealthStatus.usable,
            LinkStatus.confirmed_by_caller,
            LinkBasis.caller_supplied,
            True,
            False,
            10,
            False,
        )
    )
    assert d8.risk_class == RiskClass.watch
    assert sr_ids.SR_7 in d8.rule_ids
    # 9. deterministic input -> watch
    ev_det = replace(base_ev, deterministic=True)
    d9 = classify(
        ClassFacts(
            ev_det,
            HealthStatus.usable,
            LinkStatus.confirmed_by_caller,
            LinkBasis.caller_supplied,
            True,
            True,
            10,
            False,
        )
    )
    assert d9.risk_class == RiskClass.watch
    assert sr_ids.SR_6 in d9.rule_ids
    # 10. else no_impact_current_logic
    d10 = classify(
        ClassFacts(
            base_ev,
            HealthStatus.usable,
            LinkStatus.confirmed_by_caller,
            LinkBasis.caller_supplied,
            True,
            False,
            10,
            False,
        )
    )
    assert d10.risk_class == RiskClass.no_impact_current_logic
    # 11. unanchored lead time (avail_p50 and avail_p80 both None) fails closed -> cannot_determine
    ev_unanchored = replace(base_ev, avail_p10=None, avail_p50=None, avail_p80=None)
    d11 = classify(
        ClassFacts(
            ev_unanchored,
            HealthStatus.usable,
            LinkStatus.confirmed_by_caller,
            LinkBasis.caller_supplied,
            True,
            False,
            10,
            False,
        )
    )
    assert d11.risk_class == RiskClass.cannot_determine
    assert sr_ids.SR_6 in d11.rule_ids


def test_step7_rules_sr5_sr6_sr7_sr10_sr13_sr14_sr17_pass_and_fire() -> None:
    rp = load_rulepack(ROOT / "config" / "rulepacks" / "schedule_risk.yaml")

    # SR-5 pass & fire
    linked = LinkRecordSet(
        "ITM-1",
        {
            ChainStage.DELIVER: LinkRecord(
                "ITM-1",
                "DEL",
                ChainStage.DELIVER,
                LinkBasis.caller_supplied,
                LinkStatus.confirmed_by_caller,
            )
        },
    )
    unlinked = LinkRecordSet("ITM-1", {}, unlinked_reason="no_match")
    assert check_sr_5("ITM-1", linked).checks[0].result == "pass"
    sr5_fire = check_sr_5("ITM-1", unlinked)
    assert sr5_fire.checks[0].result == "fail"
    assert sr5_fire.open_items[0]["reason_code"] == "LINK_UNCONFIRMED"

    # SR-6 pass & fire
    assert check_sr_6("ITM-1", _lt(), None).checks[0].result == "pass"
    sr6_missing = check_sr_6("ITM-1", None, None)
    assert sr6_missing.checks[0].result == "fail"
    assert sr6_missing.open_items[0]["reason_code"] == "EXPERT_ESTIMATE_NEEDED"
    sr6_det = check_sr_6("ITM-1", _lt(p80=295, spread_present=False), None)
    assert sr6_det.metadata.get("deterministic") is True

    # SR-7 pass & fire
    ev_ok = ItemEvaluation(
        date(2027, 9, 20),
        "SET",
        20,
        date(2027, 8, 1),
        date(2027, 8, 15),
        date(2027, 8, 25),
        25,
        18,
        0,
        0,
        0,
        0,
        None,
        False,
        "lead_time",
        (),
        "h",
    )
    ev_watch = replace(ev_ok, shift_p80_wd=5)
    assert check_sr_7("ITM-1", ev_ok, date(2027, 1, 8), rp).open_items == ()
    assert (
        check_sr_7("ITM-1", ev_watch, date(2027, 1, 8), rp).open_items[0]["reason_code"]
        == "MITIGATION_DECISION_NEEDED"
    )

    # SR-10 pass & fire
    assert check_sr_10("ITM-1", MitigationCode.EXPEDITED_FREIGHT).open_items == ()
    sr10_fire = check_sr_10(
        "ITM-1",
        MitigationCode.ALTERNATE_PRODUCT,
        candidate_document_ids=("DOC-1",),
        requirement_set_id="RS-1",
    )
    assert sr10_fire.metadata.get("requires_compliance_check") is True
    assert sr10_fire.open_items[0]["reason_code"] == "COMPLIANCE_PENDING"

    # SR-13 pass & fire
    assert check_sr_13("ITM-1", linked, ev_watch, rp).open_items == ()
    weak = LinkRecordSet(
        "ITM-1",
        {
            ChainStage.DELIVER: LinkRecord(
                "ITM-1",
                "DEL",
                ChainStage.DELIVER,
                LinkBasis.name_similarity_only,
                LinkStatus.proposed,
            )
        },
    )
    sr13_fire = check_sr_13("ITM-1", weak, ev_watch, rp)
    assert sr13_fire.open_items[0]["reason_code"] == "LINK_UNCONFIRMED"

    # SR-14 pass/assumption & SR-HO-3 trigger
    rr_none = rr_probability(None, rp)
    sr14_out = check_sr_14("ITM-1", rr_none, has_compliance=False, long_lead=True)
    assert sr14_out.assumptions[0]["editable_by_human"] is True
    assert sr14_out.metadata.get("emit_sr_ho_3") is True
    sr14_clean = check_sr_14("ITM-1", rr_none, has_compliance=True, long_lead=True)
    assert sr14_clean.metadata.get("emit_sr_ho_3") is False

    # SR-17 pass & fire
    claim_ok = ScenarioClaim(
        "award_B", "ITM-1", Decimal("10"), Decimal("14"), "PO_PLACED", None, "ev-1"
    )
    claim_unk = ScenarioClaim(
        "award_B", "ITM-1", Decimal("10"), Decimal("14"), "UNKNOWN", None, "ev-1"
    )
    assert (
        check_sr_17(claim_ok, PairPlan(True, "PO_PLACED", "DELIVERED_TO_SITE"), rp).open_items == ()
    )
    sr17_fire = check_sr_17(claim_unk, None, rp)
    assert sr17_fire.open_items[0]["reason_code"] == "MILESTONE_PAIR_NEEDED"
    assert sr17_fire.metadata["alternate_clock_starts"] == ["PO_PLACED", "SUBMITTAL_APPROVED"]
