"""Compute ages using the caller's explicit assessment date."""

from collections.abc import Iterable
from datetime import date, timedelta


def source_age_days(retrieved: date, today: date) -> int:
    if retrieved > today:
        raise ValueError("Source is newer than the assessment date")
    return (today - retrieved).days


def valid_until(rows: Iterable[tuple[date, int]]) -> date | None:
    return min((retrieved + timedelta(days=days) for retrieved, days in rows), default=None)


def is_stale(age_days: int, months: int) -> bool:
    return age_days > months * 30
