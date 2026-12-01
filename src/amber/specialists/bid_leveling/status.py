"""Pure envelope status precedence (DOC3 §P.3.9)."""

from __future__ import annotations

from collections.abc import Sequence

from amber.core.contract import Status
from amber.specialists.bid_leveling.models import CoreState, RuleEffect

__all__ = ["decide_envelope_status"]


def decide_envelope_status(
    state: CoreState,
    effects: Sequence[RuleEffect],
    *,
    runtime_error: bool = False,
) -> Status:
    """Precedence: error > blocked > needs_human > partial > abstained > complete."""
    if runtime_error:
        return "error"

    floors = {eff.status_floor for eff in effects if eff.status_floor is not None}
    if "blocked" in floors or not state.has_price_view:
        return "blocked"

    has_blocking_open_item = any(
        bool(oi.get("blocking")) for eff in effects for oi in eff.open_items
    )
    if "needs_human" in floors or has_blocking_open_item:
        return "needs_human"

    any_partial_hold = any(
        b.holds.held_intake or b.holds.held_injection or b.holds.held_compliance
        for b in state.bundles.values()
    )
    if (
        "partial" in floors
        or any_partial_hold
        or state.addenda_open
        or state.budget_exhausted_bidders
    ):
        return "partial"

    any_range = any(b.leveled_range is not None for b in state.bundles.values())
    if not any_range:
        return "abstained"
    return "complete"
