"""Pre-qualification seams with vendor_discovery: VD-HO-1 and PQ-HO-2 (DOC4 C9)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

from amber.core.contract import Region
from amber.core.contract.tasks.prequal import (
    AssessVendorsTask,
    ScreenCounts,
    ScreenResult,
    TradeScope,
    VendorScreenSummaryPayload,
)
from amber.core.contract.tasks.vendor_discovery import (
    EntityStatus,
    FindVendorsTask,
    IdentityStatus,
    PrequalVendorIdentifiers,
    PrequalVendorRef,
)
from amber.core.coordinator import ControlCommand
from amber.specialists.prequal.domain.size_band import SizeBandCfg
from amber.specialists.prequal.handoffs import build_discovery_followup
from amber.specialists.prequal.models import CriteriaSet
from amber.specialists.prequal.specialist import PrequalSpecialist
from tests.integration.coordinator.harness import OPERATOR, coordinator, request, toy

_CS = CriteriaSet(
    criteria_set_id="CS-PQ-1",
    package_id="PKG-1",
    version=1,
    policy_profile_id="prequal_default_us",
    policy_profile_hash="sha256:" + "a" * 64,
    jurisdiction_profile_id="us_federal_default",
    work_states=("VA",),
    package_value_usd=Decimal("2500000"),
    naics_code="238210",
    trade_scope=TradeScope(
        csi_sections=["26 32 13"],
        trade_codes=["ELECTRICAL"],
        work_states=["VA"],
    ),
    criteria=(),
    source_document_hashes={},
    restricted_templates={},
    frozen_at=datetime(2026, 11, 20, 9, 0, tzinfo=UTC),
    hash="sha256:" + "b" * 64,
    created_by_result_id="RES-CS-1",
)


def test_vd_ho_1_vendor_ref_validates_in_assess_vendors_across_status_variants() -> None:
    vd_refs = [
        PrequalVendorRef(
            company_id="CMP-CONFLICT",
            legal_name="Conflict Electric LLC",
            identity_status=IdentityStatus.CONFLICT,
            entity_status=EntityStatus.ACTIVE_PER_REGISTRY.value,
            identifiers=PrequalVendorIdentifiers(),
            source_finding_ids=["F-VD-1"],
        ),
        PrequalVendorRef(
            company_id="CMP-INACTIVE",
            legal_name="Inactive Supply Inc",
            identity_status=IdentityStatus.MULTI_SOURCE_CONFIRMED,
            entity_status=EntityStatus.INACTIVE_PER_REGISTRY.value,
            identifiers=PrequalVendorIdentifiers(),
            source_finding_ids=["F-VD-2"],
        ),
        PrequalVendorRef(
            company_id="CMP-NODOCS",
            legal_name="Missing Docs Corp",
            identity_status=IdentityStatus.UNVERIFIED,
            entity_status=EntityStatus.STATUS_UNKNOWN.value,
            identifiers=PrequalVendorIdentifiers(),
            source_finding_ids=[],
        ),
    ]
    task = AssessVendorsTask.model_validate(
        {
            "criteria_set_id": "CS-PQ-1",
            "criteria_set_hash": "sha256:" + "b" * 64,
            "vendors": [v.model_dump(mode="json", exclude_none=True) for v in vd_refs],
            "candidate_floor": 2,
            "candidate_region": {"country": "US", "iso_3166_2": "US-VA"},
        }
    )
    assert [v.company_id for v in task.vendors] == ["CMP-CONFLICT", "CMP-INACTIVE", "CMP-NODOCS"]
    assert task.vendors[0].document_ids == []


def test_pq_ho_2_emits_strict_follow_up_without_criteria_set_id_or_context() -> None:
    screen_fail = VendorScreenSummaryPayload(
        criteria_set_id="CS-PQ-1",
        company_id="CMP-1",
        screen_result=ScreenResult.criterion_failed,
        counts=ScreenCounts(not_met=1),
        valid_until=None,
        criteria_set_hash="sha256:" + "b" * 64,
    )
    handoff = build_discovery_followup(
        [screen_fail],
        _CS,
        anchor=Region(country="US", iso_3166_2="US-VA"),
        candidate_floor=2,
        size_bands=SizeBandCfg(Decimal("1000000"), Decimal("5000000"), Decimal("25000000")),
    )
    assert handoff is not None
    assert handoff.target_specialist == "vendor_discovery"
    assert handoff.tool == "vendor_discovery.find_vendors"
    assert handoff.mode == "follow_up"
    assert handoff.reason_code == "PQ-HO-2"
    assert "criteria_set_id" not in handoff.task
    assert "context" not in handoff.task
    parsed = FindVendorsTask.model_validate(handoff.task)
    assert parsed.need.kind == "TRADE"
    assert parsed.need.trade_code == "ELECTRICAL"
    assert parsed.need.size_band == "USD_1M_5M"
    assert parsed.region.radius_km == Decimal("160")
    assert parsed.roles == ["SUBCONTRACTOR", "INSTALLER"]
    assert parsed.exclude_company_ids == ["CMP-1"]

    # When usable meets floor, no follow-up is emitted.
    screen_met = VendorScreenSummaryPayload(
        criteria_set_id="CS-PQ-1",
        company_id="CMP-2",
        screen_result=ScreenResult.criteria_met,
        counts=ScreenCounts(met=2),
        valid_until=None,
        criteria_set_hash="sha256:" + "b" * 64,
    )
    assert (
        build_discovery_followup(
            [screen_met],
            _CS,
            anchor=Region(country="US", iso_3166_2="US-VA"),
            candidate_floor=1,
        )
        is None
    )


def test_pq_ho_2_routes_through_coordinator_and_stops_at_depth_1() -> None:
    screen_fail = VendorScreenSummaryPayload(
        criteria_set_id="CS-PQ-1",
        company_id="CMP-1",
        screen_result=ScreenResult.criterion_failed,
        counts=ScreenCounts(not_met=1),
        valid_until=None,
        criteria_set_hash="sha256:" + "b" * 64,
    )
    pq_ho_2 = build_discovery_followup(
        [screen_fail],
        _CS,
        anchor=Region(country="US", iso_3166_2="US-VA"),
        candidate_floor=2,
    )
    assert pq_ho_2 is not None
    assert PrequalSpecialist.id == "vendor_prequalification"
    pq = toy(
        "vendor_prequalification",
        tool="prequal.assess_vendors",
        handoffs=[pq_ho_2],
    )
    vd = toy(
        "vendor_discovery",
        tool="vendor_discovery.find_vendors",
        handoffs=[pq_ho_2],
    )
    vd.tools = {
        "vendor_discovery.find_vendors": pq.tools["prequal.assess_vendors"].__class__(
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
                command_id="CMD-PQ-FU",
                command="approve_handoff",
                args={"handoff_id": hid},
            ),
            actor="human:op",
            roles=("operator",),
        )
    )
    assert res.state == "applied"
