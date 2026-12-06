"""End-to-end hero package, multi-specialist chain, and private-mode zero-egress tests (A14)."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, ClassVar

import pytest

from amber.core.agent.pipeline import CoreOutcome, PipelineSpec
from amber.core.contract.base import SpecialistId
from amber.core.contract.envelope import HandoffRequest, OpenItem, Request
from amber.core.contract.registries import OpenItemReason
from amber.core.coordinator import ControlCommand, Coordinator
from amber.core.events import MemoryEventLog
from amber.core.specialist import SPECIALISTS, BaseSpecialist, RunContext, ToolEntry
from amber.core.wiring import load_specialists
from amber.deployment.config import load_profile_file
from amber.generator.hero import (
    HERO_GAPS,
    HERO_GENERATOR_VERSION,
    HERO_PACKAGE_ID,
    HERO_SEED,
    HERO_STATUS,
    HERO_UFGS_SECTIONS,
    HeroManifest,
    generate_hero_package,
)
from tests.fakes.receivers import RECEIVER_TASKS
from tests.integration.coordinator.harness import (
    DOC_A,
    DOC_B,
    OPERATOR,
    Completion,
    ToyWiring,
    handoff,
    request,
    toy,
)
from tests.integration.toy.toy import PIPELINE, ToySpecialist
from tests.unit.deployment.egress_fakes import Rig, external, fetch, intent

ROOT = Path(__file__).resolve().parents[2]
HERO_FIXTURES = ROOT / "fixtures" / "hero"
SEAMS = ROOT / "fixtures" / "seams"
REVIEWER_SEAM = ROOT / "fixtures" / "reviewer" / "seams" / "BL-REVIEW_REQUESTED.json"
PRIVATE_PROFILE = ROOT / "config" / "profiles" / "private.yaml"


def _tree_hashes(root: Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def test_hero_syn_dc1_gen_regenerates_deterministically(tmp_path: Path) -> None:
    run1_dir = tmp_path / "run1"
    run2_dir = tmp_path / "run2"

    m1 = generate_hero_package(run1_dir, seed=HERO_SEED)
    m2 = generate_hero_package(run2_dir, seed=HERO_SEED)

    assert m1.model_dump(mode="json") == m2.model_dump(mode="json")
    assert _tree_hashes(run1_dir) == _tree_hashes(run2_dir)

    assert m1.package_id == HERO_PACKAGE_ID
    assert m1.status == HERO_STATUS == "partial"
    assert "four 2,000 kw standby diesel generator sets" not in m1.description.lower()
    assert "quantity 1" in m1.description.lower()
    assert m1.gaps == list(HERO_GAPS)
    assert any("package_id" in gap for gap in m1.gaps)
    assert any("quantity=1" in gap for gap in m1.gaps)
    assert m1.ufgs_sections == list(HERO_UFGS_SECTIONS)
    assert m1.provenance.synthetic is True
    assert m1.provenance.generator_version == HERO_GENERATOR_VERSION
    assert m1.provenance.seed == HERO_SEED
    assert [c.specialist for c in m1.cases] == [
        "bid_leveling",
        "spec_submittal_compliance",
        "lead_time_prediction",
        "schedule_delivery_risk",
        "vendor_prequalification",
    ]
    for entry in m1.cases:
        assert entry.provenance.seed == HERO_SEED
        assert entry.documents

    with pytest.raises(ValueError, match="sealed"):
        generate_hero_package(tmp_path / "sealed_attempt", seed=HERO_SEED, split="sealed")

    committed = HeroManifest.model_validate_json(
        (HERO_FIXTURES / "hero_manifest.json").read_text(encoding="utf-8")
    )
    assert committed.package_id == HERO_PACKAGE_ID
    assert committed.status == "partial"
    assert committed.description == m1.description
    assert committed.gaps == list(HERO_GAPS)
    assert len(committed.cases) == 5
    for entry in committed.cases:
        case_dir = HERO_FIXTURES / entry.dir_rel
        assert (case_dir / "case.json").is_file()
        assert (case_dir / "request.json").is_file()
        assert (case_dir / "key.json").is_file()
        for doc in entry.documents:
            assert (case_dir / "documents" / doc.file_name).is_file()


def test_real_specialists_register_for_hero_chain() -> None:
    load_specialists()
    expected = {
        "bid_leveling": "bid_leveling.level_bids",
        "spec_submittal_compliance": "compliance.check_candidate",
        "lead_time_prediction": "lead_time.check_quote",
        "schedule_delivery_risk": "schedule_risk.run_delivery_scenarios",
        "vendor_prequalification": "prequal.assess_vendors",
        "reviewer_challenger": "reviewer.review_findings",
    }
    for sid, tool_name in expected.items():
        cls = SPECIALISTS.get(sid)
        assert cls is not None, f"missing specialist registration: {sid}"
        assert tool_name in cls.tools, f"{sid} missing hero tool {tool_name}"


def _open_item(oid: str, reason: OpenItemReason, role: str, finding_id: str) -> OpenItem:
    return OpenItem(
        open_item_id=oid,
        reason_code=reason,
        needed=f"{role} clarification required for SYN-DC1-GEN",
        from_role=role,
        question="Confirm supporting evidence in SYN-DC1-GEN submittal package.",
        answer_schema={"type": "object", "properties": {"note": {"type": "string"}}},
        blocking=False,
        deadline=None,
        finding_ids=[finding_id],
        owner_role="operator",
    )


class _HeroChainNode(ToySpecialist):
    seen_tools: ClassVar[list[str]] = []


def _hero_node(
    specialist_id: SpecialistId,
    *,
    handoffs: Sequence[HandoffRequest] = (),
    open_items: Sequence[OpenItem] = (),
) -> type[_HeroChainNode]:
    tasks = RECEIVER_TASKS[specialist_id]

    class _HeroSpecialist(_HeroChainNode):
        id: ClassVar[SpecialistId] = specialist_id
        version: ClassVar[str] = "1.0.0"
        tools: ClassVar[Mapping[str, ToolEntry]] = {
            name: ToolEntry(model, ("toy_value",), "small", f"Hero chain node ({name})")
            for name, model in tasks.items()
        }
        seen_tools: ClassVar[list[str]] = []

        def pipeline(self, tool: str) -> PipelineSpec:
            del tool
            return PIPELINE

        async def post_core(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
            type(self).seen_tools.append(tool)
            outcome.handoff_requests.extend(handoffs)
            outcome.open_items.extend(open_items)
            return await super().post_core(tool, outcome, ctx)

    _HeroSpecialist.__name__ = f"Hero_{specialist_id}"
    return _HeroSpecialist


def _load_seam_handoff(name: str) -> HandoffRequest:
    raw = json.loads((SEAMS / name).read_text(encoding="utf-8"))
    return HandoffRequest.model_validate(raw)


def _hero_registry() -> dict[str, type[_HeroChainNode]]:
    rv_task = json.loads(REVIEWER_SEAM.read_text(encoding="utf-8"))
    rv_handoff = HandoffRequest(
        target_specialist="reviewer_challenger",
        tool="reviewer.review_findings",
        task=rv_task,
        reason_code="REVIEW_REQUESTED",
        finding_ids=list(rv_task["target_finding_ids"]),
        mode="same_run",
    )
    nodes: list[type[_HeroChainNode]] = [
        _hero_node(
            "bid_leveling",
            handoffs=[
                _load_seam_handoff("BL-HO-1.json"),
                _load_seam_handoff("BL-HO-2.json"),
                _load_seam_handoff("BL-HO-3.json"),
                _load_seam_handoff("BL-HO-4.json"),
                rv_handoff,
            ],
            open_items=[
                _open_item(
                    "OI-HERO-BL-1", OpenItemReason.PLUG_BASIS_NEEDED, "bid_leveling", "F-BL-1"
                )
            ],
        ),
        _hero_node(
            "spec_submittal_compliance",
            open_items=[
                _open_item(
                    "OI-HERO-SC-1",
                    OpenItemReason.EVIDENCE_INSUFFICIENT,
                    "spec_submittal_compliance",
                    "F-SC-1",
                )
            ],
        ),
        _hero_node("lead_time_prediction"),
        _hero_node(
            "schedule_delivery_risk",
            open_items=[
                _open_item(
                    "OI-HERO-SR-1",
                    OpenItemReason.LINK_UNCONFIRMED,
                    "schedule_delivery_risk",
                    "F-SR-1",
                )
            ],
        ),
        _hero_node("vendor_prequalification"),
        _hero_node("reviewer_challenger"),
    ]
    return {cls.id: cls for cls in nodes}


def _hero_request(*, size_hint: Any = None, request_id: str = "REQ-HERO-SYN-DC1") -> Request:
    bl_req = json.loads(
        (HERO_FIXTURES / "dev" / "BL-GENSET-dev-2026" / "request.json").read_text(encoding="utf-8")
    )
    req = Request.model_validate(
        {
            "schema_version": "1.0.0",
            "request_id": request_id,
            "correlation_id": f"COR-{request_id}",
            "caller": "amber",
            "project_id": "P-SYN-DC1",
            "package_id": HERO_PACKAGE_ID,
            "document_ids": [DOC_A, DOC_B],
            "jurisdiction_profile_id": "private_us_conservative",
            "deployment_profile_id": "cloud",
            "task": bl_req["task"],
            "options": {"size_hint": size_hint},
            "access": None,
        }
    )
    return req


def test_hero_chain_routes_open_items_and_reviewer_depth() -> None:
    registry = _hero_registry()
    log = MemoryEventLog()
    coord_registry: Mapping[str, type[BaseSpecialist]] = dict(registry)
    coord = Coordinator(
        ToyWiring(),
        log=log,
        active_profile="cloud",
        registry=coord_registry,
        completion=Completion({"CS-SEAM": "sha256:" + "0" * 64}),
    )

    req = _hero_request(size_hint="large")
    env = asyncio.run(
        coord.run(
            req,
            access=OPERATOR,
            specialist="bid_leveling",
            tool="bid_leveling.level_bids",
        )
    )
    assert env.status == "needs_human"
    approved = 0
    while env.status == "needs_human":
        gates = [o for o in env.open_items if o.reason_code == "POLICY_DECISION_NEEDED"]
        assert gates, f"expected operator gate open item, got {env.open_items}"
        for gate in gates:
            approved += 1
            hid = gate.needed.rsplit(" ", 1)[-1]
            res = asyncio.run(
                coord.control(
                    ControlCommand(
                        command_id=f"CMD-HERO-GATE-{approved}",
                        command="approve_handoff",
                        args={"handoff_id": hid},
                    ),
                    actor="human:operator",
                    roles=("operator",),
                )
            )
            assert res.state == "applied"
        env = asyncio.run(
            coord.run(
                req,
                access=OPERATOR,
                specialist="bid_leveling",
                tool="bid_leveling.level_bids",
            )
        )
    assert env.status == "complete", env.errors
    assert len(env.open_items) == 3
    assert {o.reason_code for o in env.open_items} == {
        OpenItemReason.PLUG_BASIS_NEEDED,
        OpenItemReason.EVIDENCE_INSUFFICIENT,
        OpenItemReason.LINK_UNCONFIRMED,
    }
    for sid in (
        "bid_leveling",
        "spec_submittal_compliance",
        "lead_time_prediction",
        "schedule_delivery_risk",
        "vendor_prequalification",
    ):
        assert len(registry[sid].seen_tools) == 1, f"{sid} did not execute exactly once"
    assert len(registry["reviewer_challenger"].seen_tools) >= 1, (
        "reviewer_challenger did not execute"
    )

    kinds = [e.kind for e in log.list(env.run.run_id)]
    assert kinds[0] == "run.planned"
    assert kinds[-1] == "run.finished"
    assert "finding.emitted" in kinds

    # Verify depth-1 follow-up executes and depth-2 follow-up stops with an open item (R10).
    lt = toy("lead_time_prediction")
    sr = toy(
        "schedule_delivery_risk",
        handoffs=[handoff("lead_time_prediction", mode="follow_up", reason="SR-HO-1")],
    )
    bl = toy(
        "bid_leveling",
        tool="bid_leveling.level_bids",
        handoffs=[handoff("schedule_delivery_risk", mode="follow_up", reason="BL-HO-3")],
    )
    depth_registry: Mapping[str, type[BaseSpecialist]] = {s.id: s for s in (bl, sr, lt)}
    depth_coord = Coordinator(
        ToyWiring(),
        log=MemoryEventLog(),
        active_profile="cloud",
        registry=depth_registry,
    )
    first = asyncio.run(
        depth_coord.run(
            request(request_id="REQ-HERO-DEPTH", task={"label": "depth-check"}),
            access=OPERATOR,
            specialist="bid_leveling",
            tool="bid_leveling.level_bids",
        )
    )
    assert first.status == "needs_human"
    pending = next(o for o in first.open_items if o.reason_code == "POLICY_DECISION_NEEDED")
    hid = pending.needed.rsplit(" ", 1)[-1]
    res = asyncio.run(
        depth_coord.control(
            ControlCommand(
                command_id="CMD-HERO-1", command="approve_handoff", args={"handoff_id": hid}
            ),
            actor="human:operator",
            roles=("operator",),
        )
    )
    assert res.state == "applied"
    resumed = asyncio.run(
        depth_coord.run(
            request(request_id="REQ-HERO-DEPTH", task={"label": "depth-check"}),
            access=OPERATOR,
            specialist="bid_leveling",
            tool="bid_leveling.level_bids",
        )
    )
    assert resumed.status == "complete"
    assert lt.contexts == []
    assert any("depth 2" in o.needed for o in resumed.open_items)


def test_hero_private_mode_enforces_zero_egress() -> None:
    profile = load_profile_file(PRIVATE_PROFILE)
    assert profile.kind == "private"
    assert profile.allowlist == []
    assert profile.web_mode == "OFFLINE_SNAPSHOT_ONLY"
    assert profile.telemetry.otel_endpoint is None
    assert profile.telemetry.sinks == []

    rig = Rig("private")
    local_dec = asyncio.run(rig.guard.check(intent()))
    assert local_dec.decision == "allow"

    cloud_dec = asyncio.run(rig.guard.check(external()))
    assert cloud_dec.decision == "block"

    web_dec = asyncio.run(rig.guard.check(fetch()))
    assert web_dec.decision == "block"
