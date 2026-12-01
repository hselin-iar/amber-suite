"""Bid leveling deterministic RULEPACK orchestrating BL-1..BL-25 and hold derivation."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from amber.core.contract.tasks.bid_leveling import ProcurementMode
from amber.specialists.bid_leveling.config import BlConfig
from amber.specialists.bid_leveling.domain.separation import overall_ordering, pair_verdict
from amber.specialists.bid_leveling.models import (
    BidderBundle,
    CoreState,
    HeldFlags,
    PairVerdict,
    PostCoreState,
    RuleEffect,
)
from amber.specialists.bid_leveling.rules.arithmetic import check_bl3, check_bl16
from amber.specialists.bid_leveling.rules.commercial import (
    check_bl13,
    check_bl15,
    check_carry,
)
from amber.specialists.bid_leveling.rules.delivery import check_bl21
from amber.specialists.bid_leveling.rules.deviation import (
    check_bl4,
    check_bl12,
    check_bl14,
    check_bl20,
)
from amber.specialists.bid_leveling.rules.holds import derive_bidder_state, held_flags_for
from amber.specialists.bid_leveling.rules.intake import (
    check_bl1,
    check_bl2,
    check_bl10,
    check_bl18,
)
from amber.specialists.bid_leveling.rules.ordering import check_bl8, check_bl9
from amber.specialists.bid_leveling.rules.plug import check_bl5, check_bl11, check_bl19
from amber.specialists.bid_leveling.rules.screens import check_bl6

__all__ = ["RULEPACK", "BidLevelingRulePack"]


class BidLevelingRulePack:
    """Applies DOC3 §P.3.3 rules deterministically over a `CoreState`."""

    def apply(
        self,
        state: CoreState,
        cfg: BlConfig,
        *,
        procurement_mode: ProcurementMode = "private",
        raw_task_keys: Sequence[str] = (),
    ) -> PostCoreState:
        effects: list[RuleEffect] = []
        updated_bundles: dict[str, BidderBundle] = {}
        derived_holds: dict[str, HeldFlags] = {}

        effects.append(check_bl2(state))
        effects.append(check_bl16(state))
        effects.append(check_bl18(state))
        bl19_eff = check_bl19(state)
        effects.append(bl19_eff)
        all_silent_block = bool(bl19_eff.open_items)

        for bidder_id in sorted(state.bundles):
            b = state.bundles[bidder_id]
            effects.extend(
                (
                    check_bl1(b),
                    check_bl10(b),
                    check_bl3(b),
                    check_bl4(b, procurement_mode, cfg),
                    check_bl5(b),
                    check_bl6(b),
                    check_bl11(b),
                    check_bl12(b),
                    check_bl13(b),
                    check_bl14(b, procurement_mode),
                    check_bl15(b),
                    check_carry(b),
                    check_bl20(b, cfg),
                    check_bl21(b),
                )
            )
            h_flags = held_flags_for(b)
            if all_silent_block:
                h_flags = HeldFlags(
                    held_intake=h_flags.held_intake,
                    held_conflict=h_flags.held_conflict,
                    held_compliance=h_flags.held_compliance,
                    held_deviation=h_flags.held_deviation,
                    held_validity=h_flags.held_validity,
                    held_injection=h_flags.held_injection,
                    missing_fx=h_flags.missing_fx,
                    common_excluded_or_all_silent=True,
                )
            range_open = b.leveled_range.open if b.leveled_range else False
            b_state, hold_reasons = derive_bidder_state(h_flags, range_open)
            derived_holds[bidder_id] = h_flags
            updated_bundles[bidder_id] = replace(
                b,
                holds=h_flags,
                hold_reasons=hold_reasons,
                bidder_state=b_state,
            )

        verdicts: list[PairVerdict] = []
        ranged_ids = [
            bid for bid in sorted(updated_bundles) if updated_bundles[bid].leveled_range is not None
        ]
        for i in range(len(ranged_ids)):
            for j in range(i + 1, len(ranged_ids)):
                bx = updated_bundles[ranged_ids[i]]
                by = updated_bundles[ranged_ids[j]]
                rx = bx.leveled_range
                ry = by.leveled_range
                if rx is None or ry is None:
                    continue
                conf_ok = (
                    bx.agreement_ok
                    and by.agreement_ok
                    and bx.confidence_ok
                    and by.confidence_ok
                    and not bx.disputed
                    and not by.disputed
                )
                verdicts.append(
                    pair_verdict(
                        rx,
                        ry,
                        derived_holds[bx.bidder_id],
                        derived_holds[by.bidder_id],
                        conf_ok,
                        cfg,
                    )
                )

        new_core = CoreState(
            package_id=state.package_id,
            baseline_id=state.baseline_id,
            baseline_lines=state.baseline_lines,
            bundles=updated_bundles,
            currency_basis=state.currency_basis,
            as_of=state.as_of,
            expected_award_date=state.expected_award_date,
            addenda_open=state.addenda_open,
            currency_mixed=state.currency_mixed,
            common_excluded_line_ids=state.common_excluded_line_ids,
            owner_estimate_by_line=state.owner_estimate_by_line,
            owner_estimate_total=state.owner_estimate_total,
            upstream_stale=state.upstream_stale,
            budget_exhausted_bidders=state.budget_exhausted_bidders,
            has_price_view=state.has_price_view,
        )
        effects.append(check_bl8(new_core, verdicts))
        blocking_pkg = any(
            bool(oi.get("blocking")) and oi.get("bidder_id") is None
            for eff in effects
            for oi in eff.open_items
        )
        ord_res = overall_ordering(
            verdicts,
            blocking_package_wide=blocking_pkg,
            addenda_open=state.addenda_open,
            currency_mixed=state.currency_mixed,
        )
        effects.append(check_bl9(new_core, ord_res, raw_task_keys, cfg))

        return PostCoreState(
            core=new_core,
            effects=tuple(effects),
            pair_verdicts=tuple(verdicts),
            ordering=ord_res,
            rank_robust=True if ord_res == "rank_conditional" else None,
        )


RULEPACK = BidLevelingRulePack()
