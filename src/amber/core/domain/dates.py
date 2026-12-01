"""Date parsing and working-day calendars (DOC3-prequalification, DOC3-lead_time §P.5).

Calendars are weekends plus the eleven US federal holidays computed by rule, with the
observed-day shift (Saturday to Friday, Sunday to Monday). A US subdivision falls back to the
federal calendar.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import cache
from typing import Final, Literal

from dateutil import parser as _dateutil

__all__ = ["ParsedDate", "WorkCalendar", "parse_date"]

_US_SUBDIVISIONS: Final = frozenset(
    [
        *[
            "AL",
            "AK",
            "AZ",
            "AR",
            "CA",
            "CO",
            "CT",
            "DE",
            "FL",
            "GA",
            "HI",
            "ID",
            "IL",
            "IN",
            "IA",
            "KS",
            "KY",
            "LA",
            "ME",
            "MD",
            "MA",
            "MI",
            "MN",
            "MS",
            "MO",
            "MT",
            "NE",
            "NV",
        ],
        *[
            "NH",
            "NJ",
            "NM",
            "NY",
            "NC",
            "ND",
            "OH",
            "OK",
            "OR",
            "PA",
            "RI",
            "SC",
            "SD",
            "TN",
            "TX",
            "UT",
            "VT",
            "VA",
            "WA",
            "WV",
            "WI",
            "WY",
            "DC",
            "PR",
            "GU",
            "VI",
            "AS",
            "MP",
        ],
    ]
)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    last = nxt - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _observed(d: date) -> date:
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def _federal_holidays_nominal(year: int) -> list[date]:
    fixed = [date(year, 1, 1), date(year, 7, 4), date(year, 11, 11), date(year, 12, 25)]
    if year >= 2021:
        fixed.append(date(year, 6, 19))
    rule = [
        _nth_weekday(year, 2, 0, 3),
        _last_weekday(year, 5, 0),
        _nth_weekday(year, 9, 0, 1),
        _nth_weekday(year, 10, 0, 2),
        _nth_weekday(year, 11, 3, 4),
    ]
    if year >= 1986:
        rule.append(_nth_weekday(year, 1, 0, 3))
    return [*(_observed(d) for d in fixed), *rule]


@cache
def _observed_holidays(year: int) -> frozenset[date]:
    """Observed federal holidays that fall on a day of `year` (a Jan 1 Saturday lands on Dec 31)."""
    days: set[date] = set()
    for y in (year - 1, year, year + 1):
        days.update(d for d in _federal_holidays_nominal(y) if d.year == year)
    return frozenset(days)


@dataclass(frozen=True, slots=True)
class WorkCalendar:
    id: str

    @classmethod
    def from_id(cls, calendar_id: str) -> WorkCalendar:
        """`US` or `US-<state>`; any subdivision uses the federal holidays. Else ValueError."""
        country, _, sub = calendar_id.partition("-")
        if country != "US" or (sub and sub not in _US_SUBDIVISIONS):
            raise ValueError(f"unknown calendar id: {calendar_id!r}")
        if "-" in calendar_id and not sub:
            raise ValueError(f"unknown calendar id: {calendar_id!r}")
        return cls(calendar_id)

    def is_working_day(self, d: date) -> bool:
        return d.weekday() < 5 and d not in _observed_holidays(d.year)

    def add_working_days(self, start: date, n: int) -> date:
        """Move `n` working days from `start` (negative goes back); n == 0 returns `start`."""
        step = 1 if n >= 0 else -1
        current = start
        remaining = abs(n)
        while remaining:
            current += timedelta(days=step)
            if self.is_working_day(current):
                remaining -= 1
        return current

    def working_days_between(self, start: date, end: date) -> int:
        """Working days in (start, end]; negative when end < start.

        Inverse of add_working_days: add_working_days(start, n) == end gives n.
        """
        if end < start:
            return -self.working_days_between(end, start)
        count = 0
        current = start
        while current < end:
            current += timedelta(days=1)
            if self.is_working_day(current):
                count += 1
        return count


@dataclass(frozen=True, slots=True)
class ParsedDate:
    value: date | None
    normalised: str
    ambiguity: bool


_NUMERIC = re.compile(r"^(\d{1,4})[/.\-](\d{1,2})[/.\-](\d{1,4})$")
_UNPARSED = ParsedDate(None, "", False)


def _label_order(fmt: str | None) -> Literal["us", "eu"] | None:
    if fmt is None:
        return None
    up = fmt.upper()
    month, day = up.find("MM"), up.find("DD")
    if month < 0 or day < 0:
        return None
    return "us" if month < day else "eu"


def _make(year: int, month: int, day: int, ambiguity: bool) -> ParsedDate:
    try:
        value = date(year, month, day)
    except ValueError:
        return _UNPARSED
    return ParsedDate(value, value.isoformat(), ambiguity)


def _full_year(text: str) -> int:
    y = int(text)
    if len(text) > 2:
        return y
    return 2000 + y if y <= 68 else 1900 + y


def parse_date(
    raw: str,
    locale_hint: Literal["us", "iso", "eu", "unknown"],
    form_labels_format: str | None,
) -> ParsedDate:
    """Parse a date. A day/month pair that could be read either way is ambiguous unless a form
    label (e.g. `MM/DD/YYYY`) fixes the order. The locale hint only picks the best guess
    (unknown means US order). An unrecognised label is ignored.
    """
    text = raw.strip()
    if not text:
        return _UNPARSED
    m = _NUMERIC.match(text)
    if m:
        a, b, c = m.groups()
        if len(a) == 4:
            return _make(int(a), int(b), int(c), False)
        if len(c) == 4 or len(c) == 2:
            first, second, year = int(a), int(b), _full_year(c)
            labelled = _label_order(form_labels_format)
            guess = "eu" if locale_hint == "eu" else "us"
            order = labelled if labelled is not None else guess
            if first > 12 and second <= 12:
                order = "eu"
            elif second > 12 and first <= 12:
                order = "us"
            ambiguous = labelled is None and first <= 12 and second <= 12 and first != second
            month, day = (first, second) if order == "us" else (second, first)
            return _make(year, month, day, ambiguous)
        return _UNPARSED
    # Words (month names): parse twice with different defaults to prove every field was given.
    try:
        one = _dateutil.parse(text, default=datetime(2001, 1, 1))
        two = _dateutil.parse(text, default=datetime(2002, 2, 2))
    except (ValueError, OverflowError):
        return _UNPARSED
    if one != two:
        return _UNPARSED
    return _make(one.year, one.month, one.day, False)
