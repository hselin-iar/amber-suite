"""Independent bid leveling arithmetic recomputation using fractions.Fraction (DOC3 §P.10).

Imports ZERO modules from amber.specialists.bid_leveling so shared Decimal rounding bugs
cannot hide behind identical domain formulas.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction

NumberInput = Fraction | int | str


def to_fraction(val: NumberInput) -> Fraction:
    """Convert numeric input (string, int, or Fraction) to exact rational Fraction."""
    if isinstance(val, Fraction):
        return val
    return Fraction(val)


@dataclass(frozen=True, slots=True)
class RecomputedRange:
    bidder_id: str
    base: Fraction
    stated_sum: Fraction
    est_low: Fraction
    est_high: Fraction
    unpriced_count: int
    low: Fraction
    high: Fraction
    range_open: bool


@dataclass(frozen=True, slots=True)
class RecomputedPair:
    lower_bidder_id: str
    higher_bidder_id: str
    relation: str
    margin_amount: Fraction | None
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RecomputedScreen:
    screen_id: str
    benchmark_kind: str
    benchmark_n: int
    distance_pct: float | None
    threshold: float
    fired: bool
    skipped: bool


@dataclass(frozen=True, slots=True)
class RecomputedExposure:
    low: Fraction | None
    trend: Fraction | None
    high: Fraction | None
    basis: str


def recompute_range(
    bidder_id: str,
    base: NumberInput,
    *,
    stated: Sequence[NumberInput] = (),
    estimated: Sequence[tuple[NumberInput, NumberInput]] = (),
    unpriced_adds_scope_count: int = 0,
) -> RecomputedRange:
    """Recompute [B + S + E_low, B + S + E_high] and open flag in exact Fractions."""
    b_frac = to_fraction(base)
    s_frac = sum((to_fraction(x) for x in stated), Fraction(0))
    e_lo = sum((to_fraction(lo) for lo, _ in estimated), Fraction(0))
    e_hi = sum((to_fraction(hi) for _, hi in estimated), Fraction(0))
    return RecomputedRange(
        bidder_id=bidder_id,
        base=b_frac,
        stated_sum=s_frac,
        est_low=e_lo,
        est_high=e_hi,
        unpriced_count=unpriced_adds_scope_count,
        low=b_frac + s_frac + e_lo,
        high=b_frac + s_frac + e_hi,
        range_open=unpriced_adds_scope_count > 0,
    )


def required_margin(x_high: Fraction, *, sep_abs: NumberInput, sep_pct: NumberInput) -> Fraction:
    """Compute required separation margin = max(sep_abs, sep_pct * x_high)."""
    abs_f = to_fraction(sep_abs)
    pct_f = to_fraction(sep_pct)
    return max(abs_f, pct_f * x_high)


def recompute_pair_order(
    x: RecomputedRange,
    y: RecomputedRange,
    *,
    sep_abs: NumberInput,
    sep_pct: NumberInput,
    held_x: bool = False,
    held_y: bool = False,
    conf_ok: bool = True,
) -> RecomputedPair:
    """Recompute dominance between two bidder ranges in exact Fractions."""
    if held_x or held_y:
        reasons: list[str] = []
        if held_x:
            reasons.append(f"{x.bidder_id}_held")
        if held_y:
            reasons.append(f"{y.bidder_id}_held")
        return RecomputedPair(
            lower_bidder_id=x.bidder_id,
            higher_bidder_id=y.bidder_id,
            relation="cannot_rank",
            margin_amount=None,
            reasons=tuple(reasons),
        )

    lower_rec, higher_rec = (x, y) if x.low <= y.low else (y, x)
    req_m = required_margin(lower_rec.high, sep_abs=sep_abs, sep_pct=sep_pct)
    gap = higher_rec.low - lower_rec.high

    if not conf_ok:
        return RecomputedPair(
            lower_bidder_id=lower_rec.bidder_id,
            higher_bidder_id=higher_rec.bidder_id,
            relation="too_close_to_call",
            margin_amount=gap,
            reasons=("low_confidence_or_disputed",),
        )
    if lower_rec.range_open:
        return RecomputedPair(
            lower_bidder_id=lower_rec.bidder_id,
            higher_bidder_id=higher_rec.bidder_id,
            relation="too_close_to_call",
            margin_amount=gap,
            reasons=("lower_range_open",),
        )
    if gap >= req_m:
        return RecomputedPair(
            lower_bidder_id=lower_rec.bidder_id,
            higher_bidder_id=higher_rec.bidder_id,
            relation="rank_conditional",
            margin_amount=gap,
            reasons=(),
        )
    return RecomputedPair(
        lower_bidder_id=lower_rec.bidder_id,
        higher_bidder_id=higher_rec.bidder_id,
        relation="too_close_to_call",
        margin_amount=gap,
        reasons=("ranges_overlap_or_below_margin",),
    )


def recompute_rank_robust(
    ranges: Sequence[RecomputedRange],
    exposures_high: Mapping[str, NumberInput],
    *,
    sep_abs: NumberInput,
    sep_pct: NumberInput,
) -> bool:
    """Recompute commercial robustness after adding exposure_high to each bidder."""
    ordered = sorted(ranges, key=lambda r: (r.low, r.high, r.bidder_id))
    if len(ordered) < 2:
        return True
    for idx in range(len(ordered) - 1):
        a = ordered[idx]
        b = ordered[idx + 1]
        a_exp = to_fraction(exposures_high.get(a.bidder_id, 0))
        b_exp = to_fraction(exposures_high.get(b.bidder_id, 0))
        a_high_adj = a.high + a_exp
        b_low_adj = b.low + b_exp
        req_m = required_margin(a_high_adj, sep_abs=sep_abs, sep_pct=sep_pct)
        if b_low_adj - a_high_adj < req_m:
            return False
    return True


def recompute_ordering(
    pairs: Sequence[RecomputedPair],
    *,
    blocking_package_wide: bool = False,
    addenda_open: bool = False,
    currency_mixed: bool = False,
) -> str:
    """Recompute overall package ordering precedence."""
    if addenda_open or blocking_package_wide:
        return "not_ready"
    if currency_mixed or any(p.relation == "cannot_rank" for p in pairs):
        return "cannot_rank"
    if any(p.relation == "too_close_to_call" for p in pairs):
        return "too_close_to_call"
    return "rank_conditional"


def recompute_ps_wb_abs(
    leveled_low: NumberInput,
    estimate_total: NumberInput | None,
    threshold: NumberInput,
) -> RecomputedScreen:
    """Recompute PS-WB-ABS in exact Fractions."""
    thr_f = to_fraction(threshold)
    if estimate_total is None:
        return RecomputedScreen("PS-WB-ABS", "estimate", 0, None, float(thr_f), False, True)
    est_f = to_fraction(estimate_total)
    if est_f <= 0:
        return RecomputedScreen("PS-WB-ABS", "estimate", 0, None, float(thr_f), False, True)
    low_f = to_fraction(leveled_low)
    dist = float((est_f - low_f) / est_f)
    fired = low_f <= est_f * (Fraction(1) - thr_f)
    return RecomputedScreen("PS-WB-ABS", "estimate", 1, round(dist, 4), float(thr_f), fired, False)


def recompute_ps_wb_rel(
    lows: Sequence[NumberInput],
    idx: int,
    k_sd: NumberInput,
    *,
    min_n: int = 5,
) -> RecomputedScreen:
    """Recompute PS-WB-REL (sample SD ddof=1; suppressed if n < min_n)."""
    k_f = float(to_fraction(k_sd))
    if len(lows) < min_n:
        return RecomputedScreen("PS-WB-REL", "peer_mean", len(lows), None, k_f, False, True)
    fracs = [to_fraction(x) for x in lows]
    mean_f = sum(fracs, Fraction(0)) / len(fracs)
    var_f = sum(((v - mean_f) ** 2 for v in fracs), Fraction(0)) / (len(fracs) - 1)
    sd = math.sqrt(float(var_f))
    target = float(fracs[idx])
    mean_flt = float(mean_f)
    fired = target < (mean_flt - k_f * sd)
    dist = round((mean_flt - target) / mean_flt, 4) if mean_flt > 0 else 0.0
    return RecomputedScreen("PS-WB-REL", "peer_mean", len(fracs), dist, k_f, fired, False)


def recompute_ps_line_ratio(
    screen_id: str,
    price: NumberInput,
    peers: Sequence[NumberInput],
    thr: NumberInput,
    *,
    is_low: bool,
    min_n: int = 3,
) -> RecomputedScreen:
    """Recompute PS-LINE-LOW / PS-LINE-HIGH vs peer geometric mean."""
    thr_flt = float(to_fraction(thr))
    price_flt = float(to_fraction(price))
    pos = [float(to_fraction(p)) for p in peers if to_fraction(p) > 0]
    if len(pos) < min_n or price_flt <= 0:
        return RecomputedScreen(screen_id, "peer_geomean", len(pos), None, thr_flt, False, True)
    geomean = math.exp(sum(math.log(p) for p in pos) / len(pos))
    ratio = round(price_flt / geomean, 4)
    fired = ratio < thr_flt if is_low else ratio > thr_flt
    return RecomputedScreen(screen_id, "peer_geomean", len(pos), ratio, thr_flt, fired, False)


def recompute_exposure_band(
    p0: NumberInput,
    fixed_share: NumberInput | None,
    series_values: Sequence[NumberInput],
    horizon_months: int | None,
    *,
    cap_pct: NumberInput | None = None,
    floor_pct: NumberInput | None = None,
    basis: str = "computed",
    trend_m: int = 12,
    stress_m: int = 60,
) -> RecomputedExposure:
    """Recompute escalation exposure band in Fractions from ordered monthly index values."""
    p0_f = to_fraction(p0)
    a_f = to_fraction(fixed_share) if fixed_share is not None else Fraction(0)
    unfixed = Fraction(1) - a_f
    if horizon_months is None or len(series_values) < trend_m + 1:
        if cap_pct is not None:
            fl = to_fraction(floor_pct) if floor_pct is not None else Fraction(0)
            cp = to_fraction(cap_pct)
            return RecomputedExposure(p0_f * unfixed * fl, None, p0_f * unfixed * cp, "capped")
        return RecomputedExposure(None, None, None, "unquantified")

    vals = [to_fraction(v) for v in series_values]
    latest = vals[-1]
    prev_12 = vals[-1 - trend_m]
    g_trend = (latest - prev_12) / prev_12 if prev_12 > 0 else Fraction(0)
    start_idx = max(trend_m, len(vals) - stress_m)
    max_12m = g_trend
    for idx in range(start_idx, len(vals)):
        ago = vals[idx - trend_m]
        if ago > 0:
            chg = (vals[idx] - ago) / ago
            if chg > max_12m:
                max_12m = chg

    years = Fraction(horizon_months, 12)
    raw_trend = p0_f * unfixed * g_trend * years
    raw_high = p0_f * unfixed * max_12m * years
    raw_low = p0_f * unfixed * to_fraction(floor_pct) if floor_pct is not None else Fraction(0)

    effective_basis = basis
    if cap_pct is not None:
        cap_val = p0_f * unfixed * to_fraction(cap_pct)
        if raw_high > cap_val:
            raw_high = cap_val
            effective_basis = "capped"
        if raw_trend > cap_val:
            raw_trend = cap_val

    return RecomputedExposure(
        low=raw_low,
        trend=raw_trend,
        high=max(raw_high, raw_trend, raw_low),
        basis=effective_basis,
    )
