"""Step 3 tests: leveled range arithmetic, open ranges, alternates/deducts, and bucket sums."""

from __future__ import annotations

from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st

from amber.specialists.bid_leveling.domain.ranges import (
    adjustments_to_buckets,
    compute_leveled_range,
)
from amber.specialists.bid_leveling.models import AdjustmentRec


def test_compute_leveled_range_buckets_and_open_flag() -> None:
    adjs = [
        AdjustmentRec(
            "a1", "B1", "L1", "stated", Decimal("5000"), Decimal("5000"), "P1_stated", ("e1",)
        ),
        AdjustmentRec(
            "a2",
            "B1",
            "L2",
            "estimated",
            Decimal("8500"),
            Decimal("12000"),
            "P2_owner_estimate",
            ("e2",),
        ),
        AdjustmentRec("a3", "B1", "L3", "unpriced", None, None, None, ()),
        AdjustmentRec("a4", "B1", "L4", "unpriced", None, None, None, (), adds_scope=False),
    ]
    buckets = adjustments_to_buckets(adjs)
    assert buckets.stated == Decimal("5000")
    assert buckets.est_low == Decimal("8500")
    assert buckets.est_high == Decimal("12000")
    assert buckets.unpriced_count == 1  # only adds_scope=True keeps range open

    rec = compute_leveled_range("B1", Decimal("100000"), adjs, "USD", "cmp-test")
    assert rec.low == Decimal("113500")
    assert rec.high == Decimal("117000")
    assert rec.unpriced_count == 1
    assert rec.open is True


@given(
    base=st.decimals(min_value=0, max_value=10_000_000, places=2),
    stated=st.decimals(min_value=-100_000, max_value=100_000, places=2),
    est_low=st.decimals(min_value=0, max_value=100_000, places=2),
    delta=st.decimals(min_value=0, max_value=100_000, places=2),
)
def test_range_low_always_le_high(
    base: Decimal, stated: Decimal, est_low: Decimal, delta: Decimal
) -> None:
    adjs = [
        AdjustmentRec("a1", "B1", "L1", "stated", stated, stated, "P1_stated", ()),
        AdjustmentRec(
            "a2", "B1", "L2", "estimated", est_low, est_low + delta, "P2_owner_estimate", ()
        ),
    ]
    rec = compute_leveled_range("B1", base, adjs, "USD", "cmp-prop")
    assert rec.low <= rec.high
