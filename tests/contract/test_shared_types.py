"""L-2 shared types; EVENT_ORDER (CR-DOC3-schedule_risk-02)."""

from __future__ import annotations

from typing import get_args

import pytest
from pydantic import ValidationError

from amber.core.contract.shared_types import (
    BID_CLOCK_PHRASE_TO_CLOCK_START,
    EVENT_ORDER,
    BidClockPhrase,
    MilestoneEvent,
    Region,
    pair_is_ordered,
)


def test_event_order_holds_every_milestone_event_exactly_once() -> None:
    assert sorted(EVENT_ORDER) == sorted(get_args(MilestoneEvent))
    assert len(EVENT_ORDER) == len(set(EVENT_ORDER))


def test_pair_is_ordered() -> None:
    assert pair_is_ordered("PO_PLACED", "DELIVERED_TO_SITE")
    assert not pair_is_ordered("DELIVERED_TO_SITE", "PO_PLACED")
    assert not pair_is_ordered("SHIPPED", "SHIPPED")


def test_bid_clock_phrase_table_covers_every_phrase() -> None:
    assert set(BID_CLOCK_PHRASE_TO_CLOCK_START) == set(get_args(BidClockPhrase))


def test_region_needs_postal_code_or_subdivision() -> None:
    assert Region(iso_3166_2="US-VA", country="US").country == "US"
    assert Region(postal_code="20147", country="US").postal_code == "20147"
    with pytest.raises(ValidationError):
        Region(country="US")
    with pytest.raises(ValidationError):
        Region(iso_3166_2="Virginia", country="US")


def test_strict_inputs_reject_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        Region.model_validate({"postal_code": "1", "country": "US", "city": "Ashburn"})
