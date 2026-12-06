"""Track B recorded runs & control stand-ins for `tests/e2e/server.py` (DOC4 B9)."""

from __future__ import annotations

from typing import Any

from amber.core.contract.envelope import Envelope
from amber.core.events import Emitter, EventLog
from tests.e2e import console_fixtures as fx
from tests.fakes import FakeClock

SC_RUN_ID = "RUN-B9-SC"
SC_NODE_ID = "N-B9-SC"
SC_RESULT_ID = "RES-B9-SC"
SC_OPEN_ITEM_ID = "OI-B9-SC-DEV"
SC_FINDING_ID = "F-B9-SC-VER"

SR_RUN_ID = "RUN-B9-SR"
SR_NODE_ID = "N-B9-SR"
SR_RESULT_ID = "RES-B9-SR"
SR_OPEN_ITEM_ID = "OI-B9-SR-LINK"
SR_LINK_FINDING_ID = "F-B9-SR-LINK"
SR_CLASS_FINDING_ID = "F-B9-SR-CLASS"

BL_HIDDEN_RUN_ID = "RUN-B9-BL-HIDDEN"
BL_HIDDEN_RESULT_ID = "RES-B9-BL-HIDDEN"

BL_PLUG_RUN_ID = "RUN-B9-BL-PLUG"
BL_PLUG_NODE_ID = "N-B9-BL-PLUG"
BL_PLUG_RESULT_ID = "RES-B9-BL-PLUG"
BL_PLUG_OPEN_ITEM_ID = "OI-B9-BL-PLUG"
BL_PLUG_RANGE_FINDING_ID = "F-B9-BL-RNG-B"
BL_PLUG_ADJ_FINDING_ID = "F-B9-BL-ADJ-B"


def _ev_compliance() -> Envelope:
    base = fx.review_envelope()
    body = base.model_dump(mode="json")
    ev_req = dict(body["evidence"][0])
    ev_req["side"] = "requirement"
    ev_off = dict(body["evidence"][1])
    ev_off["side"] = "claim"
    body.update(
        result_id=SC_RESULT_ID,
        request_id="REQ-B9-SC",
        specialist={"id": "spec_submittal_compliance", "version": "1.0.0"},
        status="needs_human",
        summary="1 undisclosed deviation on standby_kw",
        checks_run=[
            {
                "check_id": "SC-J1-COVERAGE",
                "result": "pass",
                "location": "spec_part2",
                "message": "Part 2 covered",
            }
        ],
        evidence=[ev_req, ev_off],
        findings=[
            {
                "finding_id": "F-B9-SC-REQ",
                "type": "requirement_record",
                "subject_key": "SK-B9-SC-R1",
                "severity": "info",
                "statement": "Standby rating >= 2000 kW",
                "confidence": {
                    "kind": "extraction",
                    "method": "code",
                    "calibration": "uncalibrated",
                    "band": "high",
                },
                "evidence_ids": [ev_req["evidence_id"]],
                "payload": {
                    "requirement_id": "REQ-01",
                    "requirement_set_id": "RS-1",
                    "section": "26 32 15",
                    "article": "2.1 Generator",
                    "parameter": "standby_kw",
                    "safety_class": True,
                    "must_check": True,
                    "obligation": "required",
                    "operator": "ge",
                    "unit": "kW",
                    "value": 2000,
                    "source_kind": "spec_part2",
                    "status": "active",
                },
            },
            {
                "finding_id": SC_FINDING_ID,
                "type": "verdict_deviation_undisclosed",
                "subject_key": "SK-B9-SC-V1",
                "severity": "blocking",
                "statement": "Undisclosed shortfall (-150 kW)",
                "confidence": {
                    "kind": "judgment",
                    "method": "code",
                    "calibration": "uncalibrated",
                    "band": "high",
                },
                "evidence_ids": [ev_req["evidence_id"], ev_off["evidence_id"]],
                "freshness": "fresh",
                "dispute_state": "none",
                "payload": {
                    "pair_key": "REQ-01::ITEM-A",
                    "requirement_id": "REQ-01",
                    "requirement_set_id": "RS-1",
                    "offered_key": "ITEM-A",
                    "offered_item_id": "SYN-2000",
                    "product_id": "SYN-2000",
                    "parameter": "standby_kw",
                    "operator": "ge",
                    "verdict": "deviation_undisclosed",
                    "margin": -150,
                    "required_unit": "kW",
                    "required_value": 2000,
                    "required_condition": {},
                    "computation_id": "CMP-B9-SC-1",
                    "reason": "Undisclosed deviation",
                    "safety_class": True,
                    "must_check": True,
                },
            },
        ],
        open_items=[
            {
                "open_item_id": SC_OPEN_ITEM_ID,
                "reason_code": "DEVIATION_UNDISCLOSED",
                "owner_role": "design_professional",
                "from_role": "spec_submittal_compliance",
                "blocking": True,
                "deadline": "2026-12-10",
                "question": "Confirm Q-DEV-UND disposition",
                "needed": "disposition",
                "answer_schema": {
                    "type": "object",
                    "required": ["disposition"],
                    "properties": {"disposition": {"type": "string", "title": "Disposition"}},
                },
                "finding_ids": [SC_FINDING_ID],
            }
        ],
        review={
            "reviewer_role": "design_professional",
            "status": "REQUIRED",
            "reason_codes": ["DEVIATION_UNDISCLOSED"],
        },
        depends_on=[
            {
                "ref_id": fx.DOC_ID,
                "kind": "document",
                "version": "1",
                "content_hash": "sha-" + fx.DOC_ID,
            }
        ],
    )
    body["run"]["run_id"] = SC_RUN_ID
    return Envelope.model_validate(body)


