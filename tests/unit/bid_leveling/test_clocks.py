"""Step 3 tests: clock phrase mapping via BID_CLOCK_PHRASE_TO_CLOCK_START (D9, D10, X27)."""

from __future__ import annotations

from amber.specialists.bid_leveling.domain.clocks import clock_end_kind, to_clock_start


def test_aro_and_all_bid_clock_phrases() -> None:
    assert to_clock_start("ARO") == "PO_PLACED"
    assert to_clock_start("after_approved_drawings") == "SUBMITTAL_APPROVED"
    assert to_clock_start("after_release") == "RELEASED_TO_PRODUCTION"
    assert to_clock_start("unspecified") == "UNKNOWN"


def test_clock_end_kind() -> None:
    assert clock_end_kind("ex_works_ship") == "SHIPPED"
    assert clock_end_kind("delivered") == "DELIVERED_TO_SITE"
    assert clock_end_kind("other") == "UNKNOWN"
