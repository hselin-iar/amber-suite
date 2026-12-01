import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import get_args

import pytest

from amber.core.contract.base import OpenModel, StrictModel
from amber.core.contract.evidence import Locator
from amber.core.contract.finding import Value
from amber.core.contract.ids import subject_key
from amber.core.contract.shared_types import EquipmentClass
from amber.core.contract.tasks.compliance import (
    PAYLOAD_BY_TYPE,
    BuildRequirementSetTask,
    CheckCandidateTask,
    CheckSubmittalTask,
    ComplianceFindingType,
    Condition,
    ExtractionRoute,
    MappingBasis,
    Measurement,
    Obligation,
    Operator,
    Origin,
    Qualifier,
    RatingClass,
    RequirementStatus,
    SourceKind,
    SupplierDocType,
    UpsMode,
    Verdict,
    VerdictPayload,
    Weighting,
    subject_family_for,
)
from amber.specialists.compliance.assemble import (
    assemble_envelope,
    ensure_one_finding_per_family_subject_type,
)
from amber.specialists.compliance.domain.ids import subject_ids_for
from amber.specialists.compliance.models import FindingDraft

ROOT = Path(__file__).resolve().parents[3]


def test_sp1_contract_imports_replace_stands():
    from amber.core.contract.tasks import compliance

    assert compliance.StrictModel is StrictModel
    assert compliance.OpenModel is OpenModel
    assert compliance.Locator is Locator
    assert compliance.Value is Value
    assert compliance.EquipmentClass == EquipmentClass


def test_approval_vocabulary():
    forbidden = ("approved", "equivalent", "qualified", "guaranteed", "accepted")
    enum_values = (
        Verdict,
        Qualifier,
        Operator,
        SourceKind,
        Obligation,
        RequirementStatus,
        RatingClass,
        Measurement,
        Weighting,
        UpsMode,
        SupplierDocType,
        MappingBasis,
        Origin,
        ExtractionRoute,
        ComplianceFindingType,
    )
    for enum in enum_values:
        for value in get_args(enum):
            assert not any(word in value.lower() for word in forbidden)


def test_payload_by_type_complete():
    finding_types = set(get_args(ComplianceFindingType))
    assert set(PAYLOAD_BY_TYPE) == finding_types
    assert all(hasattr(model, "to_values") for model in PAYLOAD_BY_TYPE.values())
    assert PAYLOAD_BY_TYPE["verdict_compliant"] is VerdictPayload
    payload = VerdictPayload(
        offered_key="SUB-1|ITEM-1",
        pair_key="PK-1",
        requirement_id="REQ-1",
        requirement_set_id="RS-1",
        offered_item_id="ITEM-1",
        parameter="rated_output_power",
        operator="ge",
        required_value=Decimal("100"),
        required_unit="kW",
        required_condition=Condition(),
        verdict="compliant",
        safety_class=False,
        must_check=False,
        computation_id="cmp-1",
        reason="test",
    )
    values = payload.to_values({"required_value": ["E-1"]})
    assert any(
        value.field == "required_value" and value.evidence_ids == ["E-1"] for value in values
    )


def test_inbound_seams():
    cases = (
        ("check_candidate", "BL-HO-1.json", CheckCandidateTask),
        ("check_candidate", "PD-HO-1.json", CheckCandidateTask),
        ("check_candidate", "SR-HO-6.json", CheckCandidateTask),
        ("check_submittal", "SR-HO-3.json", CheckSubmittalTask),
    )
    for folder, filename, model in cases:
        data = json.loads(
            (ROOT / "fixtures" / "compliance" / folder / filename).read_text(encoding="utf-8")
        )
        model.model_validate(data)


def test_build_requirement_set_golden_fixture():
    data = json.loads(
        (ROOT / "fixtures" / "compliance" / "build_requirement_set" / "gen-set.json").read_text(
            encoding="utf-8"
        )
    )
    assert BuildRequirementSetTask.model_validate(data).equipment_class == "generator_diesel"


