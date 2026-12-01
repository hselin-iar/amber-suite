"""PPI series selection (3 tiers), proxy basket rebalancing, exposure band, and carry check."""

from __future__ import annotations

import re
from collections.abc import Sequence
from decimal import Decimal

from amber.core.contract import EquipmentClass
from amber.core.contract.tasks.bid_leveling import EscFields, ExposureBasis, YearMonth
from amber.specialists.bid_leveling.config import BlConfig
from amber.specialists.bid_leveling.domain.money import quantize_amount
from amber.specialists.bid_leveling.models import (
    ExposureBand,
    MonthlyPoint,
    MonthlySeries,
    PpiSnapshot,
    SeriesChoice,
)

__all__ = [
    "carry_check",
    "exposure_band",
    "proxy_basket_series",
    "select_series",
]


def carry_check(series: MonthlySeries) -> bool:
    """Return True when two consecutive monthly index values are identical (BL-IDX-CARRY)."""
    for idx in range(1, len(series.points)):
        if series.points[idx].value == series.points[idx - 1].value:
            return True
    return False


def proxy_basket_series(
    components: Sequence[tuple[str, Decimal]],
    base_month: YearMonth,
    snapshot: PpiSnapshot,
) -> MonthlySeries:
    """Construct rebalanced basket series from weighted component series ratios to base_month."""
    series_maps: list[tuple[dict[str, MonthlyPoint], Decimal]] = []
    common_months: set[str] | None = None

    for sid, weight in components:
        ser = snapshot.series.get(sid)
        if ser is None or not ser.points:
            continue
        by_m = {p.month: p for p in ser.points}
        series_maps.append((by_m, weight))
        months = set(by_m.keys())
        common_months = months if common_months is None else (common_months & months)

    if not series_maps or not common_months:
        return MonthlySeries(series_id="BASKET", points=())

    sorted_months = sorted(common_months)
    anchor_month = base_month if base_month in common_months else sorted_months[0]

    points: list[MonthlyPoint] = []
    for ym in sorted_months:
        composite = Decimal("0")
        any_prelim = False
        for by_m, weight in series_maps:
            base_val = by_m[anchor_month].value
            if base_val <= 0:
                continue
            pt = by_m[ym]
            composite += weight * (pt.value / base_val) * Decimal("100")
            any_prelim = any_prelim or pt.preliminary
        points.append(MonthlyPoint(month=ym, value=composite, preliminary=any_prelim))

    return MonthlySeries(series_id="BASKET", points=tuple(points))


def _resolve_alias_or_series(
    raw_name: str,
    cfg: BlConfig,
    snapshot: PpiSnapshot | None,
) -> tuple[str | None, bool, str | None]:
    norm = re.sub(r"[^a-z0-9_]+", "_", raw_name.strip().lower()).strip("_")
    upper = raw_name.strip().upper()
    if snapshot is not None and upper in snapshot.series:
        ser = snapshot.series[upper]
        if ser.successor_series_id and ser.successor_series_id in snapshot.series:
            return ser.successor_series_id, False, f"successor:{upper}->{ser.successor_series_id}"
        return upper, False, upper
    alias = cfg.index_aliases.get(norm)
    if alias is not None:
        return alias.series_id, alias.proxy, norm
    return None, False, None


def select_series(
    clause: EscFields,
    equipment_class: EquipmentClass,
    cfg: BlConfig,
    snapshot: PpiSnapshot | None,
    human_choice: str | None = None,
) -> SeriesChoice:
    """Select escalation PPI series: tier 1 alias/series, tier 2 default, tier 3 unquantified."""
    if human_choice:
        sid, proxy, aref = _resolve_alias_or_series(human_choice, cfg, snapshot)
        if sid is not None:
            suspect = bool(
                snapshot and sid in snapshot.series and carry_check(snapshot.series[sid])
            )
            return SeriesChoice(
                tier=1,
                series_ids=(sid,),
                weights=(Decimal("1"),),
                basis="proxy_series_human",
                proxy=proxy,
                alias_ref=aref,
                suspect=suspect,
            )

    if clause.cites_lme:
        return SeriesChoice(
            tier=3,
            series_ids=(),
            weights=(),
            basis="unquantified",
            proxy=False,
            alias_ref=None,
            suspect=False,
            reason="cites_lme",
        )

    if clause.series_id:
        sid, proxy, aref = _resolve_alias_or_series(clause.series_id, cfg, snapshot)
        if sid is not None:
            suspect = bool(
                snapshot and sid in snapshot.series and carry_check(snapshot.series[sid])
            )
            return SeriesChoice(
                tier=1,
                series_ids=(sid,),
                weights=(Decimal("1"),),
                basis="computed",
                proxy=proxy,
                alias_ref=aref,
                suspect=suspect,
            )

    if clause.trigger and not clause.series_id and not clause.index_named_text_ref:
        return SeriesChoice(
            tier=3,
            series_ids=(),
            weights=(),
            basis="unquantified",
            proxy=False,
            alias_ref=None,
            suspect=False,
            reason="shipment_trigger_without_index",
        )

    cls_def = cfg.class_defaults.get(equipment_class, cfg.class_defaults["other"])
    sids = tuple(b.series_id for b in cls_def.basket)
    weights = tuple(b.weight for b in cls_def.basket)
    suspect = any(
        snapshot is not None and sid in snapshot.series and carry_check(snapshot.series[sid])
        for sid in sids
    )
    return SeriesChoice(
        tier=2,
        series_ids=sids,
        weights=weights,
        basis="class_default",
        proxy=cls_def.proxy or len(sids) > 1,
        alias_ref=None,
        suspect=suspect,
    )


