"""Unit and calendar conversions for lead-time durations."""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from typing import Literal, Protocol

from holidays import country_holidays
from holidays.holiday_base import HolidayBase

from amber.core.contract.tasks.lead_time import Calendar, QuoteUnit

MONTH_DAYS_DEFAULT = Decimal("30.44")


class WorkingDayCalendar(Protocol):
    def is_working_day(self, day: date) -> bool: ...
    def add_working_days(self, start: date, count: int) -> date: ...
    def calendar_days_per_working_day(self, year_span: int = 3) -> Decimal: ...


@dataclass(frozen=True)
class WorkCalendar:
    holidays: HolidayBase
    reference_year: int

    @classmethod
    def from_id(cls, calendar_id: str, *, reference_year: int) -> "WorkCalendar":
        country, _, subdivision = calendar_id.upper().partition("-")
        return cls(country_holidays(country, subdiv=subdivision or None), reference_year)

    def is_working_day(self, day: date) -> bool:
        return self.holidays.is_working_day(day)

    def add_working_days(self, start: date, count: int) -> date:
        if count == 0:
            return start
        return self.holidays.get_nth_working_day(start, count)

    def calendar_days_per_working_day(self, year_span: int = 3) -> Decimal:
        if year_span <= 0:
            raise ValueError("Calendar year span must be positive")
        start = date(self.reference_year, 1, 1)
        stop = date(self.reference_year + year_span, 1, 1)
        days = (stop - start).days
        working = sum(self.is_working_day(start + timedelta(days=offset)) for offset in range(days))
        return Decimal(days) / working


class CalendarRequired(ValueError):
    """A working-day calendar is required for this conversion."""


def to_days(value: Decimal, unit: QuoteUnit, *, months_to_days: Decimal) -> Decimal:
    return value * {"days": Decimal(1), "weeks": Decimal(7), "months": months_to_days}[unit]


def working_to_calendar(
    n_working: Decimal, cal: WorkingDayCalendar, anchor: date | None
) -> Decimal:
    if anchor is None:
        return n_working * cal.calendar_days_per_working_day()
    whole = int(n_working)
    end = cal.add_working_days(anchor, whole)
    elapsed = Decimal((end - anchor).days)
    fraction = n_working - whole
    if not fraction:
        return elapsed
    next_day = cal.add_working_days(end, 1)
    return elapsed + fraction * (next_day - end).days


def calendar_to_working(
    n_calendar: Decimal, cal: WorkingDayCalendar, anchor: date | None
) -> Decimal:
    if anchor is None:
        return n_calendar / cal.calendar_days_per_working_day()
    whole = int(n_calendar)
    working = sum(cal.is_working_day(anchor + timedelta(days=i)) for i in range(1, whole + 1))
    next_day = anchor + timedelta(days=whole + 1)
    return Decimal(working) + (n_calendar - whole if cal.is_working_day(next_day) else 0)


def to_target_calendar(
    days: Decimal,
    day_type: Literal["calendar", "working"],
    target: Calendar,
    cal: WorkingDayCalendar | None,
    anchor: date | None,
) -> Decimal:
    if cal is None and (day_type == "working" or target == "WORKING_DAYS"):
        raise CalendarRequired("calendar_id is required for working days")
    if (day_type == "working") == (target == "WORKING_DAYS"):
        return days
    assert cal is not None
    if day_type == "working":
        return working_to_calendar(days, cal, anchor)
    return calendar_to_working(days, cal, anchor)


def round_days(x: Decimal, *, kind: Literal["p10", "p50", "p80", "p90", "stage"]) -> int:
    return int(
        x.to_integral_value(rounding=ROUND_CEILING if kind in {"p80", "p90"} else ROUND_HALF_UP)
    )


def days_to_weeks(d: int) -> Decimal:
    return (Decimal(d) / 7).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
