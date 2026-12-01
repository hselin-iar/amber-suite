"""Clock phrase to MilestoneEvent mapping via shared contract constant (D9, D10, X27)."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.shared_types import (
    BID_CLOCK_PHRASE_TO_CLOCK_START,
    BidClockPhrase,
    ClockStart,
)
from amber.core.contract.tasks.bid_leveling import ClockEnd

__all__ = ["clock_end_kind", "to_clock_start"]


def to_clock_start(phrase: BidClockPhrase) -> ClockStart:
    """Map BidClockPhrase to ClockStart using locked shared BID_CLOCK_PHRASE_TO_CLOCK_START."""
    return BID_CLOCK_PHRASE_TO_CLOCK_START[phrase]


def clock_end_kind(text_class: Literal["ex_works_ship", "delivered", "other"]) -> ClockEnd:
    """Map normalized delivery end class to ClockEnd."""
    if text_class == "ex_works_ship":
        return "SHIPPED"
    if text_class == "delivered":
        return "DELIVERED_TO_SITE"
    return "UNKNOWN"
