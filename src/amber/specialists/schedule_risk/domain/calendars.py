"""Calendar working-day arithmetic and ordinal lookup tables (DOC3 §P.3.2)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import numpy as np
import numpy.typing as npt

from amber.specialists.schedule_risk.models import WorkCalendar

__all__ = [
    "add_workdays",
    "default_calendar",
    "is_working_day",
    "to_ordinal_index",
    "twenty_four_hour_calendar",
    "workdays_between",
]


def default_calendar(calendar_id: str = "CAL-DEFAULT") -> WorkCalendar:
    """Standard 5-day Mon-Fri 8h/day calendar."""
    return WorkCalendar(
        calendar_id=calendar_id,
        name="Standard 5-Day",
        work_weekdays=frozenset({0, 1, 2, 3, 4}),
        hours_per_day=Decimal("8"),
        exceptions={},
        is_default=True,
    )


def twenty_four_hour_calendar(calendar_id: str = "CAL-24H") -> WorkCalendar:
    """7-day 24h/day elapsed calendar."""
    return WorkCalendar(
        calendar_id=calendar_id,
        name="24-Hour",
        work_weekdays=frozenset({0, 1, 2, 3, 4, 5, 6}),
        hours_per_day=Decimal("24"),
        exceptions={},
        is_default=False,
    )


def is_working_day(cal: WorkCalendar, d: date) -> bool:
    return cal.is_working(d)


def add_workdays(cal: WorkCalendar, d: date, n: int) -> date:
    """Move `n` working days on `cal`; `n=0` snaps forward if `d` is non-working."""
    return cal.add_workdays(d, n)


def workdays_between(cal: WorkCalendar, a: date, b: date) -> int:
    """Signed working-day count from `a` to `b` (0 when equal, positive when `b > a`)."""
    if a == b:
        return 0
    step = 1 if b > a else -1
    cur = a
    count = 0
    while cur != b:
        cur += timedelta(days=step)
        if cal.is_working(cur):
            count += step
    return count


def to_ordinal_index(cal: WorkCalendar, start: date, end: date) -> npt.NDArray[np.int32]:
    """Working-day index per calendar day over `[start, end]` inclusive."""
    if end < start:
        raise ValueError("end date must be >= start date")
    span = (end - start).days + 1
    out = np.zeros(span, dtype=np.int32)
    running = 0
    for offset in range(1, span):
        day = start + timedelta(days=offset)
        if cal.is_working(day):
            running += 1
        out[offset] = running
    return out
