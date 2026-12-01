"""Price screens PS-WB-ABS, PS-WB-REL, PS-LINE-LOW, PS-LINE-HIGH, PS-UNBAL (BL-6, BL-25)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from decimal import Decimal

from amber.specialists.bid_leveling.models import ScreenOut

__all__ = ["ps_line_high", "ps_line_low", "ps_unbal", "ps_wb_abs", "ps_wb_rel"]


def ps_wb_abs(
    leveled_low: Decimal,
    estimate_total: Decimal | None,
    thr: Decimal,
) -> ScreenOut:
    """Whole-bid low vs owner estimate (skipped when estimate missing)."""
    if estimate_total is None or estimate_total <= 0:
        return ScreenOut(
            screen_id="PS-WB-ABS",
            benchmark_kind="estimate",
            benchmark_n=0,
            distance_pct=None,
            threshold=thr,
            fired=False,
            skipped=True,
            skip_reason="no_estimate",
        )
    dist = ((estimate_total - leveled_low) / estimate_total).quantize(Decimal("0.0001"))
    fired = leveled_low <= estimate_total * (Decimal("1") - thr)
    return ScreenOut(
        screen_id="PS-WB-ABS",
        benchmark_kind="estimate",
        benchmark_n=1,
        distance_pct=dist,
        threshold=thr,
        fired=fired,
    )


def ps_wb_rel(
    lows: Sequence[Decimal],
    idx: int,
    k_sd: Decimal,
    *,
    min_n: int = 5,
) -> ScreenOut:
    """Whole-bid relative outlier (mean - k_sd * sample SD with ddof=1; suppressed if n < min_n)."""
    if len(lows) < min_n:
        return ScreenOut(
            screen_id="PS-WB-REL",
            benchmark_kind="peer_mean",
            benchmark_n=len(lows),
            distance_pct=None,
            threshold=k_sd,
            fired=False,
            skipped=True,
            skip_reason=f"n<{min_n}",
        )
    vals = [float(v) for v in lows]
    mean = sum(vals) / len(vals)
    var = sum((v - mean) ** 2 for v in vals) / (len(vals) - 1)
    sd = math.sqrt(var)
    cutoff = mean - float(k_sd) * sd
    fired = vals[idx] < cutoff
    dist_pct = Decimal(str(round((mean - vals[idx]) / mean, 4))) if mean > 0 else Decimal("0")
    return ScreenOut(
        screen_id="PS-WB-REL",
        benchmark_kind="peer_mean",
        benchmark_n=len(lows),
        distance_pct=dist_pct,
        threshold=k_sd,
        fired=fired,
    )


def _line_ratio_screen(
    screen_id: str,
    price: Decimal,
    peers: Sequence[Decimal],
    thr: Decimal,
    *,
    is_low: bool,
    min_n: int = 3,
    baseline_line_id: str | None = None,
) -> ScreenOut:
    positive = [float(p) for p in peers if p > 0]
    if len(positive) < min_n or price <= 0:
        return ScreenOut(
            screen_id=screen_id,  # type: ignore[arg-type]
            benchmark_kind="peer_geomean",
            benchmark_n=len(positive),
            distance_pct=None,
            threshold=thr,
            fired=False,
            skipped=True,
            skip_reason=f"n<{min_n}",
            baseline_line_id=baseline_line_id,
        )
    geomean = math.exp(sum(math.log(p) for p in positive) / len(positive))
    ratio = Decimal(str(round(float(price) / geomean, 4)))
    fired = ratio < thr if is_low else ratio > thr
    return ScreenOut(
        screen_id=screen_id,  # type: ignore[arg-type]
        benchmark_kind="peer_geomean",
        benchmark_n=len(positive),
        distance_pct=ratio,
        threshold=thr,
        fired=fired,
        baseline_line_id=baseline_line_id,
    )


def ps_line_low(
    price: Decimal,
    peers: Sequence[Decimal],
    thr: Decimal,
    *,
    min_n: int = 3,
    baseline_line_id: str | None = None,
) -> ScreenOut:
    """Line low outlier vs peer geometric mean (ratio < thr; suppressed under n < min_n)."""
    return _line_ratio_screen(
        "PS-LINE-LOW",
        price,
        peers,
        thr,
        is_low=True,
        min_n=min_n,
        baseline_line_id=baseline_line_id,
    )


def ps_line_high(
    price: Decimal,
    peers: Sequence[Decimal],
    thr: Decimal,
    *,
    min_n: int = 3,
    baseline_line_id: str | None = None,
) -> ScreenOut:
    """Line high outlier vs peer geometric mean (ratio > thr; suppressed under n < min_n)."""
    return _line_ratio_screen(
        "PS-LINE-HIGH",
        price,
        peers,
        thr,
        is_low=False,
        min_n=min_n,
        baseline_line_id=baseline_line_id,
    )


def ps_unbal(*, front_loaded_high: bool, startup_low: bool) -> ScreenOut:
    """Detect front-loaded base paired with artificially low downstream/startup items."""
    fired = front_loaded_high and startup_low
    return ScreenOut(
        screen_id="PS-UNBAL",
        benchmark_kind="peer_median",
        benchmark_n=1,
        distance_pct=Decimal("1.0") if fired else Decimal("0"),
        threshold=Decimal("1.0"),
        fired=fired,
    )
