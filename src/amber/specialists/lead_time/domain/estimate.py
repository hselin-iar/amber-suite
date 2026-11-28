"""Assemble an estimate from normalized, comparable quote and evidence observations."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

from amber.core.contract.tasks.lead_time import (
    DriverLine,
    EstimateMethod,
    EvidenceRowRecord,
    IntervalMethod,
    PoolMethod,
    Quantiles,
    Rank,
    RowRejectReason,
    RubricInputs,
)
from amber.specialists.lead_time.domain.baseline import b0c
from amber.specialists.lead_time.domain.calibration import (
    CalibrationCfg,
    CoverageCheck,
    interval_calibration,
)
from amber.specialists.lead_time.domain.components import (
    Component,
    PiecewiseUniformComponent,
    point_value_range,
    row_component,
)
from amber.specialists.lead_time.domain.confidence import ConfidenceCfg, evidence_band
from amber.specialists.lead_time.domain.override import quote_override
from amber.specialists.lead_time.domain.pools import NoComponents, pool_both
from amber.specialists.lead_time.domain.provenance import estimate_trace
from amber.specialists.lead_time.domain.stages import build_stages
from amber.specialists.lead_time.models import (
    EstimateDraft,
    ExpertEstimate,
    ItemContext,
    NormalizedRange,
    QuoteRecord,
)


@dataclass(frozen=True)
class EstimateCfg:
    rank_weights: Mapping[Rank, float]
    row_range_coverage: float
    point_spread: float | None
    expert_tail: float | None
    quote_slip: Decimal | None
    pool_method: PoolMethod
    fallback_segments: frozenset[str]
    confidence: ConfidenceCfg
    calibration: CalibrationCfg
    n_comparable: int = 0
    coverage: CoverageCheck | None = None
    coverage_drift: bool = False
    extended_window_used: bool = False


def compute_estimate(
    ctx: ItemContext,
    rows: Sequence[NormalizedRange],
    row_meta: Mapping[str, EvidenceRowRecord],
    quotes: Sequence[tuple[QuoteRecord, NormalizedRange]],
    experts: Sequence[ExpertEstimate],
    cfg: EstimateCfg,
    scenario_quote_id: str | None = None,
) -> EstimateDraft:
    components: list[Component] = []
    included: list[NormalizedRange] = []
    excluded: list[tuple[str, RowRejectReason]] = []
    for normalized in rows:
        meta = row_meta[normalized.ref]
        if meta.rank == "D":
            excluded.append((normalized.ref, "draft_rank_not_pooled"))
            continue
        if not meta.verified or normalized.bridge_impossible:
            excluded.append((normalized.ref, "uncited_figure"))
            continue
        weight = cfg.rank_weights.get(meta.rank, 0)
        if weight <= 0:
            continue
        low, high = float(normalized.low_days), float(normalized.high_days)
        if meta.point_value:
            if cfg.point_spread is None:
                continue
            low, high = point_value_range(low, cfg.point_spread)
        if ctx.above_top_band or ctx.item.construction == "custom":
            low = (low + high) / 2
        components.append(row_component(low, high, weight, cfg.row_range_coverage))
        included.append(normalized)

    selected_experts: list[ExpertEstimate] = []
    expert_weight = cfg.rank_weights.get("X", 0)
    if cfg.expert_tail is not None and expert_weight > 0:
        for expert in experts:
            if expert.class_key != str(ctx.class_key) or expert.milestone_pair != ctx.pair:
                continue
            components.append(
                PiecewiseUniformComponent(
                    float(expert.p10_weeks * 7),
                    float(expert.p50_weeks * 7),
                    float(expert.p90_weeks * 7),
                    cfg.expert_tail,
                    expert_weight,
                )
            )
            selected_experts.append(expert)

    pool = pool_both(components, cfg.pool_method) if components else None
    class_q = None
    if pool is not None:
        class_q = pool.linear_pool if pool.released == "linear_pool" else pool.quantile_average

    superseded = {quote.supersedes for quote, _ in quotes}
    eligible = [
        (quote, duration)
        for quote, duration in quotes
        if quote.tier == "T1_QUOTE"
        and quote.quote_id not in superseded
        and (quote.valid_until is None or quote.valid_until >= ctx.today)
        and duration.bridge_impossible is None
        and (scenario_quote_id is None or quote.quote_id == scenario_quote_id)
    ]
    if len(eligible) > 1:
        raise ValueError("Select a quote scenario before estimating an item with multiple quotes")
    if scenario_quote_id is not None and not eligible:
        raise ValueError("The selected quote scenario is unavailable")
    picked = eligible[0] if eligible else None

    method: EstimateMethod
    interval_method: IntervalMethod
    if picked is not None:
        quote, duration = picked
        if class_q is None and cfg.quote_slip is None:
            raise ValueError("Quote-only spread requires a configured default")
        quantiles, interval_method = quote_override(
            duration.low_days, class_q, cfg.quote_slip or Decimal(0)
        )
        method = "QUOTE_OVERRIDE" if class_q else "QUOTE_ONLY"
        source = quote.evidence_ids.get("figure", quote.quote_id)
        conversions = duration.lines
        b0_days = duration.low_days
    elif class_q is not None:
        quantiles = class_q
        interval_method = cfg.pool_method
        method = "REFERENCE_POOL" if included else "EXPERT_POOL"
        source = included[0].ref if included else selected_experts[0].decision_ref
        conversions = included[0].lines if included else ()
        b0_days = None
    else:
        raise NoComponents("The estimate has no positive-weight distributions or current quote")

    median = b0c(included)
    fallback = b0_days if b0_days is not None else median
    if str(ctx.class_key) in cfg.fallback_segments and fallback is not None:
        method = "B0_FALLBACK"
        quantiles = Quantiles(
            p10=min(quantiles.p10, fallback),
            p50=fallback,
            p80=max(quantiles.p80, fallback),
            p90=max(quantiles.p90, fallback) if quantiles.p90 is not None else None,
        )
    fat = (ctx.clock.witness_fat_days or 0) if ctx.item.testing == "witness_fat" else 0
    quantiles = Quantiles(
        p10=quantiles.p10 + fat,
        p50=quantiles.p50 + fat,
        p80=quantiles.p80 + fat,
        p90=quantiles.p90 + fat if quantiles.p90 is not None else None,
    )
    stages, drivers = build_stages(
        quantiles.p50, quantiles.p80, conversions, ctx.clock, ctx.item.testing, source
    )
    if ctx.above_top_band or ctx.item.construction == "custom":
        custom = ctx.item.construction == "custom"
        drivers.append(
            DriverLine(
                driver_id="DRV-CUSTOM-1" if custom else "DRV-SIZE_UPPER_HALF-1",
                kind="custom" if custom else "size_upper_half",
                effect="upper half of reference ranges",
                reason="LT-07 uses the upper half of applicable reference ranges.",
            )
        )

    used_meta = [row_meta[entry.ref] for entry in included]
    source_dates = [entry.as_of_end for entry in used_meta]
    source_dates.extend(expert.recorded_at.date() for expert in selected_experts)
    if picked is not None and picked[0].quote_date is not None:
        source_dates.append(picked[0].quote_date)
    bounds = [entry.assumed_rules for entry in included]
    if picked is not None:
        bounds.append(picked[1].assumed_rules)
    clock_stated = all("LT-03" not in assumptions for assumptions in bounds)
    caps = [] if clock_stated else ["LT-03"]
    if method == "QUOTE_ONLY":
        caps.append("quote_only_slip")
    rubric = RubricInputs(
        quote_complete=picked is not None,
        independent_sources=len({entry.original_source_key for entry in used_meta})
        + len({expert.decided_by for expert in selected_experts})
        + int(picked is not None),
        agreeing_in_window_rows=(
            len(selected_experts)
            + sum(entry.rank in {"R1", "R2", "R3", "M"} for entry in used_meta)
            if class_q is not None
            and b0_days is not None
            and class_q.p10 <= b0_days <= (class_q.p90 or class_q.p80)
            else 0
        ),
        newest_evidence_age_days=max(0, (ctx.today - max(source_dates)).days)
        if source_dates
        else None,
        clock_stated=clock_stated,
        r4_only=bool(used_meta)
        and all(entry.rank == "R4" for entry in used_meta)
        and not selected_experts
        and picked is None,
        expert_only=bool(selected_experts) and not used_meta and picked is None,
        extended_window_used=cfg.extended_window_used,
        point_value_only=len(used_meta) == 1
        and used_meta[0].point_value
        and not selected_experts
        and picked is None,
        caps_applied=caps,
    )
    calibrated, reason = interval_calibration(
        cfg.n_comparable, cfg.coverage, cfg.coverage_drift, cfg.calibration
    )
    pool_sources = [entry.ref for entry in included]
    pool_sources.extend(expert.decision_ref for expert in selected_experts)
    trace = estimate_trace(
        source=source,
        quote_source=source if picked is not None else None,
        pool_sources=pool_sources,
        evaluated_rows=[entry.ref for entry in rows],
        stages=stages,
        drivers=drivers,
        has_baseline=fallback is not None,
        used_fallback=method == "B0_FALLBACK",
    )
    return EstimateDraft(
        item_id=ctx.item.item_id,
        scenario_quote_id=scenario_quote_id,
        quantiles=quantiles,
        method=method,
        interval_method=interval_method,
        pool=pool,
        b0_days=b0_days,
        b0c_days=median,
        stages=tuple(stages),
        drivers=tuple(drivers),
        rubric=rubric,
        band=evidence_band(rubric, cfg.confidence),
        calibrated=calibrated,
        calibration_reason=reason,
        n_comparable=cfg.n_comparable,
        rows_used=tuple(entry.ref for entry in included),
        rows_excluded=tuple(excluded),
        quotes_used=(picked[0].quote_id,) if picked is not None else (),
        experts_used=tuple(expert.expert_id for expert in selected_experts),
        as_of=max(source_dates, default=ctx.today),
        trace=trace,
    )