def test_product_ref_is_a_document_locator():
    data = json.loads(
        (ROOT / "fixtures" / "compliance" / "check_candidate" / "PD-HO-1.json").read_text(
            encoding="utf-8"
        )
    )
    data["product_ref"] = {
        "document_id": "DOC-PRODUCT",
        "locator": {"page": 2, "bbox": None},
    }

    task = CheckCandidateTask.model_validate(data)

    assert task.product_ref is not None
    assert task.product_ref.document_id == "DOC-PRODUCT"
    assert task.product_ref.locator.page == 2


def test_subject_key_outcome_free():
    common = {
        "requirement_id": "REQ-263215-1-START-01",
        "offered_key": "submittal-1|item-1",
    }
    subject_pairs = {
        (
            subject_family_for(type_name, common),
            tuple(sorted(subject_ids_for(type_name, common).items())),
            subject_key(
                subject_family_for(type_name, common),
                subject_ids_for(type_name, common),
            ),
        )
        for type_name in (f"verdict_{verdict}" for verdict in get_args(Verdict))
    }
    assert len(subject_pairs) == 1
    family, ids, key = next(iter(subject_pairs))
    assert family == "requirement_offered_pair"
    assert dict(ids) == {
        "requirement_id": common["requirement_id"],
        "offered_key": common["offered_key"],
    }
    assert key.startswith("SK-")


def test_one_finding_per_family_subject_type():
    finding = {
        "family": "requirement_offered_pair",
        "subject_ids": {"requirement_id": "REQ-1", "offered_key": "offer-1"},
        "type": "verdict_compliant",
    }
    with pytest.raises(ValueError, match="duplicate"):
        ensure_one_finding_per_family_subject_type([finding, finding])


def test_fixture_envelope_validates_l7():
    fixture = json.loads(
        (ROOT / "fixtures" / "compliance" / "check_candidate" / "PD-HO-1.json").read_text(
            encoding="utf-8"
        )
    )
    CheckCandidateTask.model_validate(fixture)
    envelope = assemble_envelope(
        request_id="REQ-RUN-1",
        correlation_id="CORR-1",
        specialist={"id": "spec_submittal_compliance", "version": "1"},
        status="complete",
        summary="Compliance check completed.",
        finding_drafts=[
            FindingDraft(
                type="verdict_compliant",
                payload={
                    "offered_key": fixture["product_id"],
                    "pair_key": "PK-1",
                    "requirement_id": "REQ-1",
                    "requirement_set_id": fixture["requirement_set_id"],
                    "offered_item_id": fixture["item_id"],
                    "parameter": "rated_output_power",
                    "operator": "ge",
                    "required_value": Decimal("100"),
                    "required_unit": "kW",
                    "required_condition": {},
                    "verdict": "compliant",
                    "safety_class": False,
                    "must_check": False,
                    "computation_id": "cmp-1",
                    "reason": "comparison passed",
                },
                severity="info",
                evidence_ids=[],
                statement_template_id="verdict_compliant",
            )
        ],
        judgment_pair_keys={"PK-1"},
        evidence=[],
        open_items=[],
        handoff_requests=[],
        assumptions=[],
        checks_run=[],
        depends_on=[],
        dictionary_version="dictionary-dev-1",
        dictionary_hash="a" * 64,
        rule_pack_hash="b" * 64,
        run={
            "run_id": "RUN-1",
            "prompt_version": "stub",
            "rule_pack_version": "stub",
            "egress_log_ref": None,
            "mode": "pipeline",
            "budget_used": {},
            "duration_ms": 0,
            "cost_estimate": None,
            "profile_hash": "stub",
            "weights_sha256": None,
            "capability_downgrade": False,
            "reviewer_same_family": False,
        },
        review={
            "status": "NOT_REQUIRED",
            "reviewer_role": None,
            "reason_codes": [],
            "decision_ref": None,
        },
        errors=[],
        created_at=datetime(2026, 11, 28, tzinfo=UTC),
    )
    assert envelope.model_validate(envelope.model_dump(mode="python")) == envelope
    assert envelope.findings[0].confidence.kind == "judgment"
    assert {item["kind"] for item in envelope.model_dump(mode="python")["depends_on"]} == {"config"}
