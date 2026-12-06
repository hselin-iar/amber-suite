"""Step 8 tests: seeded Monte Carlo SRA, P50/P80 only, triangular sensitivity, and SR-15."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from amber.core.contract.tasks.schedule_risk import (
    ChainStage,
    ConstraintType,
    HealthStatus,
    LagCalendar,
    LinkBasis,
    LinkStatus,
    MilestonePairView,
    ProgressedMode,
    StageRow,
    TotalFloatMode,
)
from amber.specialists.schedule_risk.config import load_rulepack
from amber.specialists.schedule_risk.domain.calendars import default_calendar
from amber.specialists.schedule_risk.domain.cpm import run_cpm
from amber.specialists.schedule_risk.domain.sra import run_sra
from amber.specialists.schedule_risk.models import (
    Activity,
    ComplianceView,
    ItemFacts,
    LeadTimeView,
    LinkRecord,
    LinkRecordSet,
    ProcurementChain,
    Relationship,
    RowRef,
    ScheduleModel,
)
from amber.specialists.schedule_risk.rules.sra_rules import check_sr_15

ROOT = Path(__file__).resolve().parents[3]


def _row(key: str) -> RowRef:
    return RowRef(table="TASK", row_key=key, ordinal=1, field_cols={"code": 1})


def _act(ref: str, dur: int, *, atype: str = "task") -> Activity:
    return Activity(
        activity_ref=ref,
        uid=ref,
        code=ref,
        name=ref,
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
        notes_text="",
        row=_row(ref),
    )


def _rel(pred: str, succ: str) -> Relationship:
    return Relationship(
        pred_ref=pred,
        succ_ref=succ,
        type="FS",
        lag_raw=Decimal(0),
        lag_raw_unit="wd",
        lag_wd=Decimal(0),
        lag_is_elapsed=False,
        lag_is_percent=False,
        row=_row(f"{pred}-{succ}"),
    )


def _sra_fixture(*, wide_spread: bool = False) -> tuple[ScheduleModel, list[ItemFacts]]:
    cal = default_calendar("CAL-DEF")
    dd = date(2026, 11, 16)
    acts = [
        _act("REV", 10),
        _act("FAB", 100),
        _act("SET", 10),
        _act("CIV", 80),  # shorter parallel path so FAB dominates driving path
        _act("FIN", 0, atype="finish_milestone"),
    ]
    rels = [_rel("REV", "FAB"), _rel("FAB", "SET"), _rel("SET", "FIN"), _rel("CIV", "FIN")]
    model = ScheduleModel(
        schedule_version_id="SV-SRA",
        document_id="DOC-SRA",
        document_version_hash="h-sra",
        format="CSV",
        reader="csv",
        mpxj_version=None,
        project_short_name="SRA",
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
    lt = LeadTimeView(
        result_id="R-LT-SRA",
        finding_id="F-LT-SRA",
        item_id="ITM-1",
        scenario_quote_id=None,
        p10_days=120 if not wide_spread else 100,
        p50_days=140,
        p80_days=168 if not wide_spread else 360,
        milestone_pair=MilestonePairView(
            start_event="SUBMITTAL_APPROVED",
            end_event="DELIVERED_TO_SITE",
            calendar="CALENDAR_DAYS",
        ),
        stages=(),
        method="pool",
        as_of=dd,
        valid_until=date(2027, 2, 16),
        evidence_confidence_band="medium",
        interval=None,
        commitment_status="prediction_not_commitment",
        needed_by_date=None,
        spread_present=True,
    )
    links = LinkRecordSet(
        item_id="ITM-1",
        links_by_stage={
            ChainStage.SUBMITTAL_REVIEW: LinkRecord(
                "ITM-1",
                "REV",
                ChainStage.SUBMITTAL_REVIEW,
                LinkBasis.spec_section_match,
                LinkStatus.confirmed_by_caller,
            ),
            ChainStage.DELIVER: LinkRecord(
                "ITM-1",
                "FAB",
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
    chain = ProcurementChain(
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
                activity_ref="FAB",
                duration_working_days=Decimal("100"),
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
    comp = ComplianceView("R-CMP", "SUB-1", "A", "ITM-1", 0, 1, {}, None, True)
    facts = ItemFacts(
        "ITM-1", None, links, chain, lt, comp, None, {}, None, None, HealthStatus.usable, 10
    )
    return model, [facts]


def test_sra_same_seed_bit_identical_and_p50_p80_only() -> None:
    rp = load_rulepack(ROOT / "config" / "rulepacks" / "schedule_risk.yaml")
    model, items = _sra_fixture()
    cpm = run_cpm(model)

    res1 = run_sra(model, cpm, items, iterations=None, seed=42, cfg=rp)
    res2 = run_sra(model, cpm, items, iterations=None, seed=42, cfg=rp)
    assert res1 == res2
    assert res1.iterations == 2000
    assert res1.seed == 42
    assert res1.finish_p50_date <= res1.finish_p80_date
    assert "ITM-1" in res1.criticality_index
    assert Decimal("0.5") <= res1.criticality_index["ITM-1"] <= Decimal("1")
    # Contract & RiskSummary report P50 and P80 only (no P90 attribute)
    assert not any("90" in attr for attr in vars(res1))

    # Respect max_iterations cap (10,000)
    res_cap = run_sra(model, cpm, items, iterations=50000, seed=7, cfg=rp)
    assert res_cap.iterations == 10000


def test_sr15_shape_sensitivity_pass_and_fire() -> None:
    rp = load_rulepack(ROOT / "config" / "rulepacks" / "schedule_risk.yaml")

    model_narrow, items_narrow = _sra_fixture(wide_spread=False)
    res_narrow = run_sra(
        model_narrow, run_cpm(model_narrow), items_narrow, iterations=2000, seed=123, cfg=rp
    )
    out_narrow = check_sr_15(res_narrow, rp)
    assert out_narrow.checks[0].result == "pass"

    model_wide, items_wide = _sra_fixture(wide_spread=True)
    res_wide = run_sra(
        model_wide, run_cpm(model_wide), items_wide, iterations=2000, seed=123, cfg=rp
    )
    assert res_wide.sensitivity_delta_p80_wd > 5
    assert res_wide.shape_sensitive is True
    out_wide = check_sr_15(res_wide, rp)
    assert out_wide.metadata.get("band_cap") == "low"


@given(seed=st.integers(min_value=0, max_value=10_000))
@settings(max_examples=10, deadline=None)
def test_sra_property_p50_le_p80_and_deterministic_seed(seed: int) -> None:
    rp = load_rulepack(ROOT / "config" / "rulepacks" / "schedule_risk.yaml")
    model, items = _sra_fixture()
    cpm = run_cpm(model)
    r = run_sra(model, cpm, items, iterations=200, seed=seed, cfg=rp)
    assert r.finish_p50_date <= r.finish_p80_date
