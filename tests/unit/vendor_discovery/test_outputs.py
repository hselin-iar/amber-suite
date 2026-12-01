from amber.core.contract import Confidence
from amber.specialists.vendor_discovery.findings import FindingFactory
from amber.specialists.vendor_discovery.status import Outcome, decide_envelope_status


def test_candidate_and_inactive_share_subject() -> None:
    factory = FindingFactory()
    confidence = Confidence(band="medium", kind="match", calibration="uncalibrated", method="test")
    shared = {"company_id": "SYN-1", "need_key": "SYN-NEED"}
    candidate = factory.build(
        "vendor_candidate",
        {
            **shared,
            "legal_name": "Synthetic Company",
            "identity_status": "REGISTRY_MATCHED",
            "entity_status": "ACTIVE_PER_REGISTRY",
            "role": "INSTALLER",
            "role_basis": "REGISTRY_CLASS",
            "anchor_precision": "REGION",
            "evidence_completeness": {"evidenced": 2, "features": ["identity", "role"]},
            "source_age_days": 1,
            "rank": 1,
            "sort_key": [],
        },
        statement="Registry match found.",
        confidence=confidence,
        evidence_ids=["SYN-E-1"],
    )
    inactive = factory.build(
        "inactive_entity",
        {
            **shared,
            "registry_source_id": "synthetic_vendor_discovery",
            "record_ref": "SYN-1",
            "status_text": "inactive",
            "observed_on": "2026-11-29",
        },
        statement="Registry lists the entity as inactive.",
        confidence=confidence,
        evidence_ids=["SYN-E-2"],
    )
    assert candidate.subject_key == inactive.subject_key
    assert candidate.finding_id != inactive.finding_id
    assert {row.field: row.value for row in candidate.values} == candidate.payload


def test_status_precedence() -> None:
    tool = "vendor_discovery.find_vendors"
    assert (
        decide_envelope_status(tool, Outcome(need_ambiguous=True, eligible_count=1))[0]
        == "needs_human"
    )
    assert decide_envelope_status(tool, Outcome(eligible_count=0))[0] == "abstained"
    assert (
        decide_envelope_status(tool, Outcome(eligible_count=1, budget_exhausted=True))[0]
        == "partial"
    )
    assert decide_envelope_status(tool, Outcome(eligible_count=1))[0] == "complete"
