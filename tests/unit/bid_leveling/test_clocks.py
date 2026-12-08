"""Step 3 tests: clock phrase mapping via BID_CLOCK_PHRASE_TO_CLOCK_START (D9, D10, X27)."""

from __future__ import annotations

import pytest

from amber.specialists.bid_leveling.domain.clocks import clock_end_kind, to_clock_start
from amber.specialists.bid_leveling.pipeline import (
    _detect_clock_phrase,  # pyright: ignore[reportPrivateUsage]
)


def test_aro_and_all_bid_clock_phrases() -> None:
    assert to_clock_start("ARO") == "PO_PLACED"
    assert to_clock_start("after_approved_drawings") == "SUBMITTAL_APPROVED"
    assert to_clock_start("after_release") == "RELEASED_TO_PRODUCTION"
    assert to_clock_start("unspecified") == "UNKNOWN"


def test_clock_end_kind() -> None:
    assert clock_end_kind("ex_works_ship") == "SHIPPED"
    assert clock_end_kind("delivered") == "DELIVERED_TO_SITE"
    assert clock_end_kind("other") == "UNKNOWN"


@pytest.mark.parametrize(
    ("line", "phrase"),
    [
        ("30 weeks after approved submittals.", "after_approved_drawings"),
        ("Ships 24 weeks after approved shop drawings", "after_approved_drawings"),
        ("20 weeks from drawing approval", "after_approved_drawings"),
        ("16 weeks after submittals are approved", "after_approved_drawings"),
        ("42 weeks ARO", "ARO"),
        ("around 12 weeks", "unspecified"),
    ],
)
def test_the_clock_start_is_read_however_it_is_worded(line: str, phrase: str) -> None:
    assert _detect_clock_phrase(line) == phrase
