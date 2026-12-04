"""Model lane end to end over recorded replays (DOC3-RC §P.13 rows 9-10): agentic loop and
pipeline over the six item tools, budget exhaustion -> partial, unit isolation, pairwise flip,
the R-CC-1 consistency unit, a memo line and the local two-step answer."""

from __future__ import annotations

import pytest

from amber.core.contract.tasks.reviewer import (
    ConsistencyPayload,
    InconclusivePayload,
    JudgedPayload,
    MemoMismatchPayload,
    PairwisePayload,
)
from amber.specialists.reviewer import ids
from tests.integration.reviewer.rv_model_harness import (
    DOC_QUOTE,
    DOC_SPEC,
    ModelRun,
    replay_gateway,
)
from tests.integration.reviewer.rv_replays import (
    OWN_LEAD,
    T1,
    T2,
    profile_id,
    run_scenario,
)


async def _replay(name: str) -> ModelRun:
    gateway, replay = replay_gateway(name, profile_id(name))
    run = await run_scenario(name, gateway)
    assert replay.remaining == 0, f"{name}: {replay.remaining} recorded exchange(s) not replayed"
    return run


def _llm_calls(run: ModelRun) -> int:
    return len([e for e in run.sink.events if e.kind == "llm.call"])


def _tool_calls(run: ModelRun, name: str | None = None) -> list[dict[str, object]]:
    return [
        e.payload
        for e in run.sink.events
        if e.kind == "tool.call" and (name is None or e.payload.get("tool") == name)
    ]


@pytest.mark.asyncio
async def test_agentic_supported_releases_no_challenge_on_own_quote() -> None:
    run = await _replay("rf_agentic_supported")
    env = run.envelope
    assert env.status == "complete"
    assert env.run.mode == "agentic"
    (finding,) = env.findings
    assert finding.type == "no_challenge_raised"
    assert finding.target_finding_ids == [T1]
    assert finding.evidence_ids == [OWN_LEAD]
    (ev,) = env.evidence
    assert (ev.side, ev.document_id, ev.verified) == ("reviewer", DOC_QUOTE, True)
    payload = JudgedPayload.model_validate(finding.payload)
    assert (payload.verdict, payload.rubric_item, payload.lane) == ("supported", "R-SS-1", "model")
    assert payload.heterogeneity == "different_family"
    assert set(payload.statement_answers.values()) == {"TRUE"}
    # one trial, different family: low band, never high on the model lane
    assert (finding.confidence.band, finding.confidence.method) == ("low", "rubric+1_trial")
    assert "rv_core@v1#" in env.run.prompt_version
    assert env.handoff_requests == []


@pytest.mark.asyncio
async def test_agentic_false_statement_maps_to_source_mismatch_in_code() -> None:
    env = (await _replay("rf_agentic_mismatch")).envelope
    (finding,) = env.findings
    assert finding.type == "source_mismatch"
    payload = JudgedPayload.model_validate(finding.payload)
    assert (payload.verdict, payload.rubric_item) == ("not_supported", "R-SS-1")
    # RC-17: a negative first verdict is released only when the second trial agrees
    assert payload.trial_verdicts == ["not_supported", "not_supported"]
    assert payload.self_consistency == 1
    assert (finding.confidence.band, finding.confidence.method) == (
        "medium",
        "rubric+2_trials_agree",
    )
    assert finding.severity == "blocking"  # severity.map: source_mismatch on a review target
    (item,) = env.open_items
    assert (item.reason_code, item.blocking) == ("REVIEW_CHALLENGE", True)
    assert env.status == "needs_human"
    assert "RC-2" in env.review.reason_codes


@pytest.mark.asyncio
async def test_budget_exhaustion_ends_the_item_partial_never_error() -> None:
    run = await _replay("rf_agentic_budget")
    env = run.envelope
    assert env.status == "partial"
    assert [str(e.code) for e in env.errors] == ["BUDGET_EXHAUSTED"]
    (finding,) = env.findings
    payload = InconclusivePayload.model_validate(finding.payload)
    assert (finding.type, payload.reason) == ("review_inconclusive", "budget_exhausted")
    assert finding.confidence.method == "inconclusive:budget_exhausted"
    # trial 1 gets budget.tools_per_trial for one target; the RC-17 call is not its to spend
    assert len(_tool_calls(run)) == 4
    reasons = sorted(str(i.reason_code) for i in env.open_items)
    assert reasons == ["EVIDENCE_INSUFFICIENT", "EVIDENCE_INSUFFICIENT"]  # loop's and RC-17's
    assert not any(i.blocking for i in env.open_items)


