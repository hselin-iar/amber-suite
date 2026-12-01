from amber.core.contract.tasks.prequal import AssessVendorsTask
from amber.core.contract.tasks.vendor_discovery import VendorCandidatePayload
from amber.specialists.vendor_discovery.handoffs import build_prequal_handoff


def test_prequal_receives_ranked_active_vendors() -> None:
    data = dict(
        legal_name="Synthetic Company",
        identity_status="REGISTRY_MATCHED",
        role="INSTALLER",
        role_basis="REGISTRY_CLASS",
        evidence_completeness={"evidenced": 3, "features": ["identity", "role", "fit"]},
        anchor_precision="REGION",
        source_age_days=5,
        sort_key=[],
        legal_form="LLC",
        uei="SYNTHETIC001",
        lei="SYNTHETIC00000000001",
        sec_cik="0000000001",
        gap_finding_id="F-GAP",
        registry_refs=[
            {
                "scheme": "SOS",
                "jurisdiction": "us_va",
                "number": "SYN-001",
                "source_id": "synthetic_registry",
                "evidence_id": "E-1",
            },
            {"scheme": "SEC_CIK", "number": "0000000001"},
        ],
    )
    active = VendorCandidatePayload.model_validate(
        {**data, "company_id": "SYN-1", "rank": 2, "entity_status": "ACTIVE_PER_REGISTRY"}
    )
    inactive = VendorCandidatePayload.model_validate(
        {**data, "company_id": "SYN-2", "rank": 1, "entity_status": "INACTIVE_PER_REGISTRY"}
    )
    (handoff,) = build_prequal_handoff(
        [("F-2", inactive), ("F-1", active)], resolved_finding_ids={"SYN-1": "F-RESOLVED"}
    )
    assert handoff.mode == "same_run"
    assert handoff.finding_ids == ["F-1", "F-GAP", "F-RESOLVED"]
    task = AssessVendorsTask.model_validate(
        {**handoff.task, "criteria_set_id": "SYN-CS", "criteria_set_hash": "sha256:synthetic"}
    )
    assert [vendor.company_id for vendor in task.vendors] == ["SYN-1"]
    assert handoff.task["vendors"][0] == {
        "company_id": "SYN-1",
        "legal_name": "Synthetic Company",
        "legal_form": "LLC",
        "identifiers": {
            "registry_refs": [{"scheme": "SOS", "jurisdiction": "us_va", "number": "SYN-001"}],
            "uei": "SYNTHETIC001",
            "lei": "SYNTHETIC00000000001",
        },
        "identity_status": "REGISTRY_MATCHED",
        "entity_status": "ACTIVE_PER_REGISTRY",
        "source_finding_ids": ["F-1", "F-GAP", "F-RESOLVED"],
    }
