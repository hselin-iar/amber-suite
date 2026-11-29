"""Deterministic quote and reference-class baselines."""

from collections.abc import Sequence
from decimal import Decimal
from statistics import median

from amber.specialists.lead_time.domain.units import round_days
from amber.specialists.lead_time.models import NormalizedRange


def b0_from_quote(normalized_quote_days: int | None) -> int | None:
    return normalized_quote_days


def b0c(included_rows: Sequence[NormalizedRange]) -> int | None:
    midpoints = [
        Decimal(row.low_days + row.high_days) / 2
        for row in included_rows
        if row.bridge_impossible is None
    ]
    return round_days(median(midpoints), kind="p50") if midpoints else None
