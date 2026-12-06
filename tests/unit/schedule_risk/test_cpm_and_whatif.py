"""Step 4 tests: CPM, what-if overrides, DOC2 example network, and property tests."""

from __future__ import annotations

import ast
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from amber.core.contract.tasks.schedule_risk import (
    ConstraintType,
    LagCalendar,
    ProgressedMode,
    TotalFloatMode,
)
from amber.eval.reference_cpm import solve_reference_cpm
from amber.specialists.schedule_risk.domain.calendars import add_workdays, default_calendar
from amber.specialists.schedule_risk.domain.cpm import run_cpm
from amber.specialists.schedule_risk.domain.whatif import (
    apply_overrides,
    delay_override,
    finish_effect,
)
from amber.specialists.schedule_risk.models import (
    Activity,
    Override,
    Relationship,
    RowRef,
    ScheduleModel,
)

ROOT = Path(__file__).resolve().parents[3]


def _row(key: str) -> RowRef:
    return RowRef(table="TASK", row_key=key, ordinal=1, field_cols={"code": 1})


def _act(
    ref: str,
    dur: int,
    *,
    atype: str = "task",
    ctype: ConstraintType = ConstraintType.AS_SOON_AS_POSSIBLE,
    cdate: date | None = None,
    actual_start: date | None = None,
    actual_finish: date | None = None,
    rem: int | None = None,
) -> Activity:
    return Activity(
        activity_ref=ref,
        uid=ref,
        code=ref,
        name=ref,
        wbs_path="1",
        activity_type=atype,  # type: ignore[arg-type]
        calendar_id=None,
        original_duration_wd=Decimal(dur),
        remaining_duration_wd=Decimal(dur if rem is None else rem),
        actual_start=actual_start,
        actual_finish=actual_finish,
        constraint_type=ctype,
        constraint_date=cdate,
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


def _rel(
    pred: str,
    succ: str,
    rtype: str = "FS",
    lag_wd: int = 0,
) -> Relationship:
    return Relationship(
        pred_ref=pred,
        succ_ref=succ,
        type=rtype,  # type: ignore[arg-type]
        lag_raw=Decimal(lag_wd),
        lag_raw_unit="wd",
        lag_wd=Decimal(lag_wd),
        lag_is_elapsed=False,
        lag_is_percent=False,
        row=_row(f"{pred}-{succ}"),
    )


def _model(
    activities: list[Activity],
    rels: list[Relationship],
    *,
    data_date: date = date(2026, 11, 16),
    finish_ref: str = "FIN",
    progressed: ProgressedMode = ProgressedMode.retained_logic,
    tf_mode: TotalFloatMode = TotalFloatMode.finish,
) -> ScheduleModel:
    cal = default_calendar()
    return ScheduleModel(
        schedule_version_id="SV-TEST",
        document_id="DOC-SCH-1",
        document_version_hash="hash-1",
        format="CSV",
        reader="csv",
        mpxj_version=None,
        project_short_name="TEST",
        data_date=data_date,
        project_finish_ref=finish_ref,
        baseline_present=False,
        lag_calendar=LagCalendar.project_default,
        progressed_mode=progressed,
        total_float_mode=tf_mode,
        activities={a.activity_ref: a for a in activities},
        relationships=tuple(rels),
        calendars={cal.calendar_id: cal},
        default_calendar_id=cal.calendar_id,
        parse_warnings=(),
        raw_row_counts={"TASK": len(activities), "TASKPRED": len(rels)},
    )


def test_reference_cpm_imports_no_domain_code() -> None:
    ref_path = ROOT / "src" / "amber" / "eval" / "reference_cpm.py"
    tree = ast.parse(ref_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert "schedule_risk.domain" not in alias.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert "schedule_risk.domain" not in node.module


def test_fs_ss_ff_sf() -> None:
    dd = date(2026, 11, 16)
    acts = [_act("A", 5), _act("B", 4), _act("C", 3), _act("FIN", 0, atype="finish_milestone")]
    rels = [
        _rel("A", "B", "SS", 2),
        _rel("A", "C", "FF", 1),
        _rel("B", "FIN", "FS", 0),
        _rel("C", "FIN", "FS", 0),
    ]
    model = _model(acts, rels, data_date=dd)
    res = run_cpm(model)
    ref = solve_reference_cpm(model)
    assert res.es == ref.es
    assert res.ef == ref.ef
    assert res.ls == ref.ls
    assert res.lf == ref.lf
    assert res.total_float_wd == ref.total_float_wd
    assert res.es["B"] == add_workdays(default_calendar(), dd, 2)
    assert res.ef["C"] == add_workdays(default_calendar(), res.ef["A"], 1)

    # SF(5): A finish >= C start + 5? SF means Pred Start + lag <= Succ Finish
    acts_sf = [_act("S", 2), _act("T", 2), _act("FIN", 0, atype="finish_milestone")]
    rels_sf = [_rel("S", "T", "SF", 6), _rel("T", "FIN", "FS", 0)]
    m_sf = _model(acts_sf, rels_sf, data_date=dd)
    r_sf = run_cpm(m_sf)
    assert r_sf.ef["T"] >= add_workdays(default_calendar(), r_sf.es["S"], 6)
    assert r_sf.ef == solve_reference_cpm(m_sf).ef


def test_constraints_snet_fnlt_mso() -> None:
    dd = date(2026, 11, 16)
    snet_date = date(2026, 11, 25)
    acts = [
        _act("A", 5, ctype=ConstraintType.START_NO_EARLIER_THAN, cdate=snet_date),
        _act("FIN", 0, atype="finish_milestone"),
    ]
    m1 = _model(acts, [_rel("A", "FIN")], data_date=dd)
    r1 = run_cpm(m1)
    assert r1.es["A"] == snet_date
    assert r1.es == solve_reference_cpm(m1).es

    # FNLT forces LF <= constraint date -> negative float when EF > constraint date
    fnlt_date = date(2026, 11, 18)
    acts2 = [
        _act("A", 5, ctype=ConstraintType.FINISH_NO_LATER_THAN, cdate=fnlt_date),
        _act("FIN", 0, atype="finish_milestone"),
    ]
    m2 = _model(acts2, [_rel("A", "FIN")], data_date=dd)
    r2 = run_cpm(m2)
    assert r2.total_float_wd["A"] < 0
    assert r2.total_float_wd == solve_reference_cpm(m2).total_float_wd

    # MSO pins both ES and LS
    mso_date = date(2026, 11, 20)
    acts3 = [
        _act("A", 3, ctype=ConstraintType.MUST_START_ON, cdate=mso_date),
        _act("FIN", 0, atype="finish_milestone"),
    ]
    m3 = _model(acts3, [_rel("A", "FIN")], data_date=dd)
    r3 = run_cpm(m3)
    assert r3.es["A"] == mso_date
    assert r3.ls["A"] == mso_date
    assert r3.ls == solve_reference_cpm(m3).ls


def test_progress_retained_logic_vs_override() -> None:
    dd = date(2026, 11, 16)
    # Predecessor A unfinished (remaining 4 wd), Successor B started out-of-sequence!
    acts = [
        _act("A", 5, rem=4),
        _act("B", 3, actual_start=date(2026, 11, 12), rem=2),
        _act("FIN", 0, atype="finish_milestone"),
    ]
    rels = [_rel("A", "B"), _rel("B", "FIN")]
    m_ret = _model(acts, rels, data_date=dd, progressed=ProgressedMode.retained_logic)
    m_ovr = _model(acts, rels, data_date=dd, progressed=ProgressedMode.progress_override)
    r_ret = run_cpm(m_ret)
    r_ovr = run_cpm(m_ovr)
    # Retained logic waits for A to finish; progress override lets B finish in 2 wd from data date
    assert r_ret.ef["B"] > r_ovr.ef["B"]
    assert r_ret.ef == solve_reference_cpm(m_ret).ef
    assert r_ovr.ef == solve_reference_cpm(m_ovr).ef


def test_total_float_modes() -> None:
    dd = date(2026, 11, 16)
    # In-progress task A started Nov 10 (4 wd before data date), remaining 2 wd -> EF=Nov 18.
    # Parallel task B takes 6 wd -> FIN=Nov 24 -> LF_A=Nov 24, LS_A=Nov 20.
    # finish TF = Nov 18 -> Nov 24 (4 wd); start TF = Nov 10 -> Nov 20 (8 wd).
    acts = [
        _act("A", 6, actual_start=date(2026, 11, 10), rem=2),
        _act("B", 6),
        _act("FIN", 0, atype="finish_milestone"),
    ]
    rels = [_rel("A", "FIN", "FS", 0), _rel("B", "FIN", "FS", 0)]
    r_fin = run_cpm(_model(acts, rels, data_date=dd, tf_mode=TotalFloatMode.finish))
    r_str = run_cpm(_model(acts, rels, data_date=dd, tf_mode=TotalFloatMode.start))
    r_min = run_cpm(_model(acts, rels, data_date=dd, tf_mode=TotalFloatMode.smallest))
    assert r_fin.total_float_wd["A"] == 4
    assert r_str.total_float_wd["A"] == 8
    assert r_min.total_float_wd["A"] == 4
    assert (
        r_fin.total_float_wd
        == solve_reference_cpm(
            _model(acts, rels, data_date=dd, tf_mode=TotalFloatMode.finish)
        ).total_float_wd
    )
    assert (
        r_str.total_float_wd
        == solve_reference_cpm(
            _model(acts, rels, data_date=dd, tf_mode=TotalFloatMode.start)
        ).total_float_wd
    )


def test_nothing_before_data_date() -> None:
    dd = date(2026, 11, 16)
    acts = [_act("A", 3), _act("FIN", 0, atype="finish_milestone")]
    res = run_cpm(_model(acts, [_rel("A", "FIN")], data_date=dd))
    assert res.es["A"] >= dd
    assert res.ef["A"] >= dd


def test_cycle_detected() -> None:
    acts = [_act("A", 2), _act("B", 2)]
    m = _model(acts, [_rel("A", "B"), _rel("B", "A")], finish_ref="B")
    with pytest.raises(ValueError, match="cycle"):
        run_cpm(m)


def test_doc2_example_network() -> None:
    """DOC2 example: data_date 2026-11-16, A-4120 SET late start 2027-09-20, total float 9 wd."""
    cal = default_calendar()
    dd = date(2026, 11, 16)
    # Set up procurement chain to A-4120 (SET) and main construction path driving FIN
    # From 2026-11-16 (Mon) to 2027-09-20 (Mon) is 220 working days.
    # Let MAIN-CIVIL take 220 wd (with SET=10 wd -> SET LS = day 220 = 2027-09-20).
    # Procurement chain to DELIVER finishes 2027-09-07 (day 211), giving 9 wd float before SET!
    acts = [
        _act("MAIN-CIVIL", 220),
        _act("PROC-GEN", 211),  # EF = 2027-09-07
        _act("A-4120", 10),  # SET generators: ES = 2027-09-07, LS = 2027-09-20, TF = 9 wd
        _act("FIN", 0, atype="finish_milestone"),
    ]
    rels = [
        _rel("MAIN-CIVIL", "FIN"),
        _rel("PROC-GEN", "A-4120"),
        _rel("A-4120", "FIN"),
    ]
    # Wait: MAIN-CIVIL=220 + 0 -> FIN at 220? Wait: SET=10 needs FIN at 230 so LS(A-4120)=220!
    acts[0] = _act("MAIN-CIVIL", 230)
    m = _model(acts, rels, data_date=dd)
    res = run_cpm(m)
    ref = solve_reference_cpm(m)
    assert res.ls["A-4120"] == date(2027, 9, 20)
    assert res.total_float_wd["A-4120"] == 9
    assert res.ef["PROC-GEN"] == date(2027, 9, 7)
    assert res.ls == ref.ls
    assert res.total_float_wd == ref.total_float_wd
    assert add_workdays(cal, date(2027, 9, 7), 9) == date(2027, 9, 20)


def test_whatif_preserves_source_and_zero_delay_matches_base() -> None:
    dd = date(2026, 11, 16)
    acts = [_act("DEL", 5), _act("SET", 5), _act("FIN", 0, atype="finish_milestone")]
    m = _model(acts, [_rel("DEL", "SET"), _rel("SET", "FIN")], data_date=dd)
    base = run_cpm(m)
    zero_ov = delay_override("DEL", base.ef["DEL"])
    m_copy = apply_overrides(m, [zero_ov])
    assert m_copy is not m
    assert m.activities["DEL"].constraint_type == ConstraintType.AS_SOON_AS_POSSIBLE
    zero_res = run_cpm(m, overrides=[zero_ov])
    assert finish_effect(default_calendar(), base, zero_res) == 0


@given(
    d1=st.integers(min_value=1, max_value=20),
    d2=st.integers(min_value=1, max_value=20),
    d3=st.integers(min_value=1, max_value=20),
    delay=st.integers(min_value=0, max_value=15),
)
@settings(max_examples=40, deadline=None)
def test_cpm_and_whatif_properties(d1: int, d2: int, d3: int, delay: int) -> None:
    dd = date(2026, 11, 16)
    acts = [
        _act("A", d1),
        _act("B", d2),
        _act("C", d3),
        _act("FIN", 0, atype="finish_milestone"),
    ]
    rels = [_rel("A", "C"), _rel("B", "C"), _rel("C", "FIN")]
    m = _model(acts, rels, data_date=dd)
    base = run_cpm(m)
    ref = solve_reference_cpm(m)
    assert base.finish_date == ref.finish_date
    assert all(tf >= 0 for tf in base.total_float_wd.values())

    cal = default_calendar()
    target_ef = add_workdays(cal, base.ef["A"], delay)
    ov = Override("finish_no_earlier_than", "A", None, None, target_ef, "what_if:test")
    changed = run_cpm(m, overrides=[ov])
    shift = finish_effect(cal, base, changed)
    assert changed.finish_date >= base.finish_date
    assert 0 <= shift <= delay
