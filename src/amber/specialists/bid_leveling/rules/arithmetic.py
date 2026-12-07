"""Arithmetic and currency rules BL-3 and BL-16 (DOC3 §P.3.3)."""

from __future__ import annotations

from amber.specialists.bid_leveling.ids import BL_3, BL_16
from amber.specialists.bid_leveling.models import BidderBundle, CoreState, RuleCheck, RuleEffect
from amber.specialists.bid_leveling.open_items import make_open_item

__all__ = ["check_bl3", "check_bl16"]


def check_bl3(bundle: BidderBundle) -> RuleEffect:
    """BL-3: total_vs_lines, two_versions, or scope_contradiction -> held_conflict."""
    if bundle.arith_result is None or bundle.arith_result.ok:
        return RuleEffect(
            rule_id=BL_3,
            checks=(RuleCheck(BL_3, "pass", bundle.bidder_id, "BL-3 arithmetic consistent"),),
        )
    variant = bundle.arith_variant or bundle.arith_result.variant or "total_vs_lines"
    return RuleEffect(
        rule_id=BL_3,
        checks=(
            RuleCheck(BL_3, "fail", bundle.bidder_id, f"BL-3 arithmetic conflict ({variant})"),
        ),
        findings=(
            (
                "arithmetic_conflict",
                {
                    "bidder_id": bundle.bidder_id,
                    "variant": variant,
                    "currency": bundle.currency,
                    "stated_total_amount": bundle.base_price_amount,
                    "lines_sum_amount": None,
                    "difference_amount": bundle.arith_result.difference,
                    "tolerance_amount": bundle.arith_result.tolerance,
                    "version_refs": list(bundle.two_version_refs),
                    "contradiction_evidence_ids": list(bundle.contradiction_evidence_ids),
                },
            ),
        ),
        open_items=(
            make_open_item(
                reason_code="ARITHMETIC_CONFLICT",
                blocking=True,
                owner_role="estimator",
                bidder_id=bundle.bidder_id,
                question=(
                    f"The amounts in {bundle.bidder_id} do not agree "
                    f"({str(variant).replace('_', ' ')}). Which amount is right?"
                ),
            ),
        ),
        status_floor="needs_human",
        hold_reason="BL-3",
    )


def check_bl16(state: CoreState) -> RuleEffect:
    """BL-16: bids in different currencies without FX basis -> cannot_rank + DOCUMENT_MISSING."""
    currencies = {b.currency for b in state.bundles.values()}
    missing_fx = [
        b.bidder_id
        for b in state.bundles.values()
        if b.currency != state.currency_basis and b.fx_rate_to_basis is None
    ]
    if (len(currencies) <= 1 and not state.currency_mixed) or not missing_fx:
        return RuleEffect(
            rule_id=BL_16,
            checks=(RuleCheck(BL_16, "pass", state.package_id, "BL-16 currency basis satisfied"),),
        )
    return RuleEffect(
        rule_id=BL_16,
        checks=(
            RuleCheck(BL_16, "fail", state.package_id, f"BL-16 missing FX basis for {missing_fx}"),
        ),
        open_items=(
            make_open_item(
                reason_code="DOCUMENT_MISSING",
                blocking=True,
                owner_role="estimator",
                question=(
                    f"Provide human-registered FX basis document to convert "
                    f"{', '.join(missing_fx)} to {state.currency_basis}."
                ),
            ),
        ),
        status_floor="needs_human",
        hold_reason="BL-16",
    )
