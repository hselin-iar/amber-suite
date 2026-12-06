"""Vendor discovery VD-HO-1 outbound seam tests (DOC3-VD §P.2.7, §P.14, DOC4 C9)."""

from __future__ import annotations

from amber.core.contract.tasks.prequal import AssessVendorsTask
from amber.core.contract.tasks.vendor_discovery import (
    Completeness,
    EntityStatus,
    PrequalVendorRef,
    RegistryRefOut,
    Role,
    RoleBasis,
    VendorCandidatePayload,
)
from amber.specialists.vendor_discovery.handoffs import build_prequal_handoff


def _candidate(
    idx: int,
    *,
    entity_status: EntityStatus = EntityStatus.ACTIVE_PER_REGISTRY,
    gap_finding_id: str | None = None,
) -> tuple[str, VendorCandidatePayload]:
    cid = f"CMP-VD-{idx:03d}"
    return (
        f"F-VD-{idx:03d}",
        VendorCandidatePayload(
            company_id=cid,
            legal_name=f"Synthetic Vendor {idx} LLC",
            legal_form="LLC",
            registry_refs=[
                RegistryRefOut(scheme="SOS", jurisdiction="us_va", number=f"VA-{idx:04d}"),
                RegistryRefOut(scheme="CAGE", jurisdiction="us", number=f"CAGE{idx}"),
            ],
            uei=f"UEI{idx:09d}",
            identity_status="MULTI_SOURCE_CONFIRMED",
            entity_status=entity_status,
            role=Role.SUBCONTRACTOR,
            role_basis=RoleBasis.REGISTRY_CLASS,
            anchor_precision="POSTAL",
            evidence_completeness=Completeness(
                evidenced=4,
                features=["identity", "role", "fit", "location"],
            ),
            source_age_days=12,
            rank=idx,
            sort_key=[f"{idx:04d}", cid],
            gap_finding_id=gap_finding_id,
        ),
    )


def test_vd_ho_1_batches_at_25_excludes_inactive_and_validates_prequal_contract() -> None:
    rows = [_candidate(i, gap_finding_id=f"F-GAP-{i}") for i in range(1, 28)]
    rows.append(_candidate(99, entity_status=EntityStatus.INACTIVE_PER_REGISTRY))

    handoffs = build_prequal_handoff(rows, resolved_finding_ids={"CMP-VD-001": "F-RES-001"})
    assert len(handoffs) == 2
    counts = [len(h.task["vendors"]) for h in handoffs]
    assert counts == [25, 2]
    all_ids = [v["company_id"] for h in handoffs for v in h.task["vendors"]]
    assert "CMP-VD-099" not in all_ids

    for h in handoffs:
        assert h.target_specialist == "vendor_prequalification"
        assert h.tool == "prequal.assess_vendors"
        assert h.mode == "same_run"
        assert h.reason_code == "VD-HO-1"
        parsed = AssessVendorsTask.model_validate(
            {
                **h.task,
                "criteria_set_id": "CS-1",
                "criteria_set_hash": "sha256:" + "a" * 64,
            }
        )
        assert len(parsed.vendors) in {2, 25}

    first_vendor = PrequalVendorRef.model_validate(handoffs[0].task["vendors"][0])
    assert first_vendor.company_id == "CMP-VD-001"
    assert first_vendor.source_finding_ids == ["F-VD-001", "F-GAP-1", "F-RES-001"]
