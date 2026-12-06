"""Product discovery PD-HO-1 compliance seam tests (DOC3 §P.14, DOC4 C9)."""

from __future__ import annotations

import json
from pathlib import Path

from amber.core.contract import HandoffRequest
from amber.core.contract.tasks.compliance import CheckCandidateTask
from amber.core.contract.tasks.product_discovery import (
    CandidateProductPayload,
    FindAlternativesTask,
)
from amber.specialists.product_discovery.handoffs import build_pd_ho_1
from tests.integration.toy.toy import DOC_A

SEAMS = Path(__file__).resolve().parents[3] / "fixtures" / "seams"


def test_pd_ho_1_validates_against_compliance_check_candidate_task() -> None:
    task = FindAlternativesTask.model_validate(
        {
            "item_id": "ITM-PD-CMP-1",
            "equipment_class": "generator_diesel",
            "spec_ref": {"document_id": DOC_A, "section": "26 32 13.00"},
            "requirement_set_id": "RS-CMP-1",
            "reason": "LATE",
            "constraints": {
                "quantity": 1,
                "destination_region": {"country": "US", "iso_3166_2": "US-VA"},
            },
        }
    )
    candidate = CandidateProductPayload(
        product_id="PRD-CMP-1",
        product_version="sha256:pdcmp1",
        maker_entity_text="Synthetic Power Corp",
        model="SYN-2000",
        source_kind="USER_DOCUMENT",
        source_document_id=DOC_A,
        identity_status="VERIFIED_USER_DOCUMENT",
        verify_span_evidence_id="EV-PD-CMP-1",
        gate_report_ref="GATE-CMP-1",
    )
    handoff = build_pd_ho_1(candidate, task, ["F-PD-CMP-1"])
    assert handoff is not None
    assert handoff.target_specialist == "spec_submittal_compliance"
    assert handoff.tool == "compliance.check_candidate"
    assert handoff.mode == "same_run"
    assert handoff.reason_code == "PD-HO-1"
    parsed = CheckCandidateTask.model_validate(handoff.task)
    assert parsed.requirement_set_id == "RS-CMP-1"
    assert parsed.candidate_document_ids == [DOC_A]
    assert parsed.caller_finding_ids == ["F-PD-CMP-1"]

    # Verified USER_DOCUMENT without requirement_set_id suppresses PD-HO-1.
    no_req = build_pd_ho_1(candidate, task.model_copy(update={"requirement_set_id": None}), [])
    assert no_req is None


def test_pd_ho_1_shared_seam_fixture_validates() -> None:
    raw = json.loads((SEAMS / "PD-HO-1.json").read_text(encoding="utf-8"))
    handoff = HandoffRequest.model_validate(raw)
    assert handoff.target_specialist == "spec_submittal_compliance"
    assert handoff.tool == "compliance.check_candidate"
    CheckCandidateTask.model_validate(handoff.task)