@pytest.mark.asyncio
async def test_trial_one_spending_its_allowance_still_leaves_the_second_trial() -> None:
    """RC-17: trial 1 uses all 4 of its calls and submits not_supported; the held-back call is
    still there, so the second trial runs (not `budget_exhausted`) and agrees."""
    run = await _replay("rf_agentic_full_trial")
    env = run.envelope
    assert len(_tool_calls(run)) == 4
    (finding,) = env.findings
    assert finding.type == "source_mismatch"
    payload = JudgedPayload.model_validate(finding.payload)
    assert payload.trial_verdicts == ["not_supported", "not_supported"]
    assert finding.confidence.method == "rubric+2_trials_agree"
    assert not any(str(e.code) == "BUDGET_EXHAUSTED" for e in env.errors)
    rc17 = [c for c in env.checks_run if c.check_id == "RC-17"]
    assert [c.result for c in rc17] == ["pass"]
    assert env.run.budget_used["tools"] == 5  # 4 by trial 1, 1 by the second trial


@pytest.mark.asyncio
async def test_units_are_isolated_per_item_and_scope() -> None:
    run = await _replay("rf_agentic_isolation")
    env = run.envelope
    assert env.status == "complete"
    by_target = {f.target_finding_ids[0]: f for f in env.findings}
    assert set(by_target) == {T1, T2}
    docs = {e.evidence_id: e.document_id for e in env.evidence}
    assert {docs[e] for e in by_target[T1].evidence_ids} == {DOC_QUOTE}
    assert {docs[e] for e in by_target[T2].evidence_ids} == {DOC_SPEC}
    # the other item's finding: refused by the item's tool; the other scope's document: refused
    # by the loop before any tool ran (it is not an id this unit knows)
    refused = [c for c in env.checks_run if c.check_id == "AGENT_TOOL_TARGET"]
    assert [c.location for c in refused] == [ids.T_READ_PAGE]
    assert any(c.check_id == "ITEM_SCOPE" for c in env.checks_run)
    get = _tool_calls(run, ids.T_GET_FINDING)
    assert len(get) == 2  # the refused call still ran (and was charged); T1's own call
    # the T2 unit's last tool call was submit_verdict: its work is done, not cut
    assert not any(str(e.code) == "BUDGET_EXHAUSTED" for e in env.errors)
    # no producer family on the task: same_model (conservative), band capped (RC-10)
    assert all("same_family_cap" in f.confidence.method for f in env.findings)
    assert "RC-10" in env.review.reason_codes


@pytest.mark.asyncio
async def test_pairwise_runs_both_orders_and_a_flip_releases_no_verdict() -> None:
    run = await _replay("pw_pipeline_flip")
    env = run.envelope
    assert env.run.mode == "pipeline"
    assert _llm_calls(run) == 2  # one answer per order (trials_per_order = 1)
    (finding,) = env.findings
    assert finding.type == "pairwise_order_flip"
    payload = PairwisePayload.model_validate(finding.payload)
    assert payload.flip is True
    assert (payload.order_verdicts.ab, payload.order_verdicts.ba) == ("supported", "not_supported")
    assert payload.trial_verdicts == ["supported", "not_supported"]
    (item,) = env.open_items
    assert (item.reason_code, item.blocking) == ("REVIEW_CHALLENGE", False)  # E21
    assert env.status == "abstained"  # RC-11: a flip releases no verdict


@pytest.mark.asyncio
async def test_needs_interpretation_pair_goes_to_one_r_cc_1_unit() -> None:
    run = await _replay("cc_pipeline_inconsistent")
    env = run.envelope
    assert _llm_calls(run) == 2  # trial 1, then the RC-17 second trial (inconsistent)
    (finding,) = env.findings
    assert finding.type == "cross_specialist_inconsistency"
    payload = ConsistencyPayload.model_validate(finding.payload)
    assert (payload.lane, payload.code_result, payload.verdict) == (
        "model",
        "needs_interpretation",
        "inconsistent",
    )
    assert payload.rubric_item == "R-CC-1"
    assert payload.trial_verdicts == ["inconsistent", "inconsistent"]
    # the model cited no evidence id: the pipeline falls back to the item's own quotes
    assert len(finding.evidence_ids) == 2
    assert all(e.side == "reviewer" for e in env.evidence)


@pytest.mark.asyncio
async def test_memo_line_that_asserts_more_than_its_finding_is_flagged() -> None:
    env = (await _replay("memo_pipeline_mismatch")).envelope
    (finding,) = env.findings
    assert finding.type == "memo_status_mismatch"
    payload = MemoMismatchPayload.model_validate(finding.payload)
    assert (payload.memo_line_id, payload.cited_finding_ids) == ("ML-1", [T1])
    assert payload.verdict == "inconsistent"
    assert payload.trial_verdicts == ["inconsistent", "inconsistent"]
    assert finding.severity == "blocking"


@pytest.mark.asyncio
async def test_local_reviewer_answers_in_two_steps() -> None:
    run = await _replay("rf_local_two_step")
    env = run.envelope
    assert _llm_calls(run) == 2  # step A free text, step B rv_format into the flat schema
    tags = env.run.prompt_version
    assert "rv_core_local@v1#" in tags
    assert "rv_format@v1#" in tags
    (finding,) = env.findings
    assert finding.type == "no_challenge_raised"
    # the local reviewer (qwen) is another family than the task's producer (alpha)
    assert finding.payload["heterogeneity"] == "different_family"
    assert finding.confidence.method == "rubric+1_trial"
