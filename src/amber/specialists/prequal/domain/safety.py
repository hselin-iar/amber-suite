"""Calculate OSHA rates using reported case counts and hours."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from itertools import pairwise
from typing import Literal

type Trend = Literal["rising", "flat", "falling", "insufficient"]


@dataclass(frozen=True)
class SafetyYearInput:
    year: int
    hours: Decimal | None
    deaths_G: int
    dafw_cases_H: int
    djtr_cases_I: int
    other_cases_J: int


@dataclass(frozen=True)
class SafetyRates:
    trir_by_year: Mapping[int, Decimal]
    dart_by_year: Mapping[int, Decimal]
    trir_3yr: Decimal | None
    dart_3yr: Decimal | None
    trend: Trend
    years_used: tuple[int, ...]
    missing_hours_years: tuple[int, ...]


def trend_direction(rates_by_year: Mapping[int, Decimal], min_years: int) -> Trend:
    if min_years < 2:
        raise ValueError("A trend needs at least two years")
    recent = sorted(rates_by_year)[-min_years:]
    if len(recent) < min_years or any(b - a != 1 for a, b in pairwise(recent)):
        return "insufficient"
    changes = [rates_by_year[b] - rates_by_year[a] for a, b in pairwise(recent)]
    if all(change > 0 for change in changes):
        return "rising"
    if all(change < 0 for change in changes):
        return "falling"
    return "flat"


def _rate(cases: int, hours: Decimal) -> Decimal:
    return (Decimal(cases) * 200000 / hours).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def compute_safety_rates(years: Sequence[SafetyYearInput]) -> SafetyRates:
    if len({year.year for year in years}) != len(years):
        raise ValueError("Safety records must have unique years")
    latest = sorted(years, key=lambda record: record.year)[-3:]
    trir: dict[int, Decimal] = {}
    dart: dict[int, Decimal] = {}
    missing: list[int] = []
    trir_cases = dart_cases = 0
    hours = Decimal(0)
    for year in latest:
        if year.hours is None or year.hours == 0:
            missing.append(year.year)
            continue
        counts = (year.deaths_G, year.dafw_cases_H, year.djtr_cases_I, year.other_cases_J)
        if year.hours < 0 or min(counts) < 0:
            raise ValueError("Safety case counts and hours cannot be negative")
        dart_count = year.dafw_cases_H + year.djtr_cases_I
        trir[year.year] = _rate(sum(counts), year.hours)
        dart[year.year] = _rate(dart_count, year.hours)
        trir_cases += sum(counts)
        dart_cases += dart_count
        hours += year.hours
    return SafetyRates(
        trir,
        dart,
        _rate(trir_cases, hours) if hours else None,
        _rate(dart_cases, hours) if hours else None,
        trend_direction(trir, 3),
        tuple(trir),
        tuple(missing),
    )