def _trailing_rates(
    series: MonthlySeries, trend_m: int, stress_m: int
) -> tuple[Decimal, Decimal, bool]:
    pts = sorted(series.points, key=lambda p: p.month)
    if len(pts) < trend_m + 1:
        return Decimal("0"), Decimal("0"), any(p.preliminary for p in pts)

    latest = pts[-1]
    prev_12 = pts[-1 - trend_m]
    g_trend = (latest.value - prev_12.value) / prev_12.value if prev_12.value > 0 else Decimal("0")

    start_idx = max(trend_m, len(pts) - stress_m)
    max_12m = g_trend
    for idx in range(start_idx, len(pts)):
        p_cur = pts[idx]
        p_ago = pts[idx - trend_m]
        if p_ago.value > 0:
            chg = (p_cur.value - p_ago.value) / p_ago.value
            if chg > max_12m:
                max_12m = chg

    prelim = any(p.preliminary for p in pts[-trend_m:])
    return g_trend, max_12m, prelim


def exposure_band(
    p0: Decimal,
    fixed_share: Decimal | None,
    series: SeriesChoice,
    horizon_months: int | None,
    cap_pct: Decimal | None,
    floor_pct: Decimal | None,
    snapshot: PpiSnapshot | None,
    cfg: BlConfig,
) -> ExposureBand:
    """Compute escalation exposure [low, trend, high] with cap/floor and preliminary/carry flags."""
    a = fixed_share if fixed_share is not None else Decimal("0")
    unfixed = Decimal("1") - a
    snap_id = snapshot.snapshot_id if snapshot is not None else None
    basket_meta = tuple(
        {"series_id": sid, "weight": str(w)}
        for sid, w in zip(series.series_ids, series.weights, strict=True)
    )

    if series.tier == 3 or snapshot is None or horizon_months is None:
        if cap_pct is not None:
            lo = quantize_amount(p0 * unfixed * (floor_pct or Decimal("0")))
            hi = quantize_amount(p0 * unfixed * cap_pct)
            return ExposureBand(
                low=lo,
                trend=None,
                high=hi,
                basis="capped",
                horizon_months=horizon_months,
                preliminary=False,
                suspect=series.suspect,
                snapshot_id=snap_id,
                proxy=series.proxy,
                proxy_basket=basket_meta if series.proxy else (),
            )
        missing = series.reason or (
            "horizon_months" if horizon_months is None else "index_snapshot"
        )
        return ExposureBand(
            low=None,
            trend=None,
            high=None,
            basis="unquantified",
            horizon_months=horizon_months,
            preliminary=False,
            suspect=series.suspect,
            snapshot_id=snap_id,
            proxy=series.proxy,
            proxy_basket=basket_meta if series.proxy else (),
            missing_field=missing,
        )

    if len(series.series_ids) == 1:
        active_ser = snapshot.series.get(series.series_ids[0])
    else:
        comps = list(zip(series.series_ids, series.weights, strict=True))
        first_ser = snapshot.series.get(series.series_ids[0]) if series.series_ids else None
        base_m: YearMonth = (
            first_ser.points[0].month if first_ser and first_ser.points else "2020-01"
        )
        active_ser = proxy_basket_series(comps, base_m, snapshot)

    if active_ser is None or len(active_ser.points) < cfg.g_trend_window_months + 1:
        return ExposureBand(
            low=None,
            trend=None,
            high=None,
            basis="unquantified",
            horizon_months=horizon_months,
            preliminary=False,
            suspect=series.suspect,
            snapshot_id=snap_id,
            missing_field="series_history",
        )

    g_trend_yr, g_stress_yr, prelim = _trailing_rates(
        active_ser, cfg.g_trend_window_months, cfg.g_stress_window_months
    )
    h_factor = Decimal(horizon_months) / Decimal("12")
    raw_trend = p0 * unfixed * g_trend_yr * h_factor
    raw_high = p0 * unfixed * g_stress_yr * h_factor
    raw_low = p0 * unfixed * floor_pct if floor_pct is not None else Decimal("0")

    basis: ExposureBasis = series.basis
    if cap_pct is not None:
        cap_val = p0 * unfixed * cap_pct
        if raw_high > cap_val:
            raw_high = cap_val
            basis = "capped"
        if raw_trend > cap_val:
            raw_trend = cap_val

    return ExposureBand(
        low=quantize_amount(raw_low),
        trend=quantize_amount(raw_trend),
        high=quantize_amount(max(raw_high, raw_trend, raw_low)),
        basis=basis,
        horizon_months=horizon_months,
        preliminary=prelim,
        suspect=series.suspect or carry_check(active_ser),
        snapshot_id=snap_id,
        proxy=series.proxy,
        proxy_basket=basket_meta if series.proxy else (),
    )
