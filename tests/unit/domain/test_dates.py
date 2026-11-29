from __future__ import annotations

from datetime import date

import pytest
from hypothesis import given
from hypothesis import strategies as st

from amber.core.domain import WorkCalendar, parse_date

CAL = WorkCalendar.from_id("US-GA")


def test_from_id_variants() -> None:
    assert WorkCalendar.from_id("US").id == "US"
    assert WorkCalendar.from_id("US-GA").id == "US-GA"
    for bad in ["", "FR", "US-ZZ", "us_ga", "US-"]:
        with pytest.raises(ValueError, match="unknown calendar id"):
            WorkCalendar.from_id(bad)


@pytest.mark.parametrize(
    "d",
    [
        date(2026, 1, 1),
        date(2026, 1, 19),
        date(2026, 2, 16),
        date(2026, 5, 25),
        date(2026, 6, 19),
        date(2026, 7, 3),  # July 4 is a Saturday: observed Friday
        date(2026, 9, 7),
        date(2026, 10, 12),
        date(2026, 11, 11),
        date(2026, 11, 26),
        date(2026, 12, 25),
        date(2021, 12, 31),  # Jan 1 2022 is a Saturday: observed previous Friday
        date(2027, 7, 5),  # July 4 2027 is a Sunday: observed Monday
    ],
)
def test_federal_holidays_not_working(d: date) -> None:
    assert not CAL.is_working_day(d)


def test_regular_days() -> None:
    assert CAL.is_working_day(date(2026, 3, 4))
    assert not CAL.is_working_day(date(2026, 3, 7))
    assert not CAL.is_working_day(date(2026, 3, 8))
    assert CAL.is_working_day(date(2026, 7, 4)) is False


def test_add_working_days_skips_weekend_and_holiday() -> None:
    assert CAL.add_working_days(date(2026, 7, 2), 1) == date(2026, 7, 6)
    assert CAL.add_working_days(date(2026, 3, 4), 5) == date(2026, 3, 11)
    assert CAL.add_working_days(date(2026, 3, 4), 0) == date(2026, 3, 4)
    assert CAL.add_working_days(date(2026, 7, 6), -1) == date(2026, 7, 2)


def test_working_days_between() -> None:
    assert CAL.working_days_between(date(2026, 3, 4), date(2026, 3, 11)) == 5
    assert CAL.working_days_between(date(2026, 3, 11), date(2026, 3, 4)) == -5
    assert CAL.working_days_between(date(2026, 3, 4), date(2026, 3, 4)) == 0


@given(st.dates(min_value=date(2020, 1, 1), max_value=date(2030, 12, 31)), st.integers(0, 200))
def test_add_then_between_round_trips(start: date, n: int) -> None:
    end = CAL.add_working_days(start, n)
    assert CAL.working_days_between(start, end) == n


def test_parse_date_ambiguous_without_label() -> None:
    p = parse_date("03/04/2026", "unknown", None)
    assert p.ambiguity is True
    assert p.value == date(2026, 3, 4)
    assert p.normalised == "2026-03-04"


def test_parse_date_label_forces_us() -> None:
    p = parse_date("03/04/2026", "unknown", "MM/DD/YYYY")
    assert (p.value, p.ambiguity) == (date(2026, 3, 4), False)
    p = parse_date("03/04/2026", "us", "DD/MM/YYYY")
    assert (p.value, p.ambiguity) == (date(2026, 4, 3), False)


def test_parse_date_locale_hint_picks_order_but_stays_ambiguous() -> None:
    assert parse_date("03/04/2026", "eu", None).value == date(2026, 4, 3)
    assert parse_date("03/04/2026", "eu", None).ambiguity is True


def test_parse_date_unambiguous_forms() -> None:
    for raw in ["2026-03-04", "13/03/2026", "March 4, 2026", "4 Mar 2026", "03/03/2026"]:
        p = parse_date(raw, "unknown", None)
        assert p.ambiguity is False, raw
    assert parse_date("13/03/2026", "us", None).value == date(2026, 3, 13)
    assert parse_date("03/13/2026", "eu", None).value == date(2026, 3, 13)


@pytest.mark.parametrize("raw", ["", "  ", "not a date", "02/30/2026", "March 2026", "2026-13-01"])
def test_parse_date_unparseable(raw: str) -> None:
    p = parse_date(raw, "us", None)
    assert p.value is None
    assert p.normalised == ""
