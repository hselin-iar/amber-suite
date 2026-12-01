"""Price screen rule BL-6 (review + explanation request, never auto-reject)."""

from __future__ import annotations

from amber.specialists.bid_leveling.ids import BL_6
from amber.specialists.bid_leveling.models import BidderBundle, RuleCheck, RuleEffect
from amber.specialists.bid_leveling.open_items import make_open_item

__all__ = ["check_bl6"]


def check_bl6(bundle: BidderBundle) -> RuleEffect:
    """BL-6: any fired PS-* screen records review + EVIDENCE_INSUFFICIENT (explanation request)."""
    fired = [s for s in bundle.screens if s.fired and not s.skipped]
    if not fired:
        return RuleEffect(
            rule_id=BL_6,
            checks=(RuleCheck(BL_6, "pass", bundle.bidder_id, "BL-6 no screen triggered"),),
        )
    ids_str = ", ".join(s.screen_id for s in fired)
    return RuleEffect(
        rule_id=BL_6,
        checks=(RuleCheck(BL_6, "pass", bundle.bidder_id, f"BL-6 screens fired: {ids_str}"),),
        open_items=(
            make_open_item(
                reason_code="EVIDENCE_INSUFFICIENT",
                blocking=False,
                owner_role="procurement_manager",
                bidder_id=bundle.bidder_id,
                question=(
                    f"Draft pricing explanation request for bidder {bundle.bidder_id} ({ids_str})."
                ),
            ),
        ),
    )
