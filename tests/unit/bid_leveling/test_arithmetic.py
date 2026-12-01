"""Step 3 tests: arithmetic checks, tolerance, FX conversion by code, and version diffs."""

from __future__ import annotations

from decimal import Decimal

import pytest

from amber.specialists.bid_leveling.domain.arithmetic import (
    check_arith,
    convert_currency,
    version_diff,
)


def test_check_arith_tolerance_and_missing_total() -> None:
    ok_res = check_arith(
        Decimal("1000.00"),
        [Decimal("600.00"), Decimal("400.50")],
        tol_pct=Decimal("0.005"),
        tol_abs=Decimal("1"),
    )
    assert ok_res.ok is True
    assert ok_res.difference == Decimal("0.50")
    assert ok_res.tolerance == Decimal("5.0000")

    bad_res = check_arith(
        Decimal("1000.00"),
        [Decimal("600.00"), Decimal("380.00")],
        tol_pct=Decimal("0.005"),
        tol_abs=Decimal("1"),
    )
    assert bad_res.ok is False
    assert bad_res.variant == "total_vs_lines"

    missing_res = check_arith(
        None,
        [Decimal("500.00")],
        tol_pct=Decimal("0.005"),
        tol_abs=Decimal("1"),
    )
    assert missing_res.ok is False
    assert missing_res.variant == "total_vs_lines"


def test_two_versions_not_resolved_by_date() -> None:
    diff = version_diff(Decimal("100000"), Decimal("105000"), "DOC-V1", "DOC-V2")
    assert diff.ok is False
    assert diff.variant == "two_versions"
    assert diff.difference == Decimal("5000")


def test_fx_conversion_by_code() -> None:
    converted = convert_currency(Decimal("1000.00"), "EUR", "USD", Decimal("1.10"))
    assert converted == Decimal("1100.00")
    assert convert_currency(Decimal("500.00"), "USD", "USD", None) == Decimal("500.00")
    with pytest.raises(ValueError, match="FX"):
        convert_currency(Decimal("500.00"), "EUR", "USD", None)
