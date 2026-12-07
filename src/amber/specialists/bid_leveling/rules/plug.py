"""Plug, silent-sweep, and all-silent-line rules BL-5, BL-11, BL-19 (DOC3 §P.3.3)."""

from __future__ import annotations

from amber.specialists.bid_leveling.ids import BL_5, BL_11, BL_19
from amber.specialists.bid_leveling.models import BidderBundle, CoreState, RuleCheck, RuleEffect
from amber.specialists.bid_leveling.open_items import make_open_item

__all__ = ["check_bl5", "check_bl11", "check_bl19"]


def check_bl5(bundle: BidderBundle) -> RuleEffect:
    """BL-5: silent lines keep range open (DE-3: never $0); PLUG_BASIS_NEEDED."""
    silent_lines = [m.baseline_line_id for m in bundle.mappings if m.status == "silent"]
    if not silent_lines:
        return RuleEffect(
            rule_id=BL_5,
            checks=(RuleCheck(BL_5, "pass", bundle.bidder_id, "BL-5 no silent lines"),),
        )
    return RuleEffect(
        rule_id=BL_5,
        checks=(
            RuleCheck(
                BL_5, "pass", bundle.bidder_id, f"BL-5 {len(silent_lines)} silent lines open range"
            ),
        ),
        open_items=(
            make_open_item(
                reason_code="PLUG_BASIS_NEEDED",
                blocking=False,
                owner_role="estimator",
                bidder_id=bundle.bidder_id,
                question=(
                    f"Does {bundle.bidder_id} include these items, which it does not mention? "
                    f"If not, what amount should be added for them: {', '.join(silent_lines)}"
                ),
            ),
        ),
    )


def check_bl11(bundle: BidderBundle) -> RuleEffect:
    """BL-11: map_line(status='silent') requires a logged synonym sweep across bidder documents."""
    missing_sweep = [
        m.baseline_line_id for m in bundle.mappings if m.status == "silent" and not m.sweep_log_ref
    ]
    if not missing_sweep:
        return RuleEffect(
            rule_id=BL_11,
            checks=(RuleCheck(BL_11, "pass", bundle.bidder_id, "BL-11 synonym sweeps logged"),),
        )
    return RuleEffect(
        rule_id=BL_11,
        checks=(
            RuleCheck(
                BL_11, "fail", bundle.bidder_id, f"BL-11 silent without sweep: {missing_sweep}"
            ),
        ),
    )


def check_bl19(state: CoreState) -> RuleEffect:
    """BL-19: every bid silent/excluded with no estimate -> ALL_SILENT_LINE."""
    if not state.bundles:
        return RuleEffect(rule_id=BL_19, checks=(RuleCheck(BL_19, "skipped", None, "No bundles"),))
    all_silent: list[str] = []
    for line in state.baseline_lines:
        if line.line_id in state.common_excluded_line_ids:
            continue
        if line.line_id in state.owner_estimate_by_line:
            continue
        statuses: list[str] = []
        for b in state.bundles.values():
            m = next((mm for mm in b.mappings if mm.baseline_line_id == line.line_id), None)
            if m is not None:
                statuses.append(m.status)
        if len(statuses) == len(state.bundles) and all(
            s in ("silent", "excluded") for s in statuses
        ):
            all_silent.append(line.line_id)

    if not all_silent:
        return RuleEffect(
            rule_id=BL_19,
            checks=(
                RuleCheck(BL_19, "pass", state.package_id, "BL-19 no unestimated all-silent lines"),
            ),
        )
    return RuleEffect(
        rule_id=BL_19,
        checks=(
            RuleCheck(BL_19, "fail", state.package_id, f"BL-19 all-silent lines: {all_silent}"),
        ),
        open_items=(
            make_open_item(
                reason_code="ALL_SILENT_LINE",
                blocking=True,
                owner_role="estimator",
                question=(
                    "No bid prices these items. Should they be left out of the comparison, or "
                    f"what amount should be added for them: {', '.join(all_silent)}"
                ),
            ),
        ),
        status_floor="needs_human",
    )
