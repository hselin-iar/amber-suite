"""The console's recorded review run (A11): events written through the real `Emitter`, folded by
the real reducer, and an `Envelope` validated by the contract.

It stands in for what A8 does not serve yet (DOC4 A11 STUB/MOCK STRATEGY): a finding whose
evidence carries a bbox on a real synthetic PDF (`fixtures/ingest/table60.pdf`), an open item with
an `answer_schema`, and the events that follow an answer (`open_item.answered`,
`decision.recorded`, `finding.stale`, `finding.recomputed`). The coordinator has no
`answer_open_item` control and no document-page route yet, so the e2e server
(`tests/e2e/server.py`) replays `answer_events` when the console posts an answer.

    uv run python -m tests.e2e.console_fixtures     # writes the shared fixtures below

Writes `fixtures/events/console_review.json` (`{"events", "state"}`, folded by
`core/events/reducer.py`, so both reducer golden tests read it) and
`fixtures/events/console/console_review.envelope.json`.
"""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pdfplumber

from amber.core.contract.envelope import Envelope
from amber.core.contract.events import RunEvent
from amber.core.contract.ids import digest26, evidence_id, finding_id, subject_key
from amber.core.events import Emitter, EventLog, MemoryEventLog, fold
from tests.fakes import FakeClock
from tests.integration.coordinator.demo import LEVEL_BIDS, build
from tests.integration.coordinator.harness import OPERATOR, request

ROOT = Path(__file__).resolve().parents[2]
EVENTS = ROOT / "fixtures" / "events"
PDF = ROOT / "fixtures" / "ingest" / "table60.pdf"
DOC_ID = "D-SYN-TABLE60"
"""Document id the review run cites; the e2e server serves `PDF` under it."""

RUN_ID = "RUN-" + digest26(["console", "review"])
NODE_ID = "N-" + digest26(["console", "review", "bid_leveling"])
OPEN_ITEM_ID = "OI-" + digest26(["console", "review", "qty"])
DECISION_ID = "HD-" + digest26(["console", "review", "qty", "answer"])
SCOPE = "S-A"
TOOL = "bid_leveling.read_value"

ANSWER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "title": "Which quantity should line 7 carry?",
    "required": ["quantity_basis"],
    "properties": {
        "quantity_basis": {
            "type": "string",
            "title": "Quantity basis",
            "oneOf": [
                {"const": "as_printed", "title": "As printed (0.15)"},
                {"const": "from_amount", "title": "Back out from the amount"},
                {"const": "ask_bidder", "title": "Ask the bidder"},
            ],
        },
        "note": {"type": "string", "title": "Note for the record"},
    },
}


def _line(text_prefix: str) -> tuple[str, tuple[float, float, float, float]]:
    """The text line starting with `text_prefix` on page 1 and its bbox (PDF points, top-left)."""
    with pdfplumber.open(PDF) as pdf:
        for line in pdf.pages[0].extract_text_lines():
            if str(line["text"]).startswith(text_prefix):
                box = (
                    round(float(line["x0"]), 1),
                    round(float(line["top"]), 1),
                    round(float(line["x1"]), 1),
                    round(float(line["bottom"]), 1),
                )
                return str(line["text"]), box
    raise LookupError(text_prefix)


def _evidence(prefix: str, row: int) -> dict[str, Any]:
    quote, bbox = _line(prefix)
    return {
        "evidence_id": evidence_id([DOC_ID, 1, quote]),
        "tier": "document_table",
        "side": "bid",
        "document_id": DOC_ID,
        "document_version_hash": "sha-" + DOC_ID,
        "locator": {"page": 1, "bbox": list(bbox), "table_id": "T1", "row": row, "col": None},
        "content_hash": "c-" + DOC_ID,
        "quote": quote,
        "verified": True,
        "verifier_log": {
            "V1": "pass: quote found at locator",
            "V2": "pass: exact text match",
            "V3": "pass: numbers match",
            "V4": "skipped: no unit",
            "V5": "skipped: no checker reachable",
        },
    }


def _base_envelope() -> dict[str, Any]:
    """A real toy envelope from the coordinator (every field the contract needs)."""
    coord, _ = build()
    env = asyncio.run(
        coord.run(
            request(task={"label": "console"}, size_hint="small"),
            access=OPERATOR,
            specialist="bid_leveling",
            tool=LEVEL_BIDS,
        )
    )
    return env.model_dump(mode="json")