def _ev_schedule_risk() -> Envelope:
    body = fx.review_envelope().model_dump(mode="json")
    body.update(
        result_id=SR_RESULT_ID,
        request_id="REQ-B9-SR",
        specialist={"id": "schedule_delivery_risk", "version": "1.0.0"},
        status="needs_human",
        summary="Restricted schedule with unconfirmed GEN-1 DELIVER link",
        checks_run=[
            {
                "check_id": "DCMA-01",
                "result": "fail",
                "location": "schedule",
                "message": "Open ends exceed threshold",
            }
        ],
        evidence=[],
        findings=[
            {
                "finding_id": "F-B9-SR-READ",
                "type": "schedule_read",
                "subject_key": "SK-B9-SR-READ",
                "severity": "info",
                "statement": "Read V1 schedule",
                "confidence": {
                    "kind": "extraction",
                    "method": "code",
                    "calibration": "uncalibrated",
                    "band": "high",
                },
                "evidence_ids": [],
                "payload": {
                    "schedule_document_id": "DOC-XER-B9",
                    "schedule_version_id": "SCHED-V1",
                    "data_date": "2026-12-01",
                    "activity_count": 48,
                    "relationship_count": 62,
                    "reader": "xer",
                },
            },
            {
                "finding_id": "F-B9-SR-HEALTH",
                "type": "schedule_health",
                "subject_key": "SK-B9-SR-HEALTH",
                "severity": "review",
                "statement": "Restricted schedule (DCMA-01)",
                "confidence": {
                    "kind": "extraction",
                    "method": "code",
                    "calibration": "uncalibrated",
                    "band": "high",
                },
                "evidence_ids": [],
                "payload": {
                    "schedule_version_id": "SCHED-V1",
                    "data_date": "2026-12-01",
                    "health_status": "restricted",
                    "flagged_check_ids": ["DCMA-01"],
                    "restrict_reasons": ["Open ends"],
                },
            },
            {
                "finding_id": "F-B9-SR-DCMA",
                "type": "dcma_check",
                "subject_key": "SK-B9-SR-DCMA",
                "severity": "review",
                "statement": "DCMA-01 flagged",
                "confidence": {
                    "kind": "extraction",
                    "method": "code",
                    "calibration": "uncalibrated",
                    "band": "high",
                },
                "evidence_ids": [],
                "payload": {
                    "check_id": "DCMA-01",
                    "metric_value": 12.0,
                    "threshold": 5.0,
                    "flagged": True,
                    "result": "flag",
                    "activity_refs": ["ACT-101"],
                },
            },
            {
                "finding_id": SR_LINK_FINDING_ID,
                "type": "item_link",
                "subject_key": "SK-B9-SR-LINK",
                "severity": "review",
                "statement": "Proposed weak link for GEN-1 DELIVER",
                "confidence": {
                    "kind": "match",
                    "method": "code",
                    "calibration": "uncalibrated",
                    "band": "low",
                },
                "evidence_ids": [],
                "payload": {
                    "item_id": "GEN-1",
                    "activity_ref": "ACT-DEL-GEN",
                    "chain_stage": "DELIVER",
                    "link_basis": "name_similarity_only",
                    "link_status": "proposed",
                    "alternate_activity_refs": ["ACT-ALT-GEN"],
                },
            },
            {
                "finding_id": SR_CLASS_FINDING_ID,
                "type": "delivery_risk_class",
                "subject_key": "SK-B9-SR-CLASS",
                "severity": "review",
                "statement": "Watch delivery window for GEN-1",
                "confidence": {
                    "kind": "judgment",
                    "method": "code",
                    "calibration": "uncalibrated",
                    "band": "medium",
                },
                "evidence_ids": [],
                "payload": {
                    "item_id": "GEN-1",
                    "risk_class": "watch",
                    "decision_date": "2026-12-15",
                    "rule_ids": ["SR-7"],
                },
            },
            {
                "finding_id": "F-B9-SR-FE",
                "type": "finish_effect",
                "subject_key": "SK-B9-SR-FE",
                "severity": "info",
                "statement": "Driving path ACT-DEL-GEN -> ACT-SET-GEN",
                "confidence": {
                    "kind": "judgment",
                    "method": "code",
                    "calibration": "uncalibrated",
                    "band": "high",
                },
                "evidence_ids": [],
                "payload": {
                    "item_id": "GEN-1",
                    "scenario_label": "Bidder A",
                    "percentile": "p80",
                    "finish_shift_working_days": 8,
                    "driving_path_activity_refs": ["ACT-DEL-GEN", "ACT-SET-GEN"],
                },
            },
            {
                "finding_id": "F-B9-SR-SCEN",
                "type": "scenario_result",
                "subject_key": "SK-B9-SR-SCEN",
                "severity": "review",
                "statement": "Bidder A stated delivery",
                "confidence": {
                    "kind": "judgment",
                    "method": "code",
                    "calibration": "uncalibrated",
                    "band": "medium",
                },
                "evidence_ids": [],
                "payload": {
                    "scenario_label": "Bidder A",
                    "item_id": "GEN-1",
                    "risk_class": "watch",
                    "finish_shift_p50_wd": 2,
                    "finish_shift_p80_wd": 8,
                    "clock_start_used": "PO_PLACED",
                    "clock_variant": "stated",
                    "column_basis": "claim_range",
                    "prequal_screen_result": "criteria_met",
                    "prequal_valid_until": "2027-01-01",
                },
            },
            {
                "finding_id": "F-B9-SR-SRA",
                "type": "risk_analysis",
                "subject_key": "SK-B9-SR-SRA",
                "severity": "info",
                "statement": "Monte Carlo SRA",
                "confidence": {
                    "kind": "judgment",
                    "method": "code",
                    "calibration": "uncalibrated",
                    "band": "high",
                },
                "evidence_ids": [],
                "payload": {
                    "computation_id": "CMP-B9-SR-SRA",
                    "finish_p50_date": "2027-08-01",
                    "finish_p80_date": "2027-09-01",
                    "iterations": 1000,
                    "seed": 42,
                    "sensitivity_delta_p80_wd": 4,
                    "shape_sensitive": True,
                    "criticality_index": {"GEN-1": 0.42},
                },
            },
        ],
        open_items=[
            {
                "open_item_id": SR_OPEN_ITEM_ID,
                "reason_code": "LINK_UNCONFIRMED",
                "owner_role": "project_controls",
                "from_role": "schedule_delivery_risk",
                "blocking": False,
                "deadline": "2026-12-12",
                "question": "Confirm GEN-1 DELIVER schedule link",
                "needed": "LinkConfirmationDecision",
                "answer_schema": {
                    "type": "object",
                    "required": ["activity_ref"],
                    "properties": {"activity_ref": {"type": "string", "title": "Activity ref"}},
                },
                "finding_ids": [SR_LINK_FINDING_ID],
            }
        ],
        review={
            "reviewer_role": "project_controls",
            "status": "REQUIRED",
            "reason_codes": ["LINK_UNCONFIRMED"],
        },
    )
    body["run"]["run_id"] = SR_RUN_ID
    return Envelope.model_validate(body)


