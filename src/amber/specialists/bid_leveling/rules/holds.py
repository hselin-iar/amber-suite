"""Hold precedence and BidderState derivation (DOC3 §P.2.1, §P.3.3)."""

from __future__ import annotations

from amber.core.contract.tasks.bid_leveling import BidderState, HoldReason
from amber.specialists.bid_leveling.models import BidderBundle, HeldFlags

__all__ = ["derive_bidder_state", "held_flags_for"]


def held_flags_for(bundle: BidderBundle) -> HeldFlags:
    """Compute HeldFlags deterministically from a bundle's intake, conflict, deviation, validity."""
    has_intake = not bool(bundle.price_form_complete) or any(
        p in ("missing", "unreadable", "blank_price_form", "unsigned")
        for p in bundle.intake_problems
    )
    has_injection = bool(bundle.injection_hits)
    has_conflict = bundle.arith_result is not None and not bundle.arith_result.ok
    has_compliance = any(t.taxonomy_code in ("Q-SUB", "Q-DEV") for t in bundle.terms) or any(
        m.status == "alternate" for m in bundle.mappings
    )
    has_deviation = "tcs_referenced_not_supplied" in bundle.intake_problems or any(
        t.taxonomy_code == "C-TERMS" or t.category_tag is not None for t in bundle.terms
    )
    has_validity = bundle.validity is not None and bundle.validity.expired_at_award
    return HeldFlags(
        held_intake=has_intake or bundle.holds.held_intake,
        held_conflict=has_conflict or bundle.holds.held_conflict,
        held_compliance=has_compliance or bundle.holds.held_compliance,
        held_deviation=has_deviation or bundle.holds.held_deviation,
        held_validity=has_validity or bundle.holds.held_validity,
        held_injection=has_injection or bundle.holds.held_injection,
        missing_fx=bundle.holds.missing_fx,
        common_excluded_or_all_silent=bundle.holds.common_excluded_or_all_silent,
    )


def derive_bidder_state(
    holds: HeldFlags,
    range_open: bool,
) -> tuple[BidderState, tuple[HoldReason, ...]]:
    """Return (BidderState, sorted holds[]) obeying hold precedence."""
    reasons: list[HoldReason] = []
    if holds.held_injection:
        reasons.append("BL-10")
    if holds.held_intake:
        reasons.append("BL-1")
    if holds.held_conflict:
        reasons.append("BL-3")
    if holds.held_deviation:
        reasons.append("BL-4")
    if holds.held_compliance:
        reasons.append("BL-12")
    if holds.held_validity:
        reasons.append("BL-13")

    if holds.held_injection:
        return "held_injection", tuple(reasons)
    if holds.held_intake:
        return "held_intake", tuple(reasons)
    if holds.held_conflict:
        return "held_conflict", tuple(reasons)
    if holds.held_deviation:
        return "held_deviation", tuple(reasons)
    if holds.held_compliance:
        return "held_compliance", tuple(reasons)
    if holds.held_validity:
        return "held_validity", tuple(reasons)
    if range_open:
        return "provisional", tuple(reasons)
    return "levelable", tuple(reasons)
