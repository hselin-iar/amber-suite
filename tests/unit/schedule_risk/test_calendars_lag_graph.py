"""Step 3 tests: calendars, lag conversion, and graph cycle/orphan checks."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from amber.core.contract.tasks.schedule_risk import ConstraintType, LagCalendar
from amber.specialists.schedule_risk.domain.calendars import (
    add_workdays,
    default_calendar,
    is_working_day,
    to_ordinal_index,
    workdays_between,
)
from amber.specialists.schedule_risk.domain.graph import find_cycles, orphan_activities
from amber.specialists.schedule_risk.domain.lag import lag_to_working_days
from amber.specialists.schedule_risk.models import Activity, Relationship, RowRef, WorkCalendar


def _row(key: str) -> RowRef:
    return RowRef(table="TASK", row_key=key, ordinal=1, field_cols={"code": 1})


def test_add_workdays_zero_and_signed() -> None:
    cal = default_calendar()
    # 2026-11-16 is Monday
    assert add_workdays(cal, date(2026, 11, 16), 0) == date(2026, 11, 16)
    # 2026-11-14 is Saturday -> n=0 snaps to Monday 2026-11-16
    assert add_workdays(cal, date(2026, 11, 14), 0) == date(2026, 11, 16)
    assert add_workdays(cal, date(2026, 11, 16), 5) == date(2026, 11, 23)
    assert add_workdays(cal, date(2026, 11, 23), -5) == date(2026, 11, 16)
    # DOC2 example dates: 2027-09-07 (Tue) + 9 wd = 2027-09-20 (Mon)
    assert add_workdays(cal, date(2027, 9, 7), 9) == date(2027, 9, 20)


def test_workdays_between_signed() -> None:
    cal = default_calendar()
    assert workdays_between(cal, date(2026, 11, 16), date(2026, 11, 16)) == 0
    assert workdays_between(cal, date(2027, 9, 7), date(2027, 9, 20)) == 9
    assert workdays_between(cal, date(2027, 9, 20), date(2027, 9, 7)) == -9
    assert workdays_between(cal, date(2027, 9, 20), date(2027, 10, 8)) == 14


def test_holiday_exceptions() -> None:
    cal = WorkCalendar(
        calendar_id="CAL-US",
        name="5-day with Thanksgiving",
        work_weekdays=frozenset({0, 1, 2, 3, 4}),
        hours_per_day=Decimal("8"),
        exceptions={date(2026, 11, 26): False, date(2026, 11, 28): True},
        is_default=True,
    )
    assert not is_working_day(cal, date(2026, 11, 26))
    assert is_working_day(cal, date(2026, 11, 28))
    # Wed Nov 25 + 1 wd skips Thu Nov 26 (holiday) -> Fri Nov 27
    assert add_workdays(cal, date(2026, 11, 25), 1) == date(2026, 11, 27)
    # Fri Nov 27 + 1 wd -> Sat Nov 28 (working exception)
    assert add_workdays(cal, date(2026, 11, 27), 1) == date(2026, 11, 28)


def test_ordinal_index_matches_add_workdays() -> None:
    cal = WorkCalendar(
        calendar_id="CAL-1",
        name="Standard",
        work_weekdays=frozenset({0, 1, 2, 3, 4}),
        hours_per_day=Decimal("8"),
        exceptions={date(2026, 11, 26): False},
        is_default=True,
    )
    start = date(2026, 11, 16)
    end = date(2026, 12, 15)
    idx = to_ordinal_index(cal, start, end)
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        assert int(idx[offset]) == workdays_between(cal, start, day)


def test_xer_hours_to_wd() -> None:
    cal = default_calendar()
    wd, is_pct = lag_to_working_days(
        Decimal("24"), "hours", LagCalendar.project_default, cal, cal, cal
    )
    assert wd == Decimal("3")
    assert is_pct is False


def test_mspdi_tenths_minute_to_wd() -> None:
    cal = default_calendar()
    # 8 hours = 480 minutes = 4800 tenths of minute -> 16 hours = 9600 tenths -> 2 wd
    wd, is_pct = lag_to_working_days(
        Decimal("9600"), "tenths_of_minute", LagCalendar.project_default, cal, cal, cal
    )
    assert wd == Decimal("2")
    assert is_pct is False


def test_elapsed_lag_24h() -> None:
    cal_8h = default_calendar()
    wd, _ = lag_to_working_days(
        Decimal("48"),
        "hours",
        LagCalendar.twenty_four_hour,
        cal_8h,
        cal_8h,
        cal_8h,
    )
    assert wd == Decimal("2")


def test_percent_lag_flag() -> None:
    cal = default_calendar()
    wd, is_pct = lag_to_working_days(
        Decimal("25"),
        "percent",
        LagCalendar.project_default,
        cal,
        cal,
        cal,
        pred_duration_wd=Decimal("20"),
    )
    assert wd == Decimal("5")
    assert is_pct is True


def test_lag_calendar_modes() -> None:
    pred_cal = WorkCalendar(
        calendar_id="C-PRED",
        name="10h",
        work_weekdays=frozenset({0, 1, 2, 3}),
        hours_per_day=Decimal("10"),
        exceptions={},
        is_default=False,
    )
    succ_cal = WorkCalendar(
        calendar_id="C-SUCC",
        name="8h",
        work_weekdays=frozenset({0, 1, 2, 3, 4}),
        hours_per_day=Decimal("8"),
        exceptions={},
        is_default=False,
    )
    proj_cal = default_calendar()
    wd_pred, _ = lag_to_working_days(
        Decimal("20"), "hours", LagCalendar.predecessor, pred_cal, succ_cal, proj_cal
    )
    wd_succ, _ = lag_to_working_days(
        Decimal("16"), "hours", LagCalendar.successor, pred_cal, succ_cal, proj_cal
    )
    assert wd_pred == Decimal("2")
    assert wd_succ == Decimal("2")
    bad = WorkCalendar(
        calendar_id="BAD",
        name="Zero",
        work_weekdays=frozenset({0}),
        hours_per_day=Decimal("0"),
        exceptions={},
        is_default=False,
    )
    with pytest.raises(ValueError, match="hours_per_day"):
        lag_to_working_days(Decimal("8"), "hours", LagCalendar.predecessor, bad, succ_cal, proj_cal)


def test_graph_cycles_and_orphans() -> None:
    rels = [
        Relationship("A", "B", "FS", Decimal("0"), "wd", Decimal("0"), False, False, _row("1")),
        Relationship("B", "C", "FS", Decimal("0"), "wd", Decimal("0"), False, False, _row("2")),
        Relationship("C", "A", "FS", Decimal("0"), "wd", Decimal("0"), False, False, _row("3")),
    ]
    cycles = find_cycles(rels)
    assert len(cycles) == 1
    assert set(cycles[0]) == {"A", "B", "C"}

    activities = {
        ref: Activity(
            activity_ref=ref,
            uid=ref,
            code=ref,
            name=ref,
            wbs_path="1",
            activity_type="task",
            calendar_id=None,
            original_duration_wd=Decimal("5"),
            remaining_duration_wd=Decimal("5"),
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
        for ref in ("A", "B", "ORPHAN")
    }
    no_succ_rels = [rels[0]]
    missing_pred, missing_succ = orphan_activities(activities, no_succ_rels)
    assert "ORPHAN" in missing_pred
    assert "A" in missing_pred
    assert "ORPHAN" in missing_succ
    assert "B" in missing_succ
