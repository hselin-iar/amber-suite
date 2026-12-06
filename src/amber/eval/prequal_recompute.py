"""Independent pre-qualification formula recomputation (DOC3-PQ §P.10, DOC4 C10).

Re-implements TRIR, DART, weighted EMR, and financial ratios from raw key inputs without
importing `amber.specialists.prequal`.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

__all__ = [
    "dart_rate",
    "debt_to_equity",
    "trir_rate",
    "weighted_emr",
    "working_capital_ratio",
]

_OSHA_BASE = Decimal("200000")


def _positive(value: Decimal | int | str, label: str) -> Decimal:
    dec = Decimal(str(value))
    if dec <= 0:
        raise ValueError(f"{label} must be positive")
    return dec


def _non_negative(value: Decimal | int | str, label: str) -> Decimal:
    dec = Decimal(str(value))
    if dec < 0:
        raise ValueError(f"{label} cannot be negative")
    return dec


def trir_rate(recordable_cases: Decimal | int | str, hours_worked: Decimal | int | str) -> Decimal:
    """Compute OSHA Total Recordable Incident Rate: `(cases * 200_000) / hours`."""
    cases = _non_negative(recordable_cases, "recordable_cases")
    hours = _positive(hours_worked, "hours_worked")
    return (cases * _OSHA_BASE) / hours


def dart_rate(dart_cases: Decimal | int | str, hours_worked: Decimal | int | str) -> Decimal:
    """Compute OSHA DART Rate: `(dart_cases * 200_000) / hours`."""
    cases = _non_negative(dart_cases, "dart_cases")
    hours = _positive(hours_worked, "hours_worked")
    return (cases * _OSHA_BASE) / hours


def weighted_emr(
    values: Sequence[tuple[Decimal | str, Decimal | str]] | Sequence[Decimal | str],
) -> Decimal:
    """Compute equal-weighted or explicitly weighted average EMR across available years."""
    if not values:
        raise ValueError("weighted_emr requires at least one EMR value")
    first = values[0]
    if isinstance(first, tuple):
        num = Decimal(0)
        den = Decimal(0)
        for item in values:
            assert isinstance(item, tuple)
            val = Decimal(str(item[0]))
            weight = Decimal(str(item[1]))
            num += val * weight
            den += weight
        if den <= 0:
            raise ValueError("total weight must be positive")
        return num / den
    decs = [Decimal(str(v)) for v in values]  # type: ignore[arg-type]
    return sum(decs, Decimal(0)) / Decimal(len(decs))


def working_capital_ratio(
    current_assets: Decimal | int | str,
    current_liabilities: Decimal | int | str,
) -> Decimal:
    """Compute Current Ratio = `current_assets / current_liabilities`."""
    assets = _non_negative(current_assets, "current_assets")
    liabilities = _positive(current_liabilities, "current_liabilities")
    return assets / liabilities


def debt_to_equity(
    total_liabilities: Decimal | int | str,
    equity: Decimal | int | str,
) -> Decimal:
    """Compute Debt-to-Equity ratio = `total_liabilities / equity`."""
    liabilities = _non_negative(total_liabilities, "total_liabilities")
    eq = _positive(equity, "equity")
    return liabilities / eq
