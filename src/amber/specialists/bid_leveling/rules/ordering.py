"""Ordering rules BL-8 (low confidence / overlap) and BL-9 (action keys & second approver)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from amber.core.contract.tasks.bid_leveling import Ordering
from amber.specialists.bid_leveling.config import BlConfig
from amber.specialists.bid_leveling.ids import BL_8, BL_9
from amber.specialists.bid_leveling.models import CoreState, PairVerdict, RuleCheck, RuleEffect
from amber.specialists.bid_leveling.open_items import make_open_item

__all__ = ["check_bl8", "check_bl9"]


def check_bl8(state: CoreState, verdicts: Sequence[PairVerdict]) -> RuleEffect:
    """BL-8: agreement < 2/3, disputed, or overlap -> too_close_to_call."""
    low_ag_bidders = [
        b.bidder_id
        for b in state.bundles.values()
        if not b.agreement_ok or not b.confidence_ok or b.disputed
    ]
    tie_pairs = [v for v in verdicts if v.relation == "too_close_to_call"]
    if not low_ag_bidders and not tie_pairs:
        return RuleEffect(
            rule_id=BL_8,
            checks=(RuleCheck(BL_8, "pass", state.package_id, "BL-8 separation & agreement ok"),),
        )
    return RuleEffect(
        rule_id=BL_8,
        checks=(
            RuleCheck(BL_8, "fail", state.package_id, "BL-8 too_close_to_call or low confidence"),
        ),
        open_items=(
            make_open_item(
                reason_code="EVIDENCE_INSUFFICIENT",
                blocking=False,
                owner_role="procurement_manager",
                question=(
                    "Resolve low-confidence/overlapping comparison items "
                    "before commercial selection."
                ),
            ),
        ),
    )


def check_bl9(
    state: CoreState,
    ordering: Ordering,
    raw_task_keys: Sequence[str],
    cfg: BlConfig,
) -> RuleEffect:
    """BL-9: action keys -> blocking award_note; above limit -> second approver."""
    bad_keys = [
        k
        for k in raw_task_keys
        if k.casefold() in {fk.casefold() for fk in cfg.forbidden_action_keys}
    ]
    open_items: list[dict[str, Any]] = []
    floor: str | None = None

    if bad_keys:
        floor = "needs_human"
        open_items.append(
            make_open_item(
                reason_code="POLICY_DECISION_NEEDED",
                blocking=True,
                owner_role="procurement_manager",
                decision_kind="award_note",
                question=(
                    f"Forbidden action key(s) {bad_keys} supplied; "
                    f"record explicit human award decision."
                ),
            )
        )

    above_limit = False
    if ordering == "rank_conditional":
        if cfg.second_approver_limit is None:
            above_limit = True
        else:
            above_limit = any(
                b.leveled_range is not None and b.leveled_range.high >= cfg.second_approver_limit
                for b in state.bundles.values()
            )
    if above_limit:
        open_items.append(
            make_open_item(
                reason_code="POLICY_DECISION_NEEDED",
                blocking=False,
                owner_role="procurement_manager",
                decision_kind="award_note",
                question="Ranked package meets second-approver policy review threshold (BL-9).",
            )
        )

    if not open_items:
        return RuleEffect(
            rule_id=BL_9,
            checks=(RuleCheck(BL_9, "pass", state.package_id, "BL-9 no policy hold"),),
        )
    return RuleEffect(
        rule_id=BL_9,
        checks=(
            RuleCheck(
                BL_9,
                "fail" if bad_keys else "pass",
                state.package_id,
                "BL-9 human decision required",
            ),
        ),
        open_items=tuple(open_items),
        status_floor=floor,
        metadata={"second_approver_review": above_limit},
    )
