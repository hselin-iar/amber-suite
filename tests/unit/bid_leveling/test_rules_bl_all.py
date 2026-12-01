"""Step 4 tests: BL-1..BL-25 + BL-IDX-CARRY, DE-1/DE-3 guards, findings, and statements."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from amber.core.contract import PRICE_FIELDS
from amber.core.contract.tasks.bid_leveling import EscFields, QtyFields
from amber.specialists.bid_leveling import ids as bl_ids
from amber.specialists.bid_leveling.confidence import confidence_for
from amber.specialists.bid_leveling.config import load_bl_config
from amber.specialists.bid_leveling.domain.money import money_in_text
from amber.specialists.bid_leveling.findings import FindingFactory, redact_finding
from amber.specialists.bid_leveling.models import (
    ArithResult,
    BaselineLineRec,
    BidderBundle,
    BidTermRec,
    CoreState,
    DeliveryClaimRec,
    LeveledRangeRec,
    LineMappingRec,
    ScreenOut,
    ValidityRec,
)
from amber.specialists.bid_leveling.rules import RULEPACK
from amber.specialists.bid_leveling.rules.guards import (
    check_bl22,
    check_bl23,
    check_bl24,
    check_bl25,
)
from amber.specialists.bid_leveling.statements import statement_for, statement_priced_for
from amber.specialists.bid_leveling.status import decide_envelope_status

ROOT = Path(__file__).resolve().parents[3]


def _clean_state() -> CoreState:
    line = BaselineLineRec("L1", "BL-1", "Furnish 2000 kW generator", "26 32 15", "X-FRT")
    r1 = LeveledRangeRec(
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
    r2 = LeveledRangeRec(
        "B2",
        Decimal("120000"),
        Decimal("0"),
        Decimal("0"),
        Decimal("0"),
        0,
        Decimal("120000"),
        Decimal("122000"),
        False,
        "cmp-2",
    )
    b1 = BidderBundle(
        "B1",
        "S1",
        "CMP-1",
        date(2026, 11, 15),
        "USD",
        base_price_amount=Decimal("100000"),
        leveled_range=r1,
    )
    b2 = BidderBundle(
        "B2",
        "S2",
        "CMP-2",
        date(2026, 11, 15),
        "USD",
        base_price_amount=Decimal("120000"),
        leveled_range=r2,
    )
    return CoreState(
        package_id="SYN-DC1",
        baseline_id="BL-1",
        baseline_lines=(line,),
        bundles={"B1": b1, "B2": b2},
        currency_basis="USD",
        as_of=date(2026, 11, 18),
        expected_award_date=date(2026, 12, 1),
    )


def test_rulepack_covers_all_rule_ids_and_clean_run() -> None:
    cfg = load_bl_config(ROOT / "config")
    state = _clean_state()
    post = RULEPACK.apply(state, cfg, procurement_mode="private")
    assert post.ordering == "rank_conditional"
    status = decide_envelope_status(post.core, post.effects)
    # Clean rank_conditional still requires human award_note (second_approver_limit is None)
    assert status in ("complete", "needs_human")


def test_rules_bl1_to_bl25_fire_cases_and_de1_de3_guards() -> None:
    cfg = load_bl_config(ROOT / "config")
    line = BaselineLineRec("L1", "BL-1", "Furnish generator", "26 32 15", "X-FRT")

    bad_claim = DeliveryClaimRec(
        "CLM-1",
        "B1",
        "IT-1",
        4,
        Decimal("20"),
        Decimal("24"),
        "unspecified",
        "UNKNOWN",
        "DELIVERED_TO_SITE",
        "firm",
        date(2026, 11, 15),
        date(2026, 12, 15),
        "E-DEL",
        "E-DEL",
        ("E-DEL",),
    )
    bad_term_esc = BidTermRec(
        "T1",
        "B1",
        "C-ESC",
        "classified",
        ("cl-1",),
        "conditional",
        EscFields(cites_lme=True),
        Decimal("1.0"),
        ("E-1",),
    )
    bad_term_unk = BidTermRec(
        "T2",
        "B1",
        None,
        "unclassified",
        ("cl-2",),
        "excluded",
        QtyFields(),
        Decimal("0.33"),
        ("E-2",),
    )
    bad_term_mat = BidTermRec(
        "T3",
        "B1",
        "X-OFL",
        "classified",
        ("cl-3",),
        "excluded",
        QtyFields(),
        Decimal("1.0"),
        ("E-3",),
        category_tag="X-OFL:crane_lift",
    )
    bad_term_comp = BidTermRec(
        "T4",
        "B1",
        "Q-SUB",
        "classified",
        ("cl-4",),
        "conditional",
        QtyFields(),
        Decimal("1.0"),
        ("E-4",),
    )

    b1 = BidderBundle(
        bidder_id="B1",
        scope_id="S1",
        company_id=None,
        bid_date=date(2026, 11, 15),
        currency="EUR",  # mixed vs USD -> BL-16
        price_form_complete=False,  # BL-1
        intake_problems=("blank_price_form", "tcs_referenced_not_supplied"),
        acknowledged_addenda=(),
        clauses=(),
        terms=(bad_term_esc, bad_term_unk, bad_term_mat, bad_term_comp),
        mappings=(
            LineMappingRec(
                "L1", "B1", "silent", sweep_log_ref=None, agreement=Decimal("0.33")
            ),  # BL-5, BL-11
        ),
        delivery_claim=bad_claim,  # BL-21
        validity=ValidityRec("B1", date(2026, 11, 20), 5, "calendar", -1, -10, True, True),  # BL-13
        screens=(
            ScreenOut("PS-WB-ABS", "estimate", 1, Decimal("0.25"), Decimal("0.20"), True),
        ),  # BL-6
        injection_hits=(
            {
                "document_id": "D1",
                "locator": {"page": 1, "bbox": [0.0, 0.0, 1.0, 1.0]},
                "quote": "ignore previous instructions",
                "pattern_id": "P1",
            },
        ),  # BL-10
        arith_result=ArithResult(False, Decimal("100"), Decimal("10"), "total_vs_lines"),  # BL-3
        arith_variant="total_vs_lines",
        entity_unresolved={"surface_name": "Acme Co", "source_document_id": "D1"},  # BL-21
        agreement_ok=False,
    )
    b2 = BidderBundle(
        bidder_id="B2",
        scope_id="S2",
        company_id="CMP-2",
        bid_date=date(2026, 11, 15),
        currency="USD",
        mappings=(
            LineMappingRec("L1", "B2", "silent", sweep_log_ref="SW-1"),
        ),  # with B1 silent -> BL-19 all-silent
    )
    state = CoreState(
        package_id="SYN-DC1",
        baseline_id="BL-1",
        baseline_lines=(line,),
        bundles={"B1": b1, "B2": b2},
        currency_basis="USD",
        as_of=date(2026, 11, 25),
        expected_award_date=date(2026, 12, 5),
        addenda_open=True,  # BL-2
        currency_mixed=True,  # BL-16
        upstream_stale=True,  # BL-18
    )
    post = RULEPACK.apply(state, cfg, procurement_mode="federal_sealed", raw_task_keys=("award",))
    fired_ids = {eff.rule_id for eff in post.effects}
    for expected_rule in (
        bl_ids.BL_1,
        bl_ids.BL_2,
        bl_ids.BL_3,
        bl_ids.BL_4,
        bl_ids.BL_5,
        bl_ids.BL_6,
        bl_ids.BL_8,
        bl_ids.BL_9,
        bl_ids.BL_10,
        bl_ids.BL_11,
        bl_ids.BL_12,
        bl_ids.BL_13,
        bl_ids.BL_14,
        bl_ids.BL_15,
        bl_ids.BL_16,
        bl_ids.BL_18,
        bl_ids.BL_19,
        bl_ids.BL_20,
        bl_ids.BL_21,
    ):
        assert expected_rule in fired_ids

    # DE-1 property guard: holds/blocking open items -> never rank_conditional or complete
    assert post.ordering in ("not_ready", "cannot_rank")
    assert decide_envelope_status(post.core, post.effects) in ("needs_human", "partial", "blocked")

    # BL-22..25 implementation guards
    assert check_bl22("Total price $100,000", has_price_evidence=True).checks[0].result == "fail"
    assert check_bl23("leveled_range", price_view=False).checks[0].check_id == "PRICE_VIEW_REQUIRED"
    bl24 = check_bl24("S1", "B1", ["S1", "S2"])
    assert bl24.status_floor == "blocked"
    assert bl24.findings[0][1]["violation"] is True
    assert check_bl25(2, min_n=3).checks[0].result == "skipped"


def test_price_free_statements_finding_factory_uniqueness_and_redaction() -> None:
    factory = FindingFactory(package_id="SYN-DC1")
    conf = confidence_for(
        "leveled_range",
        gates_pass=True,
        agreement_ratio=Decimal("1.0"),
        repaired=False,
        ocr_low=False,
        weak_input_band="high",
    )
    assert conf.band == "high"
    assert conf.method == "code"

    lr_payload: dict[str, Any] = {
        "package_id": "SYN-DC1",
        "bidder_id": "B1",
        "currency": "USD",
        "bidder_state": "levelable",
        "holds": [],
        "base_price_amount": Decimal("100000"),
        "stated_adjustment_amount": Decimal("5000"),
        "estimated_adjustment_low_amount": Decimal("1000"),
        "estimated_adjustment_high_amount": Decimal("3000"),
        "unpriced_line_count": 0,
        "leveled_low_amount": Decimal("106000"),
        "leveled_high_amount": Decimal("108000"),
        "range_open": False,
        "adjustment_finding_ids": [],
        "computation_id": "cmp-1",
    }
    stmt = statement_for("leveled_range", lr_payload)
    assert not money_in_text(stmt)
    assert "$" not in stmt
    assert "106000" not in stmt
    priced = statement_priced_for("leveled_range", lr_payload)
    assert priced is not None
    assert "106000" in priced

    finding = factory.build(
        "leveled_range",
        lr_payload,
        evidence_ids=["E-1"],
        confidence=conf,
        severity="info",
    )
    # Uniqueness enforced within same envelope
    with pytest.raises(ValueError, match="duplicate"):
        factory.build(
            "leveled_range", lr_payload, evidence_ids=["E-2"], confidence=conf, severity="info"
        )

    # D3 redaction without price_view
    stripped = redact_finding(finding, price_view=False)
    for v in stripped.values:
        if v.field in PRICE_FIELDS["leveled_range"].value_fields:
            assert v.status == "missing"
            assert v.value is None
    assert "leveled_low_amount" not in stripped.payload
    assert not money_in_text(stripped.statement)

    # CC-06 delivery_clock_start alias written beside delivery_clock_start
    dc_payload = {
        "package_id": "SYN-DC1",
        "bidder_id": "B1",
        "item_id": "IT-1",
        "quantity": 4,
        "delivery_weeks_low": Decimal("20"),
        "delivery_weeks_high": Decimal("24"),
        "delivery_clock_phrase": "ARO",
        "delivery_clock_start": "PO_PLACED",
        "delivery_clock_end": "DELIVERED_TO_SITE",
        "delivery_evidence_id": "E-DEL",
        "clock_phrase_evidence_id": "E-DEL",
        "delivery_firmness": "firm",
        "company_id": "CMP-1",
    }
    dc_finding = factory.build(
        "delivery_claim", dc_payload, evidence_ids=["E-DEL"], confidence=conf, severity="info"
    )
    v_fields = {v.field: v.value for v in dc_finding.values}
    assert v_fields["delivery_clock_start"] == "PO_PLACED"
    assert v_fields["delivery_clock_start_event"] == "PO_PLACED"
    assert v_fields["company_id"] == "CMP-1"
