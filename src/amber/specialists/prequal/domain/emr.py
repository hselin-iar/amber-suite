"""Aggregate experience modification rates by effective year."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from itertools import pairwise
from typing import Literal


@dataclass(frozen=True)
class EmrRecord:
    rating_effective_date: date
    emr: Decimal
    scope: Literal["interstate", "intrastate"]


@dataclass(frozen=True)
class EmrAverage:
    average: Decimal | None
    years_used: tuple[int, ...]
    consecutive: bool
    max_single: Decimal | None


def emr_average(records: Sequence[EmrRecord], years: int) -> EmrAverage:
    if years <= 0:
        raise ValueError("The requested year count must be positive")
    by_year: dict[int, EmrRecord] = {}
    for record in records:
        if record.emr < 0:
            raise ValueError("Experience modification rates cannot be negative")
        year = record.rating_effective_date.year
        existing = by_year.get(year)
        if existing is None or (record.scope == "interstate", record.rating_effective_date) > (
            existing.scope == "interstate",
            existing.rating_effective_date,
        ):
            by_year[year] = record
    used = tuple(sorted(by_year)[-years:])
    if not used:
        return EmrAverage(None, (), False, None)
    rates = [by_year[year].emr for year in used]
    return EmrAverage(
        sum(rates, Decimal(0)) / len(rates),
        used,
        len(used) == years and all(b - a == 1 for a, b in pairwise(used)),
        max(rates),
    )
