from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from amber.core.contract.tasks.lead_time import LeadTimeItem, MilestonePair
from amber.specialists.lead_time.domain.calibration import CalibrationCfg
from amber.specialists.lead_time.domain.confidence import ConfidenceCfg
from amber.specialists.lead_time.domain.estimate import EstimateCfg, compute_estimate
from amber.specialists.lead_time.models import (
    ClassKey,
    ClockContext,
    ItemContext,
    NormalizedRange,
    QuoteRecord,
)
from amber.specialists.lead_time.tools import (
    EstimateInputs,
    LtCheckQuoteArgs,
    LtCheckQuoteTool,
    LtComputeEstimateArgs,
    LtComputeEstimateTool,
)
from tests.integration.toy.toy import make_context
from tests.unit.lead_time.test_window_needby import row


@pytest.mark.asyncio
async def test_compute_estimate_golden_example() -> None:
    today = date(2026, 11, 29)
    key = ClassKey("generator_diesel", "1.5-3MW", "standard", "domestic", "witness_fat")
    pair = MilestonePair(
        start_event="PO_PLACED", end_event="DELIVERED_TO_SITE", calendar="CALENDAR_DAYS"
    )
    context = ItemContext(
        item=LeadTimeItem(
            item_id="generator",
            equipment_class="generator_diesel",
            quantity=1,
            testing="witness_fat",
        ),
        class_key=key,
        pair=pair,
        clock=ClockContext(22, 30, "config:approval", None, 7, 7, 7, "config:freight", False, None),
        start_date_assumed=None,
        needed_by_date=None,
        above_top_band=False,
        today=today,
        origin_effective="domestic",
        origin_derived=False,
        ship_to_country="US",
    )
    quote = QuoteRecord(
        quote_id="synthetic-quote",
        document_id="synthetic-document",
        scope_id="synthetic-scope",
        company_id=None,
        evidence_ids={},
        lead_time_value=Decimal(60),
        lead_time_unit="weeks",
        day_type="calendar",
        clock_phrase_quote=None,
        end_phrase_quote=None,
        incoterm="FCA",
        clock_start_event="SUBMITTAL_APPROVED",
        clock_end_event="SHIPPED",
        quote_date=today,
        valid_until=today,
        quantity=1,
        terms_notes=(),
        deposit_required=None,
        expedite_quoted=None,
        supersedes=None,
        tier="T1_QUOTE",
        origin="document",
    )
    evidence = row("synthetic-row", "2026-11-01", "R1")
    normalized = NormalizedRange(evidence.row_id, 392, 602, (), frozenset(), None)
    from amber.specialists.lead_time.domain.clock import normalize_range

    quote_range = normalize_range(
        quote.quote_id,
        420,
        420,
        quote.clock_start_event,
        quote.clock_end_event,
        pair,
        context.clock,
        None,
    )
    cfg = EstimateCfg(
        rank_weights={"R1": 1.0},
        row_range_coverage=1.0,
        point_spread=None,
        expert_tail=None,
        quote_slip=None,
        pool_method="quantile_average",
        fallback_segments=frozenset(),
        confidence=ConfidenceCfg(270, 2),
        calibration=CalibrationCfg(None, 0.8, 0.1),
    )
    result = compute_estimate(
        context, [normalized], {evidence.row_id: evidence}, [(quote, quote_range)], [], cfg
    )
    inputs = {
        context.item.item_id: EstimateInputs(
            context,
            {evidence.row_id: (evidence, normalized)},
            {quote.quote_id: (quote, quote_range)},
            {},
            cfg,
        ),
    }
    tool = LtComputeEstimateTool(inputs)
    args = LtComputeEstimateArgs(
        item_id=context.item.item_id,
        row_ids=[evidence.row_id],
        quote_ids=[quote.quote_id],
        expert_ids=[],
    )
    view = await tool.run(args, make_context({}).ctx)
    assert view.quantiles == result.quantiles
    assert view.method == result.method
    harness = make_context({})
    clock = harness.clock
    check = await LtCheckQuoteTool(inputs).run(
        LtCheckQuoteArgs(item_id=context.item.item_id, quote_id=quote.quote_id),
        replace(
            harness.ctx,
            rulepack=replace(
                harness.ctx.rulepack,
                values={
                    "a2_c3_quote_max_age_days": 30,
                    "lt05_far_above_factor": None,
                },
            ),
        ),
    )
    assert check.normalized_days == quote_range.low_days
    assert check.missing_fields == ["clock_start"]
    assert check.treated_as_tier == "T2_MAKER_ESTIMATE"
    assert check.stale == (clock.now().date() > today)
    assert result.method == "QUOTE_OVERRIDE"
    assert (result.quantiles.p10, result.quantiles.p50, result.quantiles.p80) == (420, 456, 519)
    assert sum(stage.p50_days for stage in result.stages) == 456
    assert set(result.trace["p50_days"].split(",")) >= {
        quote.quote_id,
        "config:witness_fat_stage_days",
        "config:approval",
        "config:freight",
    }
    assert evidence.row_id in result.trace["p80_days"].split(",")
    assert set(result.trace) >= {
        "p10_days",
        "p50_days",
        "p80_days",
        "lead_time_p50_weeks",
        "lead_time_p80_weeks",
        "class_key",
        "clock_start_event",
        "clock_end_event",
        "baseline_b0_days",
        "milestone_pair",
        "stages",
        "drivers",
        "evidence_confidence",
        "pool_candidates",
        "evidence_count_used",
    }
    assert not result.calibrated

    with pytest.raises(ValueError, match="positive-weight"):
        compute_estimate(context, [], {}, [], [], cfg)
