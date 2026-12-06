"""Coordinator PQ-HO-2 follow-up child run emitting VD-HO-1 inside depth 1 (DOC4 C9)."""

from __future__ import annotations

import asyncio

from amber.core.agent import CoreOutcome
from amber.core.contract import Confidence, Evidence, EvidenceSide, EvidenceTier, Finding, Locator
from amber.core.contract.envelope import HandoffRequest
from amber.core.contract.ids import finding_id, subject_key
from amber.core.contract.shared_types import Region
from amber.core.contract.tasks.prequal import AssessVendorsTask, VendorRef
from amber.core.contract.tasks.vendor_discovery import (
    Completeness,
    EntityStatus,
    FindVendorsTask,
    Need,
    RegionSpec,
    Role,
    RoleBasis,
    VendorCandidatePayload,
)
from amber.core.coordinator import ControlCommand
from amber.core.specialist import RunContext, ToolEntry
from amber.specialists.vendor_discovery.specialist import VendorDiscoverySpecialist
from tests.integration.coordinator.harness import OPERATOR, coordinator, request, toy


def _vd_candidate_outcome() -> tuple[Finding, Evidence]:
    ev = Evidence(
        evidence_id="EV-VD-CH-1",
        tier=EvidenceTier.DOCUMENT_TEXT,
        side=EvidenceSide.CLAIM,
        document_id="D-A",
        document_version_hash="vh-ch-1",
        locator=Locator(page=1, bbox=None, char_span=(0, 12)),
        content_hash="ch-vd-1",
        quote="Anchor Electric Co",
        verified=True,
    )
    payload = VendorCandidatePayload(
        company_id="CMP-CH-1",
        legal_name="Anchor Electric Co LLC",
        identity_status="REGISTRY_MATCHED",
        entity_status=EntityStatus.ACTIVE_PER_REGISTRY,
        role=Role.SUBCONTRACTOR,
        role_basis=RoleBasis.REGISTRY_CLASS,
        anchor_precision="POSTAL",
        evidence_completeness=Completeness(
            evidenced=4,
            features=["identity", "role", "fit", "location"],
        ),
        source_age_days=5,
        rank=1,
        sort_key=["0001", "CMP-CH-1"],
    )
    subj = {"company_id": "CMP-CH-1"}
    finding = Finding(
        finding_id=finding_id("vendor_discovery.vendor_candidate", subj, [ev.evidence_id]),
        subject_key=subject_key("company", subj),
        type="vendor_discovery.vendor_candidate",
        statement="Registry verified electrical subcontractor.",
        severity="info",
        evidence_ids=[ev.evidence_id],
        payload=payload.model_dump(mode="json"),
        confidence=Confidence(
            band="high", kind="judgment", calibration="uncalibrated", method="vd.match"
        ),
    )
    return finding, ev


def test_vd_assemble_emits_vd_ho_1_same_run_even_inside_depth_1_pq_child() -> None:
    finding, ev = _vd_candidate_outcome()
    task = FindVendorsTask(
        need=Need(kind="TRADE", trade_code="ELECTRICAL", scope_summary="Electrical sub"),
        region=RegionSpec(anchor=Region(country="US", iso_3166_2="US-VA")),
        roles=["SUBCONTRACTOR"],
    )
    outcome = CoreOutcome(findings=[finding], evidence={ev.evidence_id: ev}, data=task)
    pq_ho_2 = HandoffRequest(
        target_specialist="vendor_discovery",
        tool="vendor_discovery.find_vendors",
        mode="follow_up",
        reason_code="PQ-HO-2",
        task=task.model_dump(mode="json", exclude_none=True, exclude={"context"}),
        finding_ids=["F-SUM-1"],
    )
    pq = toy("vendor_prequalification", tool="prequal.assess_vendors", handoffs=[pq_ho_2])
    vd = toy("vendor_discovery", tool="vendor_discovery.find_vendors")
    vd.tools = {
        "vendor_discovery.find_vendors": ToolEntry(
            FindVendorsTask,
            ("vendor_discovery.vendor_candidate",),
            "small",
            "Find vendors stub.",
        )
    }
    coord, _ = coordinator(pq, vd)

    first = asyncio.run(
        coord.run(
            request(),
            access=OPERATOR,
            specialist="vendor_prequalification",
            tool="prequal.assess_vendors",
        )
    )
    assert first.status == "needs_human"
    (oi,) = [o for o in first.open_items if o.reason_code == "POLICY_DECISION_NEEDED"]
    hid = oi.needed.rsplit(" ", 1)[-1]
    res = asyncio.run(
        coord.control(
            ControlCommand(
                command_id="CMD-VD-CHILD",
                command="approve_handoff",
                args={"handoff_id": hid},
            ),
            actor="human:op",
            roles=("operator",),
        )
    )
    assert res.state == "applied"
    asyncio.run(
        coord.run(
            request(),
            access=OPERATOR,
            specialist="vendor_prequalification",
            tool="prequal.assess_vendors",
        )
    )

    child_ctx: RunContext = vd.contexts[0]
    assert child_ctx.depth == 1
    env = VendorDiscoverySpecialist().assemble("vendor_discovery.find_vendors", outcome, child_ctx)
    vd_ho_1 = [h for h in env.handoff_requests if h.reason_code == "VD-HO-1"]
    assert len(vd_ho_1) == 1
    assert vd_ho_1[0].mode == "same_run"
    assert [VendorRef.model_validate(v).company_id for v in vd_ho_1[0].task["vendors"]] == [
        "CMP-CH-1"
    ]
    parsed = AssessVendorsTask.model_validate(
        {
            **vd_ho_1[0].task,
            "criteria_set_id": "CS-1",
            "criteria_set_hash": "sha256:" + "a" * 64,
        }
    )
    assert len(parsed.vendors) == 1
