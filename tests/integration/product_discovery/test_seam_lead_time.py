from amber.core.contract import Evidence, EvidenceSide, EvidenceTier, Locator
from amber.core.contract.tasks.compliance import CheckCandidateTask
from amber.core.contract.tasks.lead_time import EstimateLeadTimeTask
from amber.core.contract.tasks.product_discovery import (
    CandidateProductPayload,
    FindAlternativesTask,
)
from amber.core.contract.tasks.vendor_discovery import FindVendorsTask, ResolveEntityTask
from amber.specialists.product_discovery.handoffs import (
    build_pd_ho_1,
    build_pd_ho_2,
    build_pd_ho_3,
    build_pd_ho_4,
)
from tests.integration.toy.toy import DOC_A


def test_product_handoffs_validate_against_published_receivers() -> None:
    task = FindAlternativesTask.model_validate(
        {
            "item_id": "ITEM-SYN",
            "equipment_class": "ats",
            "spec_ref": {"document_id": DOC_A, "section": "26 36 00.12"},
            "requirement_set_id": "RS-SYN",
            "reason": "LATE",
            "constraints": {
                "quantity": 2,
                "destination_region": {"country": "US", "iso_3166_2": "US-VA"},
            },
            "requested_followups": ["LEAD_TIME", "SUPPLIERS"],
        }
    )
    candidate = CandidateProductPayload(
        product_id="PRD-SYN",
        product_version="sha256:synthetic",
        maker_entity_text="Synthetic Switch Works",
        model="SYN-A100",
        source_kind="USER_DOCUMENT",
        source_document_id=DOC_A,
        identity_status="VERIFIED_USER_DOCUMENT",
        verify_span_evidence_id="EV-SYN",
        gate_report_ref="GATE-SYN",
    )
    evidence = Evidence(
        evidence_id="EV-SYN",
        tier=EvidenceTier.DOCUMENT_TEXT,
        side=EvidenceSide.CLAIM,
        document_id=DOC_A,
        document_version_hash="sha256:synthetic",
        locator=Locator(page=1, bbox=None, char_span=(0, 32)),
        content_hash="sha256:synthetic",
        quote="Synthetic Switch Works SYN-A100",
        verified=True,
    )
    ho1 = build_pd_ho_1(candidate, task, ["F-SYN"])
    ho2 = build_pd_ho_2(candidate, task)
    ho3 = build_pd_ho_3([(candidate, evidence), (candidate, evidence)])
    ho4 = build_pd_ho_4(candidate, task)
    for handoff, receiver in zip(
        (ho1, ho2, ho3, ho4),
        (CheckCandidateTask, EstimateLeadTimeTask, ResolveEntityTask, FindVendorsTask),
        strict=True,
    ):
        assert handoff is not None
        receiver.model_validate(handoff.task)
    assert ho2 is not None
    estimate = EstimateLeadTimeTask.model_validate(ho2.task)
    assert ho2.task["items"][0]["spec_section"] == "26 36 00"
    assert estimate.items[0].spec_section == "263600"
    assert estimate.items[0].quantity == 2
    assert ho3 is not None
    assert len(ResolveEntityTask.model_validate(ho3.task).records) == 1
    assert (
        build_pd_ho_2(candidate, task.model_copy(update={"reason": "SCHEDULE_MITIGATION"})) is None
    )