def review_envelope() -> Envelope:
    body = _base_envelope()
    ev4, ev7 = _evidence("4 SYN-ITEM-004", 4), _evidence("7 SYN-ITEM-007", 7)
    findings: list[dict[str, Any]] = []
    for ev, item, statement, severity in (
        (ev4, "SYN-ITEM-004", "Line 4 reads as printed (synthetic toy finding)", "info"),
        (ev7, "SYN-ITEM-007", "Line 7 quantity needs a human reading (synthetic)", "review"),
    ):
        subject = {"document_id": DOC_ID, "line": item}
        findings.append(
            {
                "finding_id": finding_id("toy_value", subject, [ev["evidence_id"]]),
                "subject_key": subject_key("toy", subject),
                "type": "toy_value",
                "statement": statement,
                "severity": severity,
                "values": [
                    {
                        "field": "line",
                        "value": ev["quote"],
                        "status": "ok",
                        "evidence_ids": [ev["evidence_id"]],
                    }
                ],
                "confidence": {
                    "band": "high",
                    "kind": "extraction",
                    "calibration": "uncalibrated",
                    "method": "toy.code",
                },
                "evidence_ids": [ev["evidence_id"]],
            }
        )
    body.update(
        result_id="R-" + digest26(["console", "review", "result"]),
        status="needs_human",
        summary="Synthetic review run: 2 finding(s), 1 open item(s); status needs_human.",
        findings=findings,
        evidence=[ev4, ev7],
        open_items=[
            {
                "open_item_id": OPEN_ITEM_ID,
                "reason_code": "VALUE_CONFLICT",
                "needed": "the quantity basis for line 7",
                "from_role": "bid_leveling",
                "question": "Line 7 prints quantity 0.15. Which quantity should it carry?",
                "answer_schema": ANSWER_SCHEMA,
                "blocking": True,
                "deadline": "2026-12-04",
                "finding_ids": [findings[1]["finding_id"]],
                "owner_role": "estimator",
            }
        ],
        depends_on=[
            {"ref_id": DOC_ID, "kind": "document", "version": "1", "content_hash": "sha-" + DOC_ID}
        ],
    )
    body["run"]["run_id"] = RUN_ID
    return Envelope.model_validate(body)


def _emitter(log: EventLog, clock: FakeClock) -> Emitter:
    return Emitter.for_run(
        log,
        run_id=RUN_ID,
        request_id="REQ-SYN-REVIEW",
        correlation_id="COR-SYN-REVIEW",
        scope_id=SCOPE,
        clock=clock,
    )


