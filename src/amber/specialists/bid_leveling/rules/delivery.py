"""Delivery clock & unresolved entity rules (BL-21, X27, X28)."""

from __future__ import annotations

from typing import Any

from amber.specialists.bid_leveling.ids import BL_21
from amber.specialists.bid_leveling.models import BidderBundle, RuleCheck, RuleEffect
from amber.specialists.bid_leveling.open_items import make_open_item

__all__ = ["check_bl21"]


def check_bl21(bundle: BidderBundle) -> RuleEffect:
    """BL-21: unmappable clock -> HUMAN_LOOKUP_REQUIRED; bad entity -> LINK_UNCONFIRMED."""
    open_items: list[dict[str, Any]] = []
    findings: list[tuple[str, dict[str, Any]]] = []

    if bundle.delivery_claim is not None and bundle.delivery_claim.clock_start == "UNKNOWN":
        open_items.append(
            make_open_item(
                reason_code="HUMAN_LOOKUP_REQUIRED",
                blocking=False,
                owner_role="procurement_manager",
                bidder_id=bundle.bidder_id,
                question=f"Clarify delivery clock start event for bidder {bundle.bidder_id}.",
            )
        )

    if bundle.entity_unresolved is not None:
        open_items.append(
            make_open_item(
                reason_code="LINK_UNCONFIRMED",
                blocking=False,
                owner_role="procurement_coordinator",
                bidder_id=bundle.bidder_id,
                question=f"Resolve legal entity for bidder {bundle.bidder_id} (BL-HO-5).",
            )
        )

    if not open_items:
        return RuleEffect(
            rule_id=BL_21,
            checks=(RuleCheck(BL_21, "pass", bundle.bidder_id, "BL-21 clock and entity resolved"),),
        )
    return RuleEffect(
        rule_id=BL_21,
        checks=(RuleCheck(BL_21, "fail", bundle.bidder_id, "BL-21 clock/entity lookup required"),),
        findings=tuple(findings),
        open_items=tuple(open_items),
    )
