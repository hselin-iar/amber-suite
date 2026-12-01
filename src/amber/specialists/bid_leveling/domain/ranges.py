"""Range arithmetic over stated, estimated, and unpriced adjustments (DOC2 §S.4)."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from amber.specialists.bid_leveling.models import (
    AdjustmentRec,
    LeveledRangeRec,
    RangeBuckets,
)

__all__ = ["adjustments_to_buckets", "compute_leveled_range"]


def adjustments_to_buckets(adjustments: Sequence[AdjustmentRec]) -> RangeBuckets:
    """Aggregate adjustment records into stated, estimated [low, high], and unpriced counts."""
    stated = Decimal("0")
    est_low = Decimal("0")
    est_high = Decimal("0")
    unpriced = 0

    for adj in adjustments:
        if adj.bucket == "stated":
            if adj.low is not None:
                stated += adj.low
        elif adj.bucket == "estimated":
            if adj.low is not None:
                est_low += adj.low
            if adj.high is not None:
                est_high += adj.high
        elif adj.bucket == "unpriced" and adj.adds_scope:
            unpriced += 1

    return RangeBuckets(
        stated=stated,
        est_low=est_low,
        est_high=est_high,
        unpriced_count=unpriced,
    )


def compute_leveled_range(
    bidder_id: str,
    base: Decimal,
    adjustments: Sequence[AdjustmentRec],
    currency: str,
    computation_id: str,
) -> LeveledRangeRec:
    """Compute [B + S + E_low, B + S + E_high] and open flag (U > 0)."""
    buckets = adjustments_to_buckets(adjustments)
    low = base + buckets.stated + buckets.est_low
    high = base + buckets.stated + buckets.est_high
    return LeveledRangeRec(
        bidder_id=bidder_id,
        base=base,
        stated_sum=buckets.stated,
        est_low=buckets.est_low,
        est_high=buckets.est_high,
        unpriced_count=buckets.unpriced_count,
        low=low,
        high=high,
        open=buckets.unpriced_count > 0,
        computation_id=computation_id,
        currency=currency,
    )
