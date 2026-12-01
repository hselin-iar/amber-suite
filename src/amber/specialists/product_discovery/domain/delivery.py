"""Interpret observed delivery ranges without assuming a clock start."""

import re
from dataclasses import dataclass
from decimal import Decimal

from amber.core.contract.shared_types import (
    BID_CLOCK_PHRASE_TO_CLOCK_START,
    BidClockPhrase,
    ClockStart,
)

_RANGE = re.compile(
    r"\b(\d+(?:\.\d+)?)(?:\s*[-\u2013\u2014]\s*(\d+(?:\.\d+)?))?\s*(days?|weeks?|months?)\b"
    r"(?:\s+(ARO|after approved drawings|after release)\b)?",
    re.I,
)
_PHRASES: dict[str, BidClockPhrase] = {
    "aro": "ARO",
    "after approved drawings": "after_approved_drawings",
    "after release": "after_release",
}


@dataclass(frozen=True)
class DeliveryClaim:
    weeks_low: Decimal
    weeks_high: Decimal
    phrase: BidClockPhrase
    clock_start: ClockStart


def parse_weeks(text: str) -> DeliveryClaim | None:
    match = _RANGE.search(text)
    if match is None:
        return None
    low_text, high_text, unit_text, phrase_text = match.groups()
    low, high = Decimal(low_text), Decimal(high_text or low_text)
    if not 0 < low <= high:
        return None
    unit = unit_text.casefold().rstrip("s")
    if unit == "day":
        low, high = low / 7, high / 7
    elif unit == "month":
        factor = Decimal("4.345")
        low, high = low * factor, high * factor
    phrase = _PHRASES.get((phrase_text or "").casefold(), "unspecified")
    return DeliveryClaim(low, high, phrase, BID_CLOCK_PHRASE_TO_CLOCK_START[phrase])


def shorter_pct(
    maker: DeliveryClaim, basis_weeks: Decimal, basis_clock: ClockStart
) -> Decimal | None:
    if basis_weeks <= 0 or maker.clock_start != basis_clock or basis_clock == "UNKNOWN":
        return None
    midpoint = (maker.weeks_low + maker.weeks_high) / 2
    return (basis_weeks - midpoint) / basis_weeks * 100