def review_events(log: EventLog, env: Envelope, clock: FakeClock | None = None) -> None:
    """The review run up to `needs_human`: plan, steps, model and tool calls, verifier, findings."""
    clock = clock or FakeClock()
    run = _emitter(log, clock)
    budget = {"tools": 10, "tokens": 100000, "wall_ms": 600000, "cost": None}
    run.emit(
        "run.planned",
        {
            "nodes": [
                {
                    "node_id": NODE_ID,
                    "specialist": "bid_leveling",
                    "tool": TOOL,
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
        {"deployment_profile_id": "cloud", "mode": "agentic", "profile_hash": "c" * 64},
    )
    node = run.child(node_id=NODE_ID, specialist="bid_leveling")
    agent = run.child(node_id=NODE_ID, specialist="bid_leveling", actor="agent", span="agent")
    node.emit(
        "step.started",
        {"step_name": "node:" + TOOL, "idempotency_key": "STEP-SYN-NODE", "attempt": 1},
    )
    remaining = {"tools": 10, "tokens": 100000, "cost": None}
    steps = [("list", "list_documents"), ("read", "read_page"), ("cite", "cite")]
    for i, (name, tool) in enumerate(steps, start=1):
        key = f"SK-SYN-{name.upper()}"
        agent.emit("step.started", {"step_name": name, "idempotency_key": key, "attempt": 1})
        if name == "read":
            agent.emit(
                "llm.call",
                {
                    "call_id": "LLM-SYN-1",
                    "role": "mid",
                    "provider": "replay",
                    "model_id": "replay-mid",
                    "location": "LOCAL",
                    "tokens_in": 1840,
                    "tokens_out": 212,
                    "latency_ms": 930,
                    "cost_estimate": None,
                    "prompt_ref": "BLOB-SYN-PROMPT-1",
                    "completion_ref": "BLOB-SYN-COMPLETION-1",
                    "finish_reason": "stop",
                    "prompt_version": "toy-1",
                    "response_model": "ToyClaims",
                },
            )
        agent.emit(
            "tool.call",
            {
                "call_id": f"TC-SYN-{i}",
                "tool": tool,
                "args": {"document_id": DOC_ID} if name != "list" else {},
                "result_ref": f"BLOB-SYN-TOOL-{i}",
                "duration_ms": 12 * i,
                "result_summary": f"{tool} ok",
            },
        )
        remaining = {"tools": 10 - i, "tokens": 100000 - 2052 * (name == "read"), "cost": None}
        clock.advance(timedelta(milliseconds=350))
        agent.emit(
            "step.finished",
            {
                "step_name": name,
                "idempotency_key": key,
                "attempt": 1,
                "budget_used": {"tools": i},
                "budget_remaining": remaining,
            },
        )
    for f in env.findings:
        agent.emit(
            "verifier.result",
            {
                "claim_id": "CL-" + f.finding_id[2:],
                "finding_id": f.finding_id,
                "evidence_id": f.evidence_ids[0],
                "checks": {"V1": "pass", "V2": "pass", "V3": "pass", "V4": "skip", "V5": "skip"},
                "repair_attempt": 0,
            },
        )
        node.emit(
            "finding.emitted",
            {
                "finding_id": f.finding_id,
                "finding_ref": f"{env.result_id}#{f.finding_id}",
                "evidence_ids": f.evidence_ids,
                "producing_step_ids": ["SK-SYN-CITE"],
            },
        )
    item = env.open_items[0]
    node.emit(
        "gate.fired",
        {"rule_id": "TOY-QTY-1", "effect": "needs_human", "finding_ids": item.finding_ids},
    )
    node.emit(
        "open_item.created",
        {
            "open_item_id": item.open_item_id,
            "reason_code": item.reason_code,
            "deadline": item.deadline,
            "answer_schema": item.answer_schema,
            "owner_role": item.owner_role,
            "blocking": item.blocking,
            "finding_ids": item.finding_ids,
        },
    )
    node.emit(
        "step.finished",
        {
            "step_name": "node:" + TOOL,
            "idempotency_key": "STEP-SYN-NODE",
            "attempt": 1,
            "budget_used": {"tools": 3},
            "budget_remaining": remaining,
            "status": "needs_human",
        },
    )
    run.emit("run.finished", {"status": "needs_human"})


def answer_events(log: EventLog, env: Envelope, actor: str, clock: FakeClock | None = None) -> None:
    """What follows an answer: the decision, the dependant going stale and recomputing."""
    clock = clock or FakeClock()
    human = _emitter(log, clock).child(actor=actor, span="answer")
    node = _emitter(log, clock).child(node_id=NODE_ID, specialist="bid_leveling")
    target = env.open_items[0].finding_ids[0]
    human.emit("open_item.answered", {"open_item_id": OPEN_ITEM_ID, "decision_id": DECISION_ID})
    human.emit("decision.recorded", {"decision_id": DECISION_ID, "kind": "open_item_answer"})
    cause = {"kind": "decision", "ref": DECISION_ID, "version_hash": "d" * 64}
    node.emit(
        "finding.stale",
        {
            "finding_id": target,
            "freshness_from": "fresh",
            "freshness_to": "stale",
            "cause": cause,
            "via": [OPEN_ITEM_ID],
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
            "via": [OPEN_ITEM_ID],
        },
    )


def main() -> None:
    env = review_envelope()
    log = MemoryEventLog()
    review_events(log, env)
    answer_events(log, env, "human:estimator")
    events: list[RunEvent] = log.list(RUN_ID)
    body = {"events": [e.model_dump(mode="json") for e in events], "state": fold(events)}
    (EVENTS / "console_review.json").write_text(json.dumps(body, indent=1, sort_keys=True) + "\n")
    (EVENTS / "console").mkdir(exist_ok=True)
    (EVENTS / "console" / "console_review.envelope.json").write_text(
        json.dumps(env.model_dump(mode="json"), indent=1, sort_keys=True) + "\n"
    )
    print(f"{len(events)} events, result {env.result_id}, run {RUN_ID}")


if __name__ == "__main__":
    main()
