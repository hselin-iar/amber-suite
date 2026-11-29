from datetime import date
from decimal import Decimal
from typing import get_args

import pytest
from pydantic import ValidationError

from amber.core.contract import Region
from amber.core.contract.tasks.lead_time import (
    SUBCLASS_TO_COARSE,
    SUBJECT_FAMILY,
    BidDeliveryClaim,
    EquipmentSubclass,
    EstimateLeadTimeTask,
    LeadTimeFindingType,
    LeadTimeItem,
    MakerEvidenceRef,
    MilestonePair,
    Milestones,
    RefById,
    subject_ids_for,
)


def test_clock_phrase_round_trip() -> None:
    claim = BidDeliveryClaim.model_validate_json(
        '{"delivery_weeks_low":"10","delivery_weeks_high":"14",'
        '"delivery_clock_start":"ARO","evidence_id":"E-TEST"}'
    )
    assert claim.delivery_clock_start == "PO_PLACED"
    assert claim.delivery_clock_phrase == "ARO"
    assert claim.delivery_weeks_low == Decimal("10")
    assert BidDeliveryClaim.model_validate_json(claim.model_dump_json()) == claim


def test_origin_country_and_strict_fields() -> None:
    item = LeadTimeItem(
        item_id="generator",
        equipment_class="generator_diesel",
        quantity=1,
        origin_country="US",
        spec_section="26 32 13",
    )
    assert item.origin_region is None
    assert item.spec_section == "263213"
    destination = Region(country="US", postal_code="30301")
    task = EstimateLeadTimeTask(
        items=[item], ship_to_region=destination, start_date_assumed=date(2026, 11, 28)
    )
    assert EstimateLeadTimeTask.model_validate_json(task.model_dump_json()) == task
    with pytest.raises(ValidationError, match="Duplicate item ID"):
        EstimateLeadTimeTask(items=[item, item], ship_to_region=destination)
    with pytest.raises(ValidationError, match="Extra inputs"):
        LeadTimeItem.model_validate({**item.model_dump(), "origin_postcode": "30301"})
    with pytest.raises(ValidationError, match="origin_region"):
        LeadTimeItem.model_validate(
            {**item.model_dump(), "origin_country": "CA", "origin_region": destination}
        )


def test_refs_validate_exactly_one_id() -> None:
    assert MakerEvidenceRef(evidence_id="E-TEST").finding_id is None
    assert MakerEvidenceRef(finding_id="F-TEST").evidence_id is None
    with pytest.raises(ValidationError, match="exactly one"):
        MakerEvidenceRef(evidence_id="E-TEST", finding_id="F-TEST")
    with pytest.raises(ValidationError, match="exactly one"):
        RefById()


def test_milestones_use_chronological_order() -> None:
    Milestones(start_event="PO_PLACED", end_event="SUBMITTAL_APPROVED", calendar="CALENDAR_DAYS")
    with pytest.raises(ValidationError, match="must precede"):
        Milestones(
            start_event="SUBMITTAL_APPROVED", end_event="PO_PLACED", calendar="CALENDAR_DAYS"
        )


def test_subclass_mapping_is_exhaustive() -> None:
    assert set(SUBCLASS_TO_COARSE) == set(get_args(EquipmentSubclass))


def test_subject_family_map_complete() -> None:
    assert set(SUBJECT_FAMILY) == set(get_args(LeadTimeFindingType))


def test_subject_ids_follow_pair_and_scenario() -> None:
    pair = MilestonePair(
        start_event="PO_PLACED", end_event="DELIVERED_TO_SITE", calendar="CALENDAR_DAYS"
    )
    payload = {"item_id": "generator", "scenario_quote_id": "quote-1"}
    expected = ["generator", "PO_PLACED", "DELIVERED_TO_SITE", "CALENDAR_DAYS", "quote-1"]
    assert subject_ids_for("lead_time_estimate", payload, pair) == expected
    assert subject_ids_for("needby_exceedance", payload, pair) == expected
    rows = {"class_key": "generator_diesel", "row_ids": ["row-2", "row-1"]}
    assert subject_ids_for("evidence_conflict", rows, None) == ["generator_diesel", "row-1,row-2"]
