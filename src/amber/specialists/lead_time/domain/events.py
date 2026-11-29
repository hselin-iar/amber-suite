"""Chronological milestone segments used by clock normalization."""

import itertools
from collections.abc import Mapping

from amber.core.contract import EVENT_ORDER, MilestoneEvent
from amber.core.contract.tasks.lead_time import StageCode

type Segment = tuple[MilestoneEvent, MilestoneEvent]

SEGMENT_STAGE: Mapping[Segment, StageCode | None] = {
    ("RFQ_ISSUED", "QUOTE_RECEIVED"): None,
    ("QUOTE_RECEIVED", "PO_PLACED"): None,
    ("PO_PLACED", "SUBMITTAL_APPROVED"): "APPROVAL",
    ("SUBMITTAL_APPROVED", "RELEASED_TO_PRODUCTION"): "RELEASE",
    ("RELEASED_TO_PRODUCTION", "READY_TO_SHIP"): "FABRICATION",
    ("READY_TO_SHIP", "SHIPPED"): "DELIVERY",
    ("SHIPPED", "DELIVERED_TO_SITE"): "SHIPPING",
    ("DELIVERED_TO_SITE", "ACCEPTED"): "ACCEPTANCE",
}


def event_index(event: MilestoneEvent) -> int:
    return EVENT_ORDER.index(event)


def segments_between(a: MilestoneEvent, b: MilestoneEvent) -> list[Segment]:
    events = EVENT_ORDER[event_index(a) : event_index(b) + 1]
    return list(itertools.pairwise(events))
