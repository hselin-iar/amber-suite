"""Step 3 tests: price screens PS-WB-ABS, PS-WB-REL, PS-LINE-LOW/HIGH, PS-UNBAL (D5, X16)."""

from __future__ import annotations

from decimal import Decimal

from amber.specialists.bid_leveling.domain.screens import (
    ps_line_high,
    ps_line_low,
    ps_unbal,
    ps_wb_abs,
    ps_wb_rel,
)


def test_wb_abs_and_rel_ddof1() -> None:
    fired = ps_wb_abs(Decimal("75000"), Decimal("100000"), Decimal("0.20"))
    assert fired.fired is True
    assert ps_wb_abs(Decimal("90000"), Decimal("100000"), Decimal("0.20")).fired is False
    assert ps_wb_abs(Decimal("90000"), None, Decimal("0.20")).skipped is True

    # n < 5 suppressed; n >= 5 computes ddof=1 sample SD
    assert (
        ps_wb_rel(
            [Decimal("100"), Decimal("100"), Decimal("100"), Decimal("50")],
            3,
            Decimal("1.0"),
            min_n=5,
        ).skipped
        is True
    )
    lows = [Decimal("100"), Decimal("102"), Decimal("98"), Decimal("101"), Decimal("60")]
    rel = ps_wb_rel(lows, 4, Decimal("1.0"), min_n=5)
    assert rel.fired is True


def test_line_screens_and_suppression_under_n3() -> None:
    assert (
        ps_line_low(
            Decimal("20"), [Decimal("100"), Decimal("100")], Decimal("0.30"), min_n=3
        ).skipped
        is True
    )
    low = ps_line_low(
        Decimal("20"), [Decimal("100"), Decimal("100"), Decimal("100")], Decimal("0.30"), min_n=3
    )
    assert low.fired is True
    high = ps_line_high(
        Decimal("250"), [Decimal("100"), Decimal("100"), Decimal("100")], Decimal("2.0"), min_n=3
    )
    assert high.fired is True
    assert ps_unbal(front_loaded_high=True, startup_low=True).fired is True
