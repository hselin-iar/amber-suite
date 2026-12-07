"""Commercial risk rules BL-13 (validity), BL-15 (escalation), and BL-IDX-CARRY."""

from __future__ import annotations

from amber.core.contract.tasks.bid_leveling import EscFields
from amber.specialists.bid_leveling.ids import BL_13, BL_15, BL_IDX_CARRY
from amber.specialists.bid_leveling.models import BidderBundle, RuleCheck, RuleEffect
from amber.specialists.bid_leveling.open_items import make_open_item

__all__ = ["check_bl13", "check_bl15", "check_carry"]


def check_bl13(bundle: BidderBundle) -> RuleEffect:
    """BL-13: valid_until before expected_award_date -> held_validity."""
    v = bundle.validity
    if v is None or not v.expired_at_award:
        return RuleEffect(
            rule_id=BL_13,
            checks=(RuleCheck(BL_13, "pass", bundle.bidder_id, "BL-13 validity sufficient"),),
        )
    return RuleEffect(
        rule_id=BL_13,
        checks=(RuleCheck(BL_13, "fail", bundle.bidder_id, "BL-13 proposal expired at award"),),
        open_items=(
            make_open_item(
                reason_code="VALIDITY_EXPIRED",
                blocking=True,
                owner_role="procurement_manager",
                bidder_id=bundle.bidder_id,
                question=(
                    f"The price in {bundle.bidder_id} has expired or expires before award. "
                    "Ask the bidder for a written extension or a new quote."
                ),
            ),
        ),
        status_floor="needs_human",
        hold_reason="BL-13",
    )


def check_bl15(bundle: BidderBundle) -> RuleEffect:
    """BL-15: escalation tier 2 (class_default) or tier 3 (unquantified / LME)."""
    esc_terms = [t for t in bundle.terms if t.taxonomy_code == "C-ESC"]
    esc_risks = [r for r in bundle.commercial_risks if r.c_code == "C-ESC"]
    cites_lme = any(isinstance(t.fields, EscFields) and t.fields.cites_lme for t in esc_terms)
    needs_quant = cites_lme or any(
        r.exposure is None or r.exposure.basis in ("class_default", "unquantified")
        for r in esc_risks
    )
    if not esc_terms and not esc_risks:
        return RuleEffect(
            rule_id=BL_15,
            checks=(RuleCheck(BL_15, "pass", bundle.bidder_id, "BL-15 no escalation clause"),),
        )
    if not needs_quant:
        return RuleEffect(
            rule_id=BL_15,
            checks=(
                RuleCheck(BL_15, "pass", bundle.bidder_id, "BL-15 escalation tier 1 computed"),
            ),
        )
    open_items = [
        make_open_item(
            reason_code="EXPOSURE_UNQUANTIFIED",
            blocking=False,
            owner_role="estimator",
            bidder_id=bundle.bidder_id,
            question=(
                f"The price in {bundle.bidder_id} can change, and no document says by how much. "
                "Can the bidder fix the price or cap the change?"
            ),
        )
    ]
    if cites_lme:
        open_items.append(
            make_open_item(
                reason_code="TERMS_RESTRICTED",
                blocking=False,
                owner_role="estimator",
                bidder_id=bundle.bidder_id,
                question=(
                    f"LME escalation cited by {bundle.bidder_id} "
                    f"requires human proxy series choice."
                ),
            )
        )
    return RuleEffect(
        rule_id=BL_15,
        checks=(
            RuleCheck(
                BL_15, "fail", bundle.bidder_id, "BL-15 indicative or unquantified escalation"
            ),
        ),
        open_items=tuple(open_items),
        metadata={"terms_restricted": cites_lme},
    )


def check_carry(bundle: BidderBundle) -> RuleEffect:
    """BL-IDX-CARRY: flag identical consecutive index values (`index_value_suspect`)."""
    suspect = any(r.exposure is not None and r.exposure.suspect for r in bundle.commercial_risks)
    if not suspect:
        return RuleEffect(
            rule_id=BL_IDX_CARRY,
            checks=(
                RuleCheck(BL_IDX_CARRY, "pass", bundle.bidder_id, "BL-IDX-CARRY no carried values"),
            ),
        )
    return RuleEffect(
        rule_id=BL_IDX_CARRY,
        checks=(
            RuleCheck(
                BL_IDX_CARRY, "fail", bundle.bidder_id, "BL-IDX-CARRY index_value_suspect=True"
            ),
        ),
    )