def _ev_bl_hidden() -> Envelope:
    body = fx.review_envelope().model_dump(mode="json")
    body.update(
        result_id=BL_HIDDEN_RESULT_ID,
        request_id="REQ-B9-BL-H",
        specialist={"id": "bid_leveling", "version": "1.0.0"},
        status="complete",
        summary="1 bidder (prices redacted)",
        checks_run=[
            {
                "check_id": "BL-CANARY",
                "result": "pass",
                "location": "isolation",
                "message": "isolated",
            }
        ],
        evidence=[],
        findings=[
            {
                "finding_id": "F-B9-BL-RNG-H",
                "type": "leveled_range",
                "subject_key": "SK-B9-BL-RNG-H",
                "severity": "info",
                "statement": "[REDACTED:price]",
                "confidence": {
                    "kind": "judgment",
                    "method": "code",
                    "calibration": "uncalibrated",
                    "band": "high",
                },
                "evidence_ids": [],
                "values": [{"field": "leveled_low_amount", "status": "missing", "value": None}],
                "freshness": "fresh",
                "payload": {
                    "package_id": "PKG-1",
                    "bidder_id": "BID-A",
                    "bidder_state": "levelable",
                    "holds": [],
                    "currency": "USD",
                    "computation_id": "CMP-B9-BL-H",
                    "range_open": False,
                    "unpriced_line_count": 0,
                    "base_price_amount": "[REDACTED:price]",
                    "stated_adjustment_amount": "[REDACTED:price]",
                    "estimated_adjustment_low_amount": "[REDACTED:price]",
                    "estimated_adjustment_high_amount": "[REDACTED:price]",
                    "leveled_low_amount": "[REDACTED:price]",
                    "leveled_high_amount": "[REDACTED:price]",
                },
            }
        ],
        open_items=[],
        review={"reviewer_role": None, "status": "NOT_REQUIRED"},
    )
    body["run"]["run_id"] = BL_HIDDEN_RUN_ID
    return Envelope.model_validate(body)


