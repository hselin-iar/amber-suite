"""Intake rules BL-1, BL-2, BL-10 (injection), and BL-18 (staleness) (DOC3 §P.3.3)."""

from __future__ import annotations

from amber.specialists.bid_leveling.ids import BL_1, BL_2, BL_10, BL_18
from amber.specialists.bid_leveling.models import BidderBundle, CoreState, RuleCheck, RuleEffect
from amber.specialists.bid_leveling.open_items import make_open_item

__all__ = ["check_bl1", "check_bl2", "check_bl10", "check_bl18"]


def check_bl1(bundle: BidderBundle) -> RuleEffect:
    """BL-1: unreadable/blank/unsigned/missing price form -> held_intake."""
    fatal = [
        p
        for p in bundle.intake_problems
        if p in ("missing", "unreadable", "blank_price_form", "unsigned")
    ]
    if not fatal and bundle.price_form_complete is not False:
        return RuleEffect(
            rule_id=BL_1,
            checks=(RuleCheck(BL_1, "pass", bundle.bidder_id, "BL-1 intake complete"),),
        )
    return RuleEffect(
        rule_id=BL_1,
        checks=(RuleCheck(BL_1, "fail", bundle.bidder_id, f"BL-1 intake problems: {fatal}"),),
        open_items=(
            make_open_item(
                reason_code="DOCUMENT_MISSING",
                blocking=True,
                owner_role="procurement_coordinator",
                bidder_id=bundle.bidder_id,
                question=f"Supply complete signed bid form for bidder {bundle.bidder_id}.",
            ),
        ),
        status_floor="partial",
        hold_reason="BL-1",
    )


def check_bl10(bundle: BidderBundle) -> RuleEffect:
    """BL-10: instruction-like text in bid -> injection_text + INJECTION_SUSPECTED."""
    if not bundle.injection_hits:
        return RuleEffect(
            rule_id=BL_10,
            checks=(RuleCheck(BL_10, "pass", bundle.bidder_id, "BL-10 no injection text"),),
        )
    findings = tuple(
        (
            "injection_text",
            {
                "bidder_id": bundle.bidder_id,
                "document_id": hit["document_id"],
                "locator": hit["locator"],
                "quote": str(hit["quote"])[:200],
                "pattern_id": str(hit["pattern_id"]),
            },
        )
        for hit in bundle.injection_hits
    )
    return RuleEffect(
        rule_id=BL_10,
        checks=(RuleCheck(BL_10, "fail", bundle.bidder_id, "BL-10 injection detected"),),
        findings=findings,
        status_floor="partial",
        hold_reason="BL-10",
        metadata={"error_code": "INJECTION_SUSPECTED"},
    )


def check_bl2(state: CoreState) -> RuleEffect:
    """BL-2: unreconciled addenda -> provisional matrix, ordering not_ready."""
    if not state.addenda_open:
        return RuleEffect(
            rule_id=BL_2,
            checks=(RuleCheck(BL_2, "pass", state.package_id, "BL-2 addenda current"),),
        )
    return RuleEffect(
        rule_id=BL_2,
        checks=(RuleCheck(BL_2, "fail", state.package_id, "BL-2 addenda unreconciled"),),
        open_items=(
            make_open_item(
                reason_code="ADDENDA_UNRECONCILED",
                blocking=True,
                owner_role="procurement_manager",
                question="Reconcile unacknowledged or unlogged addenda before ranking bids.",
            ),
        ),
        status_floor="partial",
        hold_reason="BL-2",
    )


def check_bl18(state: CoreState) -> RuleEffect:
    """BL-18: stale upstream inputs -> withhold ordering until recompute + STALE_INPUT."""
    if not state.upstream_stale:
        return RuleEffect(
            rule_id=BL_18,
            checks=(RuleCheck(BL_18, "pass", state.package_id, "BL-18 inputs fresh"),),
        )
    return RuleEffect(
        rule_id=BL_18,
        checks=(RuleCheck(BL_18, "fail", state.package_id, "BL-18 upstream inputs stale"),),
        open_items=(
            make_open_item(
                reason_code="DOCUMENT_STALE",
                blocking=False,
                owner_role="procurement_manager",
                question="Refresh stale upstream baseline or handoff results before ranking.",
            ),
        ),
        hold_reason="BL-18",
        metadata={"error_code": "STALE_INPUT"},
    )
