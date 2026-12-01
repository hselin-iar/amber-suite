"""Bid arithmetic checks, two-version comparison, and code-side FX conversion (BL-3, BL-16)."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from amber.specialists.bid_leveling.models import ArithResult

__all__ = ["check_arith", "convert_currency", "version_diff"]


def check_arith(
    stated_total: Decimal | None,
    line_amounts: Sequence[Decimal],
    *,
    tol_pct: Decimal,
    tol_abs: Decimal,
) -> ArithResult:
    """Compare stated bid total to lines sum within max(tol_pct * stated_total, tol_abs)."""
    lines_sum = sum(line_amounts, Decimal("0"))
    if stated_total is None:
        return ArithResult(
            ok=False,
            difference=None,
            tolerance=tol_abs,
            variant="total_vs_lines",
        )
    diff = abs(stated_total - lines_sum)
    tol = max(tol_pct * abs(stated_total), tol_abs)
    if diff <= tol:
        return ArithResult(ok=True, difference=diff, tolerance=tol, variant=None)
    return ArithResult(ok=False, difference=diff, tolerance=tol, variant="total_vs_lines")


def version_diff(
    amount_a: Decimal,
    amount_b: Decimal,
    doc_a: str,
    doc_b: str,
) -> ArithResult:
    """Report two distinct bid versions; never silently pick by file date (X5)."""
    del doc_a, doc_b
    return ArithResult(
        ok=False,
        difference=abs(amount_a - amount_b),
        tolerance=Decimal("0"),
        variant="two_versions",
    )


def convert_currency(
    amount: Decimal,
    from_currency: str,
    to_currency: str,
    fx_rate: Decimal | None,
) -> Decimal:
    """Convert amount using an evidenced code-side FX rate; refuses unbacked rates (BL-16, X15)."""
    if from_currency.upper() == to_currency.upper():
        return amount
    if fx_rate is None or fx_rate <= 0:
        raise ValueError(
            f"FX basis rate required to convert {from_currency} -> {to_currency} (BL-16)"
        )
    return amount * fx_rate