def _ev_bl_plug() -> Envelope:
    body = fx.review_envelope().model_dump(mode="json")
    body.update(
        result_id=BL_PLUG_RESULT_ID,
        request_id="REQ-B9-BL-P",
        specialist={"id": "bid_leveling", "version": "1.0.0"},
        status="needs_human",
        summary="BID-B provisional pending P4 plug basis",
        checks_run=[
            {
                "check_id": "BL-CANARY",
                "result": "pass",
                "location": "isolation",
                "message": "isolated",
            }
        ],
        evidence=[],
        findings=[
            {
                "finding_id": "F-B9-BL-MAP-B",
                "type": "line_mapping",
                "subject_key": "SK-B9-BL-MAP-B",
                "severity": "info",
                "statement": "Mapped switchboard line L-1",
                "confidence": {
                    "kind": "match",
                    "method": "code",
                    "calibration": "uncalibrated",
                    "band": "high",
                },
                "evidence_ids": [],
                "payload": {
                    "package_id": "PKG-1",
                    "bidder_id": "BID-B",
                    "baseline_line_id": "L-1",
                    "mapping_status": "included",
                    "agreement": "exact",
                },
            },
            {
                "finding_id": BL_PLUG_ADJ_FINDING_ID,
                "type": "adjustment",
                "subject_key": "SK-B9-BL-ADJ-B",
                "severity": "review",
                "statement": "P4 plug pending on L-2",
                "confidence": {
                    "kind": "judgment",
                    "method": "code",
                    "calibration": "uncalibrated",
                    "band": "medium",
                },
                "evidence_ids": [],
                "payload": {
                    "package_id": "PKG-1",
                    "bidder_id": "BID-B",
                    "baseline_line_id": "L-2",
                    "bucket": "estimated",
                    "computation_id": "CMP-B9-BL-B",
                    "currency": "USD",
                    "low_amount": 10000,
                    "high_amount": 20000,
                    "plug_basis": "P4_human",
                },
            },
            {
                "finding_id": BL_PLUG_RANGE_FINDING_ID,
                "type": "leveled_range",
                "subject_key": "SK-B9-BL-RNG-B",
                "severity": "review",
                "statement": "BID-B leveled range provisional",
                "confidence": {
                    "kind": "judgment",
                    "method": "code",
                    "calibration": "uncalibrated",
                    "band": "medium",
                },
                "evidence_ids": [],
                "freshness": "fresh",
                "payload": {
                    "package_id": "PKG-1",
                    "bidder_id": "BID-B",
                    "bidder_state": "provisional",
                    "holds": ["BL-4"],
                    "currency": "USD",
                    "computation_id": "CMP-B9-BL-B",
                    "range_open": True,
                    "unpriced_line_count": 1,
                    "base_price_amount": 100000,
                    "stated_adjustment_amount": 0,
                    "estimated_adjustment_low_amount": 10000,
                    "estimated_adjustment_high_amount": 20000,
                    "leveled_low_amount": 110000,
                    "leveled_high_amount": 120000,
                    "adjustment_finding_ids": [BL_PLUG_ADJ_FINDING_ID],
                },
            },
            {
                "finding_id": "F-B9-BL-ORD-B",
                "type": "ordering_statement",
                "subject_key": "SK-B9-BL-ORD-B",
                "severity": "review",
                "statement": "Too close to call",
                "confidence": {
                    "kind": "judgment",
                    "method": "code",
                    "calibration": "uncalibrated",
                    "band": "high",
                },
                "evidence_ids": [],
                "payload": {"package_id": "PKG-1", "ordering": "too_close_to_call", "pairs": []},
            },
        ],
        open_items=[
            {
                "open_item_id": BL_PLUG_OPEN_ITEM_ID,
                "reason_code": "PLUG_BASIS_NEEDED",
                "owner_role": "estimator",
                "from_role": "bid_leveling",
                "blocking": True,
                "deadline": "2026-12-10",
                "question": "Supply P4 plug basis for unpriced switchboard line",
                "needed": "plug_basis",
                "answer_schema": {
                    "type": "object",
                    "required": ["plug_basis"],
                    "properties": {"plug_basis": {"type": "string", "title": "Plug basis"}},
                },
                "finding_ids": [BL_PLUG_RANGE_FINDING_ID],
            }
        ],
        review={
            "reviewer_role": "estimator",
            "status": "REQUIRED",
            "reason_codes": ["PLUG_BASIS_NEEDED"],
        },
    )
    body["run"]["run_id"] = BL_PLUG_RUN_ID
    return Envelope.model_validate(body)


