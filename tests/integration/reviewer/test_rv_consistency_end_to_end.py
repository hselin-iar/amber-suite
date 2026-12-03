"""Row 7 (DOC3-RC §P.13, §P.11 `test_consistency_end_to_end`): `reviewer.check_consistency` over
code-lane registry rows and the RC-1/RC-16 gates through BaseSpecialist with zero model calls."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from amber.core.contract.envelope import Access, Envelope, Request
from amber.core.contract.tasks.reviewer import ConsistencyPayload
from amber.specialists.reviewer.config import ReviewerConfig
from amber.specialists.reviewer.reader import ReviewerFindingReader
from tests.integration.reviewer.rv_harness import (
    SCOPE_B,
    SCOPE_OTHER,
    StoreFindings,
    producer_finding,
    run_tool,
)

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "reviewer"
BASIS = {"start_event": "PO_PLACED", "end_event": "DELIVERED_TO_SITE", "calendar": "CALENDAR_DAYS"}


def lead_time_estimate(p50: int = 63) -> Any:
    return producer_finding(
        "F-SYNLT0000000000000000000001",
        "lead_time.lead_time_estimate",
        payload={
            "item_id": "SYN-IT-GEN",
            "p50_days": p50,
            "p80_days": 80,
            "milestone_pair": BASIS | {"calendar_id": None},
            "method": "REFERENCE_POOL",
        },
        values={"item_id": "SYN-IT-GEN"},
    )


def procurement_chain(p50: int = 70, calendar: str = "CALENDAR_DAYS") -> Any:
    return producer_finding(
        "F-SYNSR0000000000000000000001",
        "schedule_risk.procurement_chain",
        payload={
            "milestone_pair": {k: v for k, v in BASIS.items() if k != "calendar"},
            "stages": [
                {
                    "source": "lead_time",
                    "source_ref": "F-SYNLT0000000000000000000001",
                    "source_p50_days": p50,
                    "source_p80_days": 80,
                    "source_calendar": calendar,
                }
            ],
        },
    )


def _task(*ids: str, kind: str = "item", ref: str = "SYN-IT-GEN", **extra: Any) -> dict[str, Any]:
    return {"subject": {"kind": kind, "ref_id": ref}, "finding_ids": list(ids), **extra}


def _no_model(run: Any) -> None:
    assert run.llm.calls == []
    assert not [e for e in run.sink.events if e.kind.startswith("llm.")]


@pytest.mark.asyncio
async def test_same_basis_mismatch_is_a_code_flag_with_zero_model_calls() -> None:
    store = StoreFindings()
    a, b = store.add(lead_time_estimate(63)), store.add(procurement_chain(70), SCOPE_B)
    run = await run_tool(store, _task(a.finding_id, b.finding_id, fields=["p50_days"]))
    env = run.envelope
    _no_model(run)
    assert env.errors == []
    (finding,) = env.findings
    assert finding.type == "cross_specialist_inconsistency"
    payload = ConsistencyPayload.model_validate(finding.payload)
    assert (payload.lane, payload.code_result, payload.row_id) == ("code", "mismatch", "CC-05")
    assert {c.value for c in payload.compared} == {63, 70}
    assert finding.confidence.kind == "match"
    assert finding.confidence.band == "high"
    assert finding.target_finding_ids == sorted([a.finding_id, b.finding_id])
    assert finding.severity == "blocking"
    assert env.status == "needs_human"
    assert [o.reason_code for o in env.open_items] == ["VALUE_CONFLICT"]
    assert env.review.status == "REQUIRED"
    assert env.review.reason_codes == ["RC-13", "RC-3"]
    assert env.handoff_requests == []
    # the computed evidence verified (nothing dropped by the shell's verifier)
    assert {e.evidence_id for e in env.evidence} == set(finding.evidence_ids)
    assert not [c for c in env.checks_run if c.check_id == "VERIFIER"]


@pytest.mark.asyncio
async def test_each_stage_value_is_kept_in_compared() -> None:
    """CC-05 `each`: two lead_time stages of one chain are two compared values, not one."""
    store = StoreFindings()
    a = store.add(lead_time_estimate(63))
    chain = procurement_chain(63)
    stages = [*chain.payload["stages"], {**chain.payload["stages"][0], "source_p50_days": 70}]
    b = store.add(
        chain.model_copy(update={"payload": {**chain.payload, "stages": stages}}), SCOPE_B
    )
    run = await run_tool(store, _task(a.finding_id, b.finding_id, fields=["p50_days"]))
    (finding,) = run.envelope.findings
    compared = sorted((c["finding_id"], c["value"]) for c in finding.payload["compared"])
    assert compared == [(a.finding_id, 63), (b.finding_id, 63), (b.finding_id, 70)]
    assert finding.type == "cross_specialist_inconsistency"


@pytest.mark.asyncio
async def test_calendar_basis_differs_goes_to_a_person_not_a_flag() -> None:
    store = StoreFindings()
    a = store.add(lead_time_estimate(63))
    b = store.add(procurement_chain(63, calendar="WORKING_DAYS"), SCOPE_B)
    run = await run_tool(store, _task(a.finding_id, b.finding_id, fields=["p50_days"]))
    _no_model(run)
    assert run.envelope.findings == []
    (item,) = run.envelope.open_items
    assert item.reason_code == "REVIEW_CHALLENGE"
    assert item.blocking
    assert run.envelope.status == "needs_human"
    assert any(c.check_id == "R-CC-1" and "calendar" in c.message for c in run.envelope.checks_run)


@pytest.mark.asyncio
async def test_prequal_vendor_discovery_names_agree() -> None:
    store = StoreFindings()
    vd = store.add(
        producer_finding(
            "F-SYNVD0000000000000000000001",
            "vendor_discovery.vendor_candidate",
            payload={"company_id": "CMP-SYN-A", "legal_name": "Acme Power Systems LLC"},
            values={"company_id": "CMP-SYN-A", "legal_name": "Acme Power Systems LLC"},
            severity="info",
        )
    )
    pq = store.add(
        producer_finding(
            "F-SYNPQ0000000000000000000001",
            "value_conflict",
            payload={
                "company_id": "CMP-SYN-A",
                "field": "legal_name",
                "values_seen": [{"value": "ACME Power Systems, L.L.C.", "source": "W-9"}],
            },
            severity="info",
        ),
        SCOPE_B,
    )
    run = await run_tool(store, _task(vd.finding_id, pq.finding_id, kind="vendor", ref="CMP-SYN-A"))
    _no_model(run)
    (finding,) = run.envelope.findings
    assert finding.type == "no_challenge_raised"
    assert finding.severity == "info"
    assert finding.payload["row_id"] == "CC-01"
    assert finding.payload["verdict"] == "supported"
    assert run.envelope.status == "complete"
    assert run.envelope.open_items == []


@pytest.mark.asyncio
async def test_bid_clock_vs_estimate_is_interpret_only() -> None:
    store = StoreFindings()
    lt = store.add(lead_time_estimate())
    bl = store.add(
        producer_finding(
            "F-SYNBL0000000000000000000001",
            "delivery_claim",
            payload={
                "item_id": "SYN-IT-GEN",
                "company_id": None,
                "delivery_clock_start": "UNKNOWN",
            },
            values={"item_id": "SYN-IT-GEN", "delivery_clock_start_event": "UNKNOWN"},
        ),
        SCOPE_B,
    )
    run = await run_tool(store, _task(lt.finding_id, bl.finding_id, fields=["clock_start_event"]))
    _no_model(run)
    assert run.envelope.findings == []
    assert [o.reason_code for o in run.envelope.open_items] == ["REVIEW_CHALLENGE"]


@pytest.mark.asyncio
async def test_gates_refuse_stale_unevidenced_and_out_of_scope_targets() -> None:
    store = StoreFindings()
    stale = store.add(lead_time_estimate().model_copy(update={"freshness": "stale"}))
    bare = store.add(procurement_chain().model_copy(update={"evidence_ids": []}), SCOPE_B)
    hidden = store.add(
        producer_finding(
            "F-SYNPQ0000000000000000000009",
            "vendor_screen_summary",
            payload={"company_id": "CMP-X"},
        ),
        SCOPE_OTHER,
    )
    run = await run_tool(store, _task(stale.finding_id, bare.finding_id, hidden.finding_id))
    _no_model(run)
    env = run.envelope
    types = {f.target_finding_ids[0]: (f.type, f.payload["reason"]) for f in env.findings}
    assert types == {
        stale.finding_id: ("review_inconclusive", "target_stale"),
        bare.finding_id: ("missing_evidence", "no_evidence_ids"),
    }
    assert hidden.finding_id not in json.dumps(env.model_dump(mode="json")["findings"])
    codes = sorted(str(e.code) for e in env.errors)
    assert codes == ["SCOPE_VIOLATION", "STALE_INPUT"]
    assert env.status == "abstained"
    assert {o.reason_code for o in env.open_items} == {"DOCUMENT_STALE", "EVIDENCE_INSUFFICIENT"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("task_extra", "field"),
    [
        ({"fields": ["no_such_field"]}, "/task/fields/0"),
        ({"tolerances": {"nope": {"abs": "1"}}}, "/task/tolerances/nope"),
        ({"rubric_version": "rc-rubric-9.9"}, "/task/rubric_version"),
        ({"approve": True}, "/task/approve"),
    ],
)
async def test_schema_invalid_tasks(task_extra: dict[str, Any], field: str) -> None:
    store = StoreFindings()
    a, b = store.add(lead_time_estimate()), store.add(procurement_chain(), SCOPE_B)
    run = await run_tool(store, _task(a.finding_id, b.finding_id, **task_extra))
    (error,) = run.envelope.errors
    assert (str(error.code), run.envelope.status) == ("SCHEMA_INVALID", "error")
    assert error.field == field


@pytest.mark.asyncio
async def test_two_refused_versions_of_one_subject_share_one_outcome() -> None:
    """Two superseded versions of one producer subject (and an unevidenced third) must not crash
    the run on the (family, subject_ids, type) rule: one outcome lists every refused version."""
    store = StoreFindings()
    old = lead_time_estimate().model_copy(update={"freshness": "superseded"})
    older = old.model_copy(update={"finding_id": "F-SYNLT0000000000000000000002"})
    bare = old.model_copy(
        update={
            "finding_id": "F-SYNLT0000000000000000000003",
            "freshness": "fresh",
            "evidence_ids": [],
        }
    )
    for f in (old, older, bare):
        store.add(f)
    chain = store.add(procurement_chain(), SCOPE_B)
    run = await run_tool(
        store, _task(old.finding_id, older.finding_id, bare.finding_id, chain.finding_id)
    )
    env = run.envelope
    assert env.status != "error", env.errors
    (finding,) = env.findings
    assert finding.type == "review_inconclusive"
    assert finding.target_finding_ids == sorted([old.finding_id, older.finding_id, bare.finding_id])
    assert len(finding.evidence_ids) == 3
    reasons = sorted(str(o.reason_code) for o in env.open_items)
    assert reasons == ["DOCUMENT_STALE", "DOCUMENT_STALE", "EVIDENCE_INSUFFICIENT"]


@pytest.mark.asyncio
async def test_consistency_needs_two_specialists() -> None:
    store = StoreFindings()
    a = store.add(lead_time_estimate())
    b = store.add(
        lead_time_estimate(70).model_copy(update={"finding_id": "F-SYNLT0000000000000000000002"})
    )
    run = await run_tool(store, _task(a.finding_id, b.finding_id))
    (error,) = run.envelope.errors
    assert str(error.code) == "SCHEMA_INVALID"
    assert error.field == "/task/finding_ids"


@pytest.mark.asyncio
async def test_reviewer_finding_not_a_target() -> None:
    store = StoreFindings()
    a = store.add(lead_time_estimate())
    rv = store.add(producer_finding("F-SYNRV0000000000000000000001", "source_mismatch"))
    run = await run_tool(store, _task(a.finding_id, rv.finding_id))
    (error,) = run.envelope.errors
    assert str(error.code) == "SCHEMA_INVALID"
    assert error.field == "/task/finding_ids/1"


@pytest.mark.asyncio
async def test_unknown_target_of_review_findings_is_a_scope_violation_without_a_model() -> None:
    """10b exposes review_findings; a target the run cannot read never reaches the model."""
    task = {"target_finding_ids": ["F-SYNLT0000000000000000000001"], "trigger_codes": ["TR-6"]}
    run = await run_tool(StoreFindings(), task, tool="reviewer.review_findings")
    (error,) = run.envelope.errors
    assert str(error.code) == "SCOPE_VIOLATION"
    _no_model(run)


@pytest.mark.asyncio
async def test_depends_on_records_targets_and_config_hashes() -> None:
    store = StoreFindings()
    a, b = store.add(lead_time_estimate(63)), store.add(procurement_chain(70), SCOPE_B)
    env = (await run_tool(store, _task(a.finding_id, b.finding_id))).envelope
    deps = {d.ref_id: d for d in env.depends_on}
    cfg = ReviewerConfig.load()
    assert deps["config/reviewer/rubric/rc-rubric-0.3.yaml"].content_hash == cfg.rubric.sha256
    assert deps["config/reviewer/consistency_registry.yaml"].kind == "config"
    assert {deps[a.finding_id].kind, deps[b.finding_id].kind} == {"finding"}
    assert env.run.rule_pack_version == "rc-0.3"


@pytest.mark.asyncio
async def test_price_view_is_forced_off_and_logged(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[bool] = []
    real_init = ReviewerFindingReader.__init__

    def spy(self: ReviewerFindingReader, findings: Any, fields: Any, *, access: Access) -> None:
        seen.append(access.price_view)
        real_init(self, findings, fields, access=access)

    monkeypatch.setattr(ReviewerFindingReader, "__init__", spy)
    store = StoreFindings()
    a, b = store.add(lead_time_estimate(63)), store.add(procurement_chain(63), SCOPE_B)
    run = await run_tool(store, _task(a.finding_id, b.finding_id), price_view=True)
    assert seen == [False]
    assert any(c.check_id == "RC-ACCESS" for c in run.envelope.checks_run)


@pytest.mark.asyncio
async def test_golden_check_consistency_envelope() -> None:
    """fixtures/reviewer/check_consistency.{request,envelope}.json come from this run."""
    req = Request.model_validate_json((FIXTURES / "check_consistency.request.json").read_bytes())
    store = StoreFindings()
    store.add(lead_time_estimate(63))
    store.add(procurement_chain(70), SCOPE_B)
    env = (await run_tool(store, req.task, req=req)).envelope
    golden = Envelope.model_validate_json(
        (FIXTURES / "check_consistency.envelope.json").read_bytes()
    )
    assert env.model_dump(mode="json") == golden.model_dump(mode="json")
