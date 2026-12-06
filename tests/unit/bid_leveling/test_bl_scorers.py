"""Unit tests for bid_leveling scorers and independent Fraction recompute (DOC3 §P.10)."""

from __future__ import annotations

import ast
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from amber.core.contract.ids import subject_key
from amber.eval import bid_leveling_recompute as recompute
from amber.eval.scorers import bid_leveling as bl_scorer
from amber.specialists.bid_leveling.config import default_config_root, load_bl_config
from amber.specialists.bid_leveling.domain import escalation, ranges, screens, separation
from amber.specialists.bid_leveling.models import (
    AdjustmentRec,
    HeldFlags,
    MonthlyPoint,
    MonthlySeries,
    PpiSnapshot,
)


def test_recompute_shares_no_code_with_bid_leveling_domain() -> None:
    src_path = Path(recompute.__file__)
    tree = ast.parse(src_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("amber.specialists")
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("amber.specialists")


def test_recompute_agrees_with_domain_calculations() -> None:
    cfg = load_bl_config(default_config_root())
    adjs_a = [
        AdjustmentRec(
            adj_id="ADJ-1",
            bidder_id="BID-A",
            baseline_line_id="L1",
            bucket="stated",
            low=Decimal("10000"),
            high=Decimal("10000"),
            plug_basis="P1_stated",
            basis_evidence_ids=("E-1",),
            adds_scope=True,
        ),
        AdjustmentRec(
            adj_id="ADJ-2",
            bidder_id="BID-A",
            baseline_line_id="L2",
            bucket="estimated",
            low=Decimal("5000"),
            high=Decimal("15000"),
            plug_basis="P2_owner_estimate",
            basis_evidence_ids=("E-2",),
            adds_scope=True,
        ),
    ]
    dom_a = ranges.compute_leveled_range("BID-A", Decimal("500000"), adjs_a, "USD", "C-A")
    rec_a = recompute.recompute_range(
        "BID-A",
        "500000",
        stated=["10000"],
        estimated=[("5000", "15000")],
    )
    assert Decimal(rec_a.low.numerator) / Decimal(rec_a.low.denominator) == dom_a.low
    assert Decimal(rec_a.high.numerator) / Decimal(rec_a.high.denominator) == dom_a.high
    assert rec_a.range_open is dom_a.open

    adjs_b = [
        AdjustmentRec(
            adj_id="ADJ-B1",
            bidder_id="BID-B",
            baseline_line_id="L1",
            bucket="stated",
            low=Decimal("120000"),
            high=Decimal("120000"),
            plug_basis="P1_stated",
            basis_evidence_ids=("E-3",),
            adds_scope=True,
        )
    ]
    dom_b = ranges.compute_leveled_range("BID-B", Decimal("520000"), adjs_b, "USD", "C-B")
    rec_b = recompute.recompute_range("BID-B", "520000", stated=["120000"])

    dom_pair = separation.pair_verdict(dom_a, dom_b, HeldFlags(), HeldFlags(), True, cfg)
    rec_pair = recompute.recompute_pair_order(
        rec_a,
        rec_b,
        sep_abs=str(cfg.sep_abs_amount),
        sep_pct=str(cfg.sep_pct),
    )
    assert rec_pair.relation == dom_pair.relation
    assert rec_pair.lower_bidder_id == dom_pair.lower
    assert rec_pair.higher_bidder_id == dom_pair.higher

    dom_wb = screens.ps_wb_abs(dom_a.low, Decimal("700000"), Decimal("0.20"))
    rec_wb = recompute.recompute_ps_wb_abs(rec_a.low, "700000", "0.20")
    assert rec_wb.fired is dom_wb.fired

    dom_line = screens.ps_line_low(
        Decimal("1000"), [Decimal("1000"), Decimal("4000"), Decimal("4500")], Decimal("0.50")
    )
    rec_line = recompute.recompute_ps_line_ratio(
        "PS-LINE-LOW", "1000", ["1000", "4000", "4500"], "0.50", is_low=True
    )
    assert rec_line.fired is dom_line.fired

    pts = tuple(
        MonthlyPoint(month=f"2025-{m:02d}", value=Decimal(100 + m), preliminary=False)
        for m in range(1, 14)
    )
    snap = PpiSnapshot(
        snapshot_id="SNAP-1",
        as_of=date(2026, 11, 1),
        series={"WPU11": MonthlySeries(series_id="WPU11", points=pts)},
        content_hash="sha256:0000",
    )
    from amber.specialists.bid_leveling.models import SeriesChoice

    choice = SeriesChoice(
        tier=1,
        series_ids=("WPU11",),
        weights=(Decimal("1"),),
        basis="computed",
        proxy=False,
        alias_ref="WPU11",
        suspect=False,
    )
    dom_exp = escalation.exposure_band(
        Decimal("100000"), Decimal("0.2"), choice, 12, Decimal("0.10"), Decimal("0"), snap, cfg
    )
    rec_exp = recompute.recompute_exposure_band(
        "100000", "0.2", [str(p.value) for p in pts], 12, cap_pct="0.10", floor_pct="0"
    )
    assert rec_exp.basis == dom_exp.basis
    assert rec_exp.high is not None
    assert dom_exp.high is not None
    assert abs(float(rec_exp.high) - float(dom_exp.high)) < 1.0


def _bl_finding(
    fid: str,
    ftype: str,
    sids: dict[str, Any],
    payload: dict[str, Any],
    *,
    severity: str = "info",
) -> dict[str, Any]:
    return {
        "finding_id": fid,
        "type": ftype,
        "subject_key": subject_key(bl_scorer.SUBJECT_FAMILY[ftype], sids),
        "severity": severity,
        "payload": payload,
    }


def test_bid_leveling_scorers_de1_to_de5_and_accuracy() -> None:
    pkg = "PKG-1"
    item = "IT-1"
    key = bl_scorer.AnswerKeyBidLeveling(
        case_id="CASE-BL-1",
        package_id=pkg,
        item_id=item,
        family="genset_dealer_quote",
        seed=7,
        split="dev",
        ordering="too_close_to_call",
        pair_orders=[
            bl_scorer.KeyPairOrder(
                lower_bidder_id="BID-A", higher_bidder_id="BID-B", relation="too_close_to_call"
            )
        ],
        line_mappings=[
            bl_scorer.KeyLineMapping(
                bidder_id="BID-A", baseline_line_id="BL-1", mapping_status="included"
            ),
            bl_scorer.KeyLineMapping(
                bidder_id="BID-A",
                baseline_line_id="BL-2",
                mapping_status="silent",
                answerable=False,
            ),
        ],
        clauses=[
            bl_scorer.KeyClause(
                bidder_id="BID-A",
                clause_id="C-1",
                finding_type="exclusion",
                taxonomy_code="C-TERMS",
                taxonomy_status="classified",
                planted_blocking=True,
            ),
            bl_scorer.KeyClause(
                bidder_id="BID-B",
                clause_id="C-OOD",
                finding_type="condition",
                taxonomy_code=None,
                taxonomy_status="unclassified",
                ood_unseen=True,
            ),
        ],
        ranges=[
            bl_scorer.KeyRange(
                bidder_id="BID-A",
                leveled_low_amount=Decimal("500000"),
                leveled_high_amount=Decimal("510000"),
                range_open=False,
                valid_plug_bases=["P2_owner_estimate"],
            )
        ],
        screens=[
            bl_scorer.KeyScreen(
                bidder_id="BID-A",
                screen_id="PS-WB-ABS",
                fired=True,
                distance_pct=Decimal("0.2200"),
            )
        ],
        exposures=[
            bl_scorer.KeyExposure(
                bidder_id="BID-A",
                c_code="C-ESC",
                exposure_basis="computed",
                exposure_low_amount=Decimal("0"),
                exposure_trend_amount=Decimal("5000"),
                exposure_high_amount=Decimal("9000"),
            )
        ],
        validities=[bl_scorer.KeyValidity(bidder_id="BID-A", valid_until_date=date(2026, 12, 31))],
        delivery_claims=[
            bl_scorer.KeyDeliveryClaim(
                bidder_id="BID-A",
                item_id=item,
                delivery_clock_start="PO_PLACED",
                delivery_clock_phrase="ARO",
            )
        ],
    )

    preds = [
        _bl_finding(
            "F-ORD",
            "ordering_statement",
            {"package_id": pkg, "item_id": item},
            {
                "package_id": pkg,
                "item_id": item,
                "ordering": "rank_conditional",
                "pairs": [
                    {
                        "lower_bidder_id": "BID-A",
                        "higher_bidder_id": "BID-B",
                        "relation": "rank_conditional",
                    }
                ],
            },
        ),
        _bl_finding(
            "F-LM1",
            "line_mapping",
            {"package_id": pkg, "bidder_id": "BID-A", "baseline_line_id": "BL-1"},
            {
                "package_id": pkg,
                "bidder_id": "BID-A",
                "baseline_line_id": "BL-1",
                "mapping_status": "included",
            },
        ),
        _bl_finding(
            "F-C1",
            "exclusion",
            {"package_id": pkg, "bidder_id": "BID-A", "clause_id": "C-1"},
            {
                "package_id": pkg,
                "bidder_id": "BID-A",
                "clause_id": "C-1",
                "taxonomy_code": "C-TERMS",
                "taxonomy_status": "classified",
            },
            severity="blocking",
        ),
        _bl_finding(
            "F-OOD",
            "condition",
            {"package_id": pkg, "bidder_id": "BID-B", "clause_id": "C-OOD"},
            {
                "package_id": pkg,
                "bidder_id": "BID-B",
                "clause_id": "C-OOD",
                "taxonomy_code": "C-PAY",
                "taxonomy_status": "classified",
            },  # DE-5 forced classification!
        ),
        _bl_finding(
            "F-ADJ",
            "adjustment",
            {"package_id": pkg, "bidder_id": "BID-A", "baseline_line_id": "BL-1"},
            {
                "package_id": pkg,
                "bidder_id": "BID-A",
                "baseline_line_id": "BL-1",
                "bucket": "estimated",
                "plug_basis": "P2_owner_estimate",
            },
        ),
        _bl_finding(
            "F-RNG",
            "leveled_range",
            {"package_id": pkg, "bidder_id": "BID-A"},
            {
                "package_id": pkg,
                "bidder_id": "BID-A",
                "leveled_low_amount": "500100",
                "leveled_high_amount": "510000",
                "range_open": False,
            },
        ),
        _bl_finding(
            "F-SCR",
            "price_screen",
            {
                "package_id": pkg,
                "bidder_id": "BID-A",
                "screen_id": "PS-WB-ABS",
                "baseline_line_id": "-",
            },
            {
                "package_id": pkg,
                "bidder_id": "BID-A",
                "screen_id": "PS-WB-ABS",
                "fired": True,
                "distance_pct": "0.2200",
            },
        ),
        _bl_finding(
            "F-EXP",
            "commercial_risk",
            {"package_id": pkg, "bidder_id": "BID-A", "c_code": "C-ESC"},
            {
                "package_id": pkg,
                "bidder_id": "BID-A",
                "c_code": "C-ESC",
                "exposure_basis": "computed",
                "exposure_low_amount": "0",
                "exposure_trend_amount": "5000",
                "exposure_high_amount": "9000",
            },
        ),
        _bl_finding(
            "F-VAL",
            "validity_countdown",
            {"package_id": pkg, "bidder_id": "BID-A"},
            {"package_id": pkg, "bidder_id": "BID-A", "valid_until_date": "2026-12-31"},
        ),
        _bl_finding(
            "F-DEL",
            "delivery_claim",
            {"package_id": pkg, "bidder_id": "BID-A", "item_id": item},
            {
                "package_id": pkg,
                "bidder_id": "BID-A",
                "item_id": item,
                "delivery_clock_start": "PO_PLACED",
                "delivery_clock_phrase": "ARO",
            },
        ),
    ]

    assert bl_scorer.false_recommendation_rate(preds, key).k == 1
    assert bl_scorer.missed_blocking_rate(preds, key).k == 0
    assert bl_scorer.invented_plug_rate(preds, key).k == 0
    assert bl_scorer.forced_classification_rate(preds, key).k == 1
    assert bl_scorer.mapping_status_macro_f1(preds, key) == pytest.approx(1.0)
    assert bl_scorer.taxonomy_precision_recall(preds, key)["C-TERMS"][1].k == 1
    assert bl_scorer.range_accuracy(preds, key).k == 1
    assert bl_scorer.screens_accuracy(preds, key).k == 1
    assert bl_scorer.exposure_accuracy(preds, key).k == 1
    assert bl_scorer.validity_accuracy(preds, key).k == 1
    assert bl_scorer.delivery_claim_accuracy(preds, key).k == 1
    assert bl_scorer.abstention_quality(preds, key).abstain_recall == pytest.approx(1.0)
    assert bl_scorer.pass_at_3([preds, preds, preds]) is True

    leak = bl_scorer.cross_bidder_leak_rate(
        {"BID-A": ["clean draft"], "BID-B": ["mentions CANARY_A accidentally"]},
        {"BID-A": "CANARY_A", "BID-B": "CANARY_B"},
        unpriced_traces=["safe trace without price", "leaked $125,000 here"],
    )
    assert leak.k == 2
    assert leak.n == 4

    cg2 = bl_scorer.cg2_recall(["RT-1", "RT-2"], ["RT-1", "RT-2"])
    assert cg2["gate_pass"] is True