def _seed_events(log: EventLog, env: Envelope, node_id: str, tool: str) -> None:
    clock = FakeClock()
    run = Emitter.for_run(
        log,
        run_id=env.run.run_id,
        request_id=env.request_id,
        correlation_id=env.correlation_id,
        scope_id="S-B9",
        clock=clock,
    )
    budget = {"tools": 10, "tokens": 100000, "wall_ms": 600000, "cost": None}
    spec = env.specialist.id
    run.emit(
        "run.planned",
        {
            "nodes": [
                {
                    "node_id": node_id,
                    "specialist": spec,
                    "tool": tool,
                    "budget_max": budget,
                    "depends_on": [],
                }
            ],
            "edges": [],
            "size": "small",
            "budgets": {"small": budget},
        },
    )
    run.emit(
        "run.started",
        {"deployment_profile_id": "cloud", "mode": "pipeline", "profile_hash": "c" * 64},
    )
    node = run.child(node_id=node_id, specialist=spec)
    for f in env.findings:
        node.emit(
            "finding.emitted",
            {
                "finding_id": f.finding_id,
                "finding_ref": f"{env.result_id}#{f.finding_id}",
                "evidence_ids": list(f.evidence_ids),
                "producing_step_ids": ["ST-1"],
            },
        )
    if spec == "schedule_delivery_risk":
        node.emit(
            "gate.fired",
            {"rule_id": "SR-7", "effect": "needs_human", "finding_ids": [SR_CLASS_FINDING_ID]},
        )
    for oi in env.open_items:
        node.emit(
            "open_item.created",
            {
                "open_item_id": oi.open_item_id,
                "reason_code": oi.reason_code,
                "deadline": oi.deadline,
                "answer_schema": oi.answer_schema,
                "owner_role": oi.owner_role,
                "blocking": oi.blocking,
                "finding_ids": list(oi.finding_ids),
            },
        )
    run.emit("run.finished", {"status": env.status})


