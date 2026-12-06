"""Milestone ordering and clock-anchor stage mapping (DOC3 §P.3.2, shared_types)."""

from __future__ import annotations

from typing import Final

from amber.core.contract import MilestoneEvent
from amber.core.contract.shared_types import EVENT_ORDER, pair_is_ordered
from amber.core.contract.tasks.schedule_risk import ChainStage

__all__ = ["CLOCK_ANCHOR_STAGE", "EVENT_ORDER", "pair_is_ordered"]

CLOCK_ANCHOR_STAGE: Final[dict[MilestoneEvent, ChainStage | None]] = {
    "RFQ_ISSUED": None,
    "QUOTE_RECEIVED": None,
    "PO_PLACED": ChainStage.RELEASE_PO,
    "SUBMITTAL_APPROVED": ChainStage.APPROVAL,
    "RELEASED_TO_PRODUCTION": ChainStage.RELEASE_PO,
    "READY_TO_SHIP": ChainStage.FAT,
    "SHIPPED": ChainStage.SHIP,
    "DELIVERED_TO_SITE": ChainStage.DELIVER,
    "ACCEPTED": ChainStage.RECEIVE_INSPECT,
}
