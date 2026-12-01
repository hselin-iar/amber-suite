from __future__ import annotations

from amber.core.contract import shared_types
from amber.core.domain import EVENT_ORDER, MilestoneEvent, pair_is_ordered


def test_events_are_the_contract_objects() -> None:
    assert EVENT_ORDER is shared_types.EVENT_ORDER
    assert pair_is_ordered("RFQ_ISSUED", "ACCEPTED")
    assert not pair_is_ordered("ACCEPTED", "RFQ_ISSUED")
    event: MilestoneEvent = "PO_PLACED"
    assert event in EVENT_ORDER