def preload_track_b(log: EventLog, recorded: dict[str, Envelope]) -> dict[str, dict[str, Any]]:
    """Preload all Track B panel e2e envelopes & events onto the real coordinator log."""
    configs: tuple[tuple[Envelope, str, str, list[str]], ...] = (
        (_ev_compliance(), SC_NODE_ID, "compliance.check_submittal", [SC_FINDING_ID]),
        (
            _ev_schedule_risk(),
            SR_NODE_ID,
            "schedule_risk.assess_delivery_risk",
            [SR_CLASS_FINDING_ID],
        ),
        (_ev_bl_hidden(), "N-B9-BL-H", "bid_leveling.level_bids", ["F-B9-BL-RNG-H"]),
        (_ev_bl_plug(), BL_PLUG_NODE_ID, "bid_leveling.level_bids", [BL_PLUG_RANGE_FINDING_ID]),
    )
    meta: dict[str, dict[str, Any]] = {}
    for env, node_id, tool, rev_targets in configs:
        recorded[env.result_id] = env
        _seed_events(log, env, node_id, tool)
        meta[env.run.run_id] = {
            "env": env,
            "node_id": node_id,
            "revision_targets": rev_targets,
        }
    return meta


def emit_open_item_answer(log: EventLog, meta: dict[str, Any], open_item_id: str) -> str:
    env: Envelope = meta["env"]
    node_id: str = meta["node_id"]
    target = next(
        (
            oi.finding_ids[0]
            for oi in env.open_items
            if oi.open_item_id == open_item_id and oi.finding_ids
        ),
        env.findings[0].finding_id,
    )
    decision_id = "HD-" + open_item_id
    run = Emitter.for_run(
        log,
        run_id=env.run.run_id,
        request_id=env.request_id,
        correlation_id=env.correlation_id,
        scope_id="S-B9",
        clock=FakeClock(),
    )
    human = run.child(actor="human:e2e", span="answer")
    node = run.child(node_id=node_id, specialist=env.specialist.id)
    human.emit("open_item.answered", {"open_item_id": open_item_id, "decision_id": decision_id})
    human.emit("decision.recorded", {"decision_id": decision_id, "kind": "open_item_answer"})
    cause = {"kind": "decision", "ref": decision_id, "version_hash": "d" * 64}
    node.emit(
        "finding.stale",
        {
            "finding_id": target,
            "freshness_from": "fresh",
            "freshness_to": "stale",
            "cause": cause,
            "via": [open_item_id],
        },
    )
    node.emit(
        "finding.recomputed",
        {
            "finding_id": target,
            "early_cutoff": False,
            "output_hash_before": "a" * 64,
            "output_hash_after": "b" * 64,
        },
    )
    node.emit(
        "finding.stale",
        {
            "finding_id": target,
            "freshness_from": "stale",
            "freshness_to": "fresh",
            "cause": cause,
            "via": [open_item_id],
        },
    )
    return decision_id


def emit_inject_revision(log: EventLog, meta: dict[str, Any], addendum_ref: str = "REV-2") -> None:
    env: Envelope = meta["env"]
    node_id: str = meta["node_id"]
    run = Emitter.for_run(
        log,
        run_id=env.run.run_id,
        request_id=env.request_id,
        correlation_id=env.correlation_id,
        scope_id="S-B9",
        clock=FakeClock(),
    )
    node = run.child(node_id=node_id, specialist=env.specialist.id)
    node.emit(
        "revision.diffed",
        {
            "addendum_ref": addendum_ref,
            "summary": f"Injected document revision {addendum_ref}",
        },
    )
    cause = {"kind": "document", "ref": addendum_ref, "version_hash": "r" * 64}
    for fid in meta["revision_targets"]:
        node.emit(
            "finding.stale",
            {
                "finding_id": fid,
                "freshness_from": "fresh",
                "freshness_to": "stale",
                "cause": cause,
                "via": [addendum_ref],
            },
        )
