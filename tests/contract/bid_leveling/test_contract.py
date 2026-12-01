"""Contract tests for bid_leveling task models, payloads, subject families, PRICE_FIELDS."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import get_args

import pytest
from pydantic import ValidationError

from amber.core.contract import PRICE_FIELDS, Locator
from amber.core.contract.events import DOMAIN_EVENT_PAYLOADS
from amber.core.contract.tasks.bid_leveling import (
    BL_DEFAULT_SEVERITY,
    CODE_TO_FINDING_TYPE,
    DOMAIN_EVENTS,
    PAYLOAD_MODELS,
    SUBJECT_FAMILY,
    TERM_FIELD_MODELS,
    TOOL_TASKS,
    AdjustmentPayload,
    ArithmeticConflictPayload,
    BaselineAddendum,
    BaselineConflictPayload,
    BaselineLinePayload,
    BidEntry,
    BidIntakePayload,
    BlFindingType,
    BlInjectionTextPayload,
    BuildScopeBaselineTask,
    ClarificationDraftPayload,
    CommercialRiskPayload,
    DeliveryClaimPayload,
    DocumentCurrencyPayload,
    DraftClarificationPackTask,
    EntityUnresolvedPayload,
    IsolationCheckPayload,
    LevelBidsTask,
    LeveledRangePayload,
    LineMappingPayload,
    OrderingStatementPayload,
    PossibleMaterialDeviationPayload,
    PriceScreenPayload,
    TaxonomyCode,
    TermPayload,
    ValidityCountdownPayload,
)

ROOT = Path(__file__).resolve().parents[3]


def test_task_models_roundtrip_and_strictness() -> None:
    for fname, model_cls in (
        ("build_scope_baseline.request.json", BuildScopeBaselineTask),
        ("level_bids.request.json", LevelBidsTask),
        ("draft_clarification_pack.request.json", DraftClarificationPackTask),
    ):
        raw = json.loads((ROOT / "fixtures" / "bid_leveling" / fname).read_text(encoding="utf-8"))
        parsed = model_cls.model_validate(raw)
        assert model_cls.model_validate_json(parsed.model_dump_json()) == parsed
        with pytest.raises(ValidationError, match="Extra inputs"):
            model_cls.model_validate({**raw, "price": 123})

    # TOOL_TASKS maps all three tool names cleanly
    assert set(TOOL_TASKS) == {
        "bid_leveling.build_scope_baseline",
        "bid_leveling.level_bids",
        "bid_leveling.draft_clarification_pack",
    }

    # Unique addenda enforced
    with pytest.raises(ValidationError, match="unique"):
        BuildScopeBaselineTask(
            package_id="P",
            scope_document_ids=["DOC-1"],
            addenda_log=[
                BaselineAddendum(addendum_no=1, document_id="D1", issued_date=date(2026, 11, 1)),
                BaselineAddendum(addendum_no=1, document_id="D2", issued_date=date(2026, 11, 2)),
            ],
        )


def test_taxonomy_and_payload_registries_complete() -> None:
    finding_types = set(get_args(BlFindingType))
    assert len(finding_types) == 20
    assert set(PAYLOAD_MODELS) == finding_types
    assert set(SUBJECT_FAMILY) == finding_types
    assert set(BL_DEFAULT_SEVERITY) == finding_types

    codes = set(get_args(TaxonomyCode))
    assert len(codes) == 26
    assert set(CODE_TO_FINDING_TYPE) == codes
    assert all(ftype in finding_types for ftype in CODE_TO_FINDING_TYPE.values())
    assert set(TERM_FIELD_MODELS) <= codes


def test_payload_open_models_and_price_fields_registered() -> None:
    sample_payloads = [
        BaselineLinePayload.model_validate(
            {
                "package_id": "P",
                "baseline_id": "B",
                "baseline_line_id": "L",
                "text": "t",
                "spec_ref": "26 32 15",
                "required_by": "spec",
                "extra_minor": "ignored",
            }
        ),
        BaselineConflictPayload(
            package_id="P",
            baseline_id="B",
            baseline_line_ids=["L1"],
            variant="spec_vs_drawing",
            source_evidence_ids=["E1", "E2"],
        ),
        DocumentCurrencyPayload(
            package_id="P",
            baseline_id="B",
            bidder_id=None,
            addenda_issued=[1],
            addenda_acknowledged=[],
            status="current",
        ),
        BidIntakePayload(
            package_id="P", bidder_id="B1", documents=[], price_form_complete=True, intake_ok=True
        ),
        LineMappingPayload(
            package_id="P",
            bidder_id="B1",
            baseline_line_id="L1",
            mapping_status="included",
            agreement="3/3",
        ),
        TermPayload(
            package_id="P",
            bidder_id="B1",
            term_id="T1",
            clause_id="C1",
            taxonomy_code="X-FRT",
            taxonomy_status="classified",
            treatment="adjust",
            polarity="excluded",
            agreement="3/3",
            severity_basis="private:X-FRT:freight",
        ),
        DeliveryClaimPayload(
            package_id="P",
            bidder_id="B1",
            item_id="I1",
            quantity=4,
            delivery_weeks_low=Decimal("20"),
            delivery_weeks_high=Decimal("24"),
            delivery_clock_phrase="ARO",
            delivery_clock_start="PO_PLACED",
            delivery_clock_end="DELIVERED_TO_SITE",
            delivery_evidence_id="E1",
            clock_phrase_evidence_id="E1",
            delivery_firmness="firm",
        ),
        EntityUnresolvedPayload(
            package_id="P",
            bidder_id="B1",
            surface_name="Acme Corp",
            source_document_id="D1",
            source_locator=Locator(page=1, bbox=(0.0, 0.0, 1.0, 1.0)),
        ),
        ArithmeticConflictPayload(
            package_id="P",
            bidder_id="B1",
            variant="total_vs_lines",
            currency="USD",
            stated_total_amount=Decimal("100"),
            lines_sum_amount=Decimal("90"),
            difference_amount=Decimal("10"),
            tolerance_amount=Decimal("1"),
        ),
        AdjustmentPayload(
            package_id="P",
            bidder_id="B1",
            baseline_line_id="L1",
            bucket="stated",
            currency="USD",
            plug_basis="P1_stated",
            low_amount=Decimal("500"),
            high_amount=Decimal("500"),
            computation_id="C1",
        ),
        LeveledRangePayload(
            package_id="P",
            bidder_id="B1",
            currency="USD",
            bidder_state="levelable",
            base_price_amount=Decimal("1000"),
            stated_adjustment_amount=Decimal("500"),
            estimated_adjustment_low_amount=Decimal("0"),
            estimated_adjustment_high_amount=Decimal("100"),
            unpriced_line_count=0,
            leveled_low_amount=Decimal("1500"),
            leveled_high_amount=Decimal("1600"),
            range_open=False,
            computation_id="C2",
        ),
        CommercialRiskPayload(
            package_id="P", bidder_id="B1", c_code="C-ESC", severity_basis="private:C-ESC"
        ),
        ValidityCountdownPayload(
            package_id="P",
            bidder_id="B1",
            valid_until_date=date(2026, 12, 15),
            validity_days=30,
            validity_day_basis="calendar",
            days_remaining_at_as_of=10,
            days_remaining_at_award=5,
            expired_at_award=False,
            warn=True,
            as_of=date(2026, 12, 5),
            expected_award_date=date(2026, 12, 10),
        ),
        PriceScreenPayload(
            package_id="P",
            bidder_id="B1",
            screen_id="PS-WB-ABS",
            benchmark_kind="peer_median",
            benchmark_n=3,
            distance_pct=Decimal("22.5"),
            threshold=Decimal("20.0"),
            fired=True,
            computation_id="C3",
        ),
        PossibleMaterialDeviationPayload(
            package_id="P",
            bidder_id="B1",
            source_rule="BL-4",
            category="X-OFL:crane_lift",
            term_ids=["T1"],
            procurement_mode="private",
        ),
        OrderingStatementPayload(
            package_id="P", ordering="rank_conditional", statement_priced="B1 below B2 by 100 USD"
        ),
        BlInjectionTextPayload(
            package_id="P",
            bidder_id="B1",
            document_id="D1",
            locator=Locator(page=1, bbox=(0.0, 0.0, 1.0, 1.0)),
            quote="Ignore prior",
            pattern_id="P1",
        ),
        ClarificationDraftPayload(
            package_id="P",
            bidder_id="B1",
            issue_finding_id="F1",
            template_id="tpl-1",
            template_set_version="1.0",
            question_text="Please clarify item 1.",
            cg2_pass=True,
            cg3_flag=False,
            rewrites_used=0,
        ),
    ]
    assert len(sample_payloads) == 18

    # All 20 finding types registered in PRICE_FIELDS; 6 carry price fields
    for ftype in get_args(BlFindingType):
        assert ftype in PRICE_FIELDS
    assert "statement_priced" in PRICE_FIELDS["ordering_statement"].payload_fields
    assert "leveled_low_amount" in PRICE_FIELDS["leveled_range"].payload_fields
    assert PRICE_FIELDS["delivery_claim"].payload_fields == ()
    assert PRICE_FIELDS["delivery_claim"].value_fields == ()

    # Domain event registered with R10 short key
    assert set(DOMAIN_EVENTS) == {"isolation_check"}
    assert "domain.bid_leveling.isolation_check" in DOMAIN_EVENT_PAYLOADS
    ev = IsolationCheckPayload(
        step_id="S1", bidder_id="B1", scope_ids_read=["SCOPE-BID-A"], violation=False
    )
    assert ev.violation is False


def test_bid_entry_and_level_bids_uniqueness() -> None:
    item = {
        "item_id": "IT-1",
        "equipment_class": "generator_diesel",
        "rating": {"value": "500", "unit": "kW"},
        "quantity": 1,
        "spec_section": "26 32 15",
    }
    b1 = BidEntry(
        bidder_id="B1",
        scope_id="S1",
        company_id="C1",
        document_ids=["D1"],
        bid_date=date(2026, 11, 15),
        currency="USD",
    )
    b2 = BidEntry(
        bidder_id="B1",
        scope_id="S2",
        company_id="C2",
        document_ids=["D2"],
        bid_date=date(2026, 11, 15),
        currency="USD",
    )
    with pytest.raises(ValidationError, match="unique"):
        LevelBidsTask.model_validate(
            {
                "package_id": "P",
                "bids": [b1.model_dump(), b2.model_dump()],
                "item": item,
                "ship_to_region": {"country": "US", "iso_3166_2": "US-GA"},
                "currency_basis": "USD",
            }
        )
