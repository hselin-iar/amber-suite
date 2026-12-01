"""Step 3 tests: separation margin, pair verdict, disputed-finding block, and rank robustness."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from amber.specialists.bid_leveling.config import load_bl_config
from amber.specialists.bid_leveling.domain.separation import (
    margin,
    overall_ordering,
    pair_verdict,
    rank_robust_to_commercial,
)
from amber.specialists.bid_leveling.models import HeldFlags, LeveledRangeRec

ROOT = Path(__file__).resolve().parents[3]


def test_margin_and_pair_verdict() -> None:
    cfg = load_bl_config(ROOT / "config")
    # margin = max(sep_abs, sep_pct * x.high)
    assert margin(Decimal("200000"), sep_abs=Decimal("500"), sep_pct=Decimal("0.01")) == Decimal(
        "2000.00"
    )
    assert margin(Decimal("10000"), sep_abs=Decimal("500"), sep_pct=Decimal("0.01")) == Decimal(
        "500"
    )

    r_low = LeveledRangeRec(
        "B1",
        Decimal("100000"),
        Decimal("0"),
        Decimal("0"),
        Decimal("0"),
        0,
        Decimal("100000"),
        Decimal("102000"),
        False,
        "cmp-1",
    )
    r_high = LeveledRangeRec(
        "B2",
        Decimal("110000"),
        Decimal("0"),
        Decimal("0"),
        Decimal("0"),
        0,
        Decimal("110000"),
        Decimal("112000"),
        False,
        "cmp-2",
    )
    r_overlap = LeveledRangeRec(
        "B3",
        Decimal("101000"),
        Decimal("0"),
        Decimal("0"),
        Decimal("0"),
        0,
        Decimal("101000"),
        Decimal("105000"),
        False,
        "cmp-3",
    )

    # Strict dominance with closed low range
    v1 = pair_verdict(r_low, r_high, HeldFlags(), HeldFlags(), True, cfg)
    assert v1.relation == "rank_conditional"
    assert v1.lower == "B1"

    # Overlapping ranges -> too_close_to_call
    v2 = pair_verdict(r_low, r_overlap, HeldFlags(), HeldFlags(), True, cfg)
    assert v2.relation == "too_close_to_call"

    # D15/X30: low confidence or disputed finding blocks rank_conditional
    v3 = pair_verdict(r_low, r_high, HeldFlags(), HeldFlags(), False, cfg)
    assert v3.relation == "too_close_to_call"

    # Held bidder -> cannot_rank
    v4 = pair_verdict(r_low, r_high, HeldFlags(held_compliance=True), HeldFlags(), True, cfg)
    assert v4.relation == "cannot_rank"


def test_rank_robust_to_commercial_and_overall_ordering() -> None:
    r1 = LeveledRangeRec(
        "B1",
        Decimal("100"),
        Decimal("0"),
        Decimal("0"),
        Decimal("0"),
        0,
        Decimal("100"),
        Decimal("102"),
        False,
        "c1",
    )
    r2 = LeveledRangeRec(
        "B2",
        Decimal("110"),
        Decimal("0"),
        Decimal("0"),
        Decimal("0"),
        0,
        Decimal("110"),
        Decimal("112"),
        False,
        "c2",
    )
    assert (
        rank_robust_to_commercial(
            {"B1": r1, "B2": r2},
            {"B1": Decimal("2"), "B2": Decimal("0")},
            sep_abs=Decimal("0"),
            sep_pct=Decimal("0.01"),
        )
        is True
    )
    assert (
        rank_robust_to_commercial(
            {"B1": r1, "B2": r2},
            {"B1": Decimal("20"), "B2": Decimal("0")},
            sep_abs=Decimal("0"),
            sep_pct=Decimal("0.01"),
        )
        is False
    )

    assert (
        overall_ordering([], blocking_package_wide=False, addenda_open=True, currency_mixed=False)
        == "not_ready"
    )
