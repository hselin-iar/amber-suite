from datetime import date
from decimal import Decimal

import pytest

from amber.specialists.lead_time.domain.units import (
    CalendarRequired,
    WorkCalendar,
    calendar_to_working,
    to_target_calendar,
    working_to_calendar,
)


def test_working_to_calendar_exact_vs_ratio() -> None:
    calendar = WorkCalendar.from_id("US-GA", reference_year=2026)
    start = date(2026, 7, 2)
    # July 3 is the observed Independence Day holiday in 2026.
    assert calendar.add_working_days(start, 1) == date(2026, 7, 6)
    assert working_to_calendar(Decimal(1), calendar, start) == 4
    assert calendar_to_working(Decimal(4), calendar, start) == 1
    ratio = calendar.calendar_days_per_working_day()
    assert Decimal(1) < ratio < 2
    assert working_to_calendar(Decimal(2), calendar, None) == 2 * ratio


def test_calendar_required_pauses() -> None:
    with pytest.raises(CalendarRequired, match="calendar_id"):
        to_target_calendar(Decimal(2), "working", "WORKING_DAYS", None, None)
