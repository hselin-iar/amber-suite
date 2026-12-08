"""Shared types (DOC3-overall §3.13 L-2; DOC2-overall §2.15 A). LOCKED."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Annotated, Final, Literal, get_args

from pydantic import Field, model_validator

from amber.core.contract.base import StrictModel

__all__ = [
    "BID_CLOCK_PHRASE_TO_CLOCK_START",
    "EVENT_ORDER",
    "BidClockPhrase",
    "ClockStart",
    "EquipmentClass",
    "MilestoneEvent",
    "Money",
    "Quantity",
    "RatingUnit",
    "Region",
    "pair_is_ordered",
]


RatingUnit = Annotated[str, Field(pattern=r"^[A-Za-z°%][A-Za-z0-9 _/.·°²³%-]{0,19}$")]
"""Any unit a size is quoted in (R12), held to the shape of a unit. Code converts only the
units it knows and never guesses a factor."""


class Region(StrictModel):
    """Every region field everywhere (§2.15 A). Free text is never accepted."""

    postal_code: str | None = None
    iso_3166_2: str | None = Field(default=None, pattern=r"^[A-Z]{2}-[A-Z0-9]{1,3}$")
    """e.g. "US-VA"."""
    country: str = Field(pattern=r"^[A-Z]{2}$")
    """ISO 3166-1 alpha-2."""

    @model_validator(mode="after")
    def _postal_or_subdivision(self) -> Region:
        if self.postal_code is None and self.iso_3166_2 is None:
            raise ValueError("Region needs postal_code or iso_3166_2")
        return self


EquipmentClass = Literal[
    "generator_diesel",
    "ups_static",
    "switchgear_lv",
    "switchboard",
    "switchgear_mv",
    "ats",
    "chiller",
    "crah",
    "transformer_dry",
    "other",
]


class Quantity(StrictModel):
    value: Decimal
    unit: str
    """pint-parsable unit string."""


class Money(StrictModel):
    amount: Decimal
    currency: str = "USD"
    basis: Literal["stated", "estimated", "unpriced"]


MilestoneEvent = Literal[
    "RFQ_ISSUED",
    "QUOTE_RECEIVED",
    "SUBMITTAL_APPROVED",
    "PO_PLACED",
    "RELEASED_TO_PRODUCTION",
    "READY_TO_SHIP",
    "SHIPPED",
    "DELIVERED_TO_SITE",
    "ACCEPTED",
]
"""= DOC2-lead_time §S.6. Declaration order is NOT chronological: use EVENT_ORDER."""

ClockStart = MilestoneEvent | Literal["UNKNOWN"]
"""§2.15 H item 1. UNKNOWN is evidence-only, never a request value."""

BidClockPhrase = Literal["ARO", "after_approved_drawings", "after_release", "unspecified"]

BID_CLOCK_PHRASE_TO_CLOCK_START: Final[Mapping[BidClockPhrase, ClockStart]] = {
    "ARO": "PO_PLACED",
    "after_approved_drawings": "SUBMITTAL_APPROVED",
    "after_release": "RELEASED_TO_PRODUCTION",
    "unspecified": "UNKNOWN",
}
"""CR-DOC3-lead_time-01."""

EVENT_ORDER: Final[tuple[MilestoneEvent, ...]] = (
    "RFQ_ISSUED",
    "QUOTE_RECEIVED",
    "PO_PLACED",
    "SUBMITTAL_APPROVED",
    "RELEASED_TO_PRODUCTION",
    "READY_TO_SHIP",
    "SHIPPED",
    "DELIVERED_TO_SITE",
    "ACCEPTED",
)
"""Chronological milestone order, the one ordering every specialist uses
(CR-DOC3-schedule_risk-02; source DOC3-lead_time_prediction §P.3.2). Holds every MilestoneEvent
exactly once."""

_RANK: Final = {event: i for i, event in enumerate(EVENT_ORDER)}
assert set(_RANK) == set(get_args(MilestoneEvent))
assert len(_RANK) == len(EVENT_ORDER)


def pair_is_ordered(start: MilestoneEvent, end: MilestoneEvent) -> bool:
    """True when `start` strictly precedes `end` in EVENT_ORDER (CR-DOC3-schedule_risk-02)."""
    return _RANK[start] < _RANK[end]
