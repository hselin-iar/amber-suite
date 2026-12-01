"""Separation margin, pair verdicts, commercial robustness, and overall ordering (DOC3 §P.3.2)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal

from amber.core.contract.tasks.bid_leveling import Ordering
from amber.specialists.bid_leveling.config import BlConfig
from amber.specialists.bid_leveling.models import HeldFlags, LeveledRangeRec, PairVerdict

__all__ = [
    "margin",
    "overall_ordering",
    "pair_verdict",
    "rank_robust_to_commercial",
]


def margin(x_high: Decimal, *, sep_abs: Decimal, sep_pct: Decimal) -> Decimal:
    """Compute required separation margin = max(sep_abs, sep_pct * x_high)."""
    return max(sep_abs, sep_pct * x_high)


def pair_verdict(
    x: LeveledRangeRec,
    y: LeveledRangeRec,
    held_x: HeldFlags,
    held_y: HeldFlags,
    conf_ok: bool,
    cfg: BlConfig,
) -> PairVerdict:
    """Evaluate dominance between two bidder ranges with hold/overlap checks."""
    if held_x.any_hold() or held_y.any_hold():
        reasons: list[str] = []
        if held_x.any_hold():
            reasons.append(f"{x.bidder_id}_held")
        if held_y.any_hold():
            reasons.append(f"{y.bidder_id}_held")
        return PairVerdict(
            lower=x.bidder_id,
            higher=y.bidder_id,
            relation="cannot_rank",
            margin_amount=None,
            reasons=tuple(reasons),
        )

    lower_rec, higher_rec = (x, y) if x.low <= y.low else (y, x)
    req_margin = margin(lower_rec.high, sep_abs=cfg.sep_abs_amount, sep_pct=cfg.sep_pct)
    gap = higher_rec.low - lower_rec.high

    if not conf_ok:
        return PairVerdict(
            lower=lower_rec.bidder_id,
            higher=higher_rec.bidder_id,
            relation="too_close_to_call",
            margin_amount=gap,
            reasons=("low_confidence_or_disputed",),
        )
    if lower_rec.open:
        return PairVerdict(
            lower=lower_rec.bidder_id,
            higher=higher_rec.bidder_id,
            relation="too_close_to_call",
            margin_amount=gap,
            reasons=("lower_range_open",),
        )
    if gap >= req_margin:
        return PairVerdict(
            lower=lower_rec.bidder_id,
            higher=higher_rec.bidder_id,
            relation="rank_conditional",
            margin_amount=gap,
            reasons=(),
        )
    return PairVerdict(
        lower=lower_rec.bidder_id,
        higher=higher_rec.bidder_id,
        relation="too_close_to_call",
        margin_amount=gap,
        reasons=("ranges_overlap_or_below_margin",),
    )


def rank_robust_to_commercial(
    ranges: Mapping[str, LeveledRangeRec],
    exposures_high: Mapping[str, Decimal],
    *,
    sep_abs: Decimal,
    sep_pct: Decimal,
) -> bool:
    """Recompute pairwise separation adding exposure_high; False on flip/overlap."""
    ordered = sorted(ranges.values(), key=lambda r: (r.low, r.high, r.bidder_id))
    if len(ordered) < 2:
        return True
    for idx in range(len(ordered) - 1):
        a = ordered[idx]
        b = ordered[idx + 1]
        a_exp = exposures_high.get(a.bidder_id, Decimal("0"))
        b_exp = exposures_high.get(b.bidder_id, Decimal("0"))
        a_high_adj = a.high + a_exp
        b_low_adj = b.low + b_exp
        req_m = margin(a_high_adj, sep_abs=sep_abs, sep_pct=sep_pct)
        if b_low_adj - a_high_adj < req_m:
            return False
    return True


def overall_ordering(
    pairs: Sequence[PairVerdict],
    blocking_package_wide: bool,
    addenda_open: bool,
    currency_mixed: bool,
) -> Ordering:
    """Precedence: not_ready > cannot_rank > too_close_to_call > rank_conditional."""
    if addenda_open or blocking_package_wide:
        return "not_ready"
    if currency_mixed or any(p.relation == "cannot_rank" for p in pairs):
        return "cannot_rank"
    if any(p.relation == "too_close_to_call" for p in pairs):
        return "too_close_to_call"
    return "rank_conditional" if pairs else "too_close_to_call"
