"""RC-17 second trial end to end over recorded replays (DOC3-RC §P.3.5, E17, E20): a negative
first verdict is released only when the code-driven second trial maps to the same verdict."""

from __future__ import annotations

import pytest

from amber.core.contract.tasks.reviewer import InconclusivePayload, JudgedPayload
from tests.integration.reviewer.rv_model_harness import ModelRun, replay_gateway, run_model_tool
from tests.integration.reviewer.rv_replays import SCENARIOS, T1, profile_id, run_scenario


async def _replay(name: str) -> ModelRun:
    gateway, replay = replay_gateway(name, profile_id(name))
    run = await run_scenario(name, gateway)
    assert replay.remaining == 0
    return run


def _llm(run: ModelRun) -> list[dict[str, object]]:
    return [e.payload for e in run.sink.events if e.kind == "llm.call"]


@pytest.mark.asyncio
async def test_negative_then_supported() -> None:
    """E17: not_supported then supported -> review_inconclusive(trials_disagree), never
    released as supported; both verdicts are listed."""
    run = await _replay("rf_pipeline_trials_disagree")
    env = run.envelope
    (finding,) = env.findings
    assert finding.type == "review_inconclusive"
    payload = InconclusivePayload.model_validate(finding.payload)
    assert payload.reason == "trials_disagree"
    assert payload.verdicts_seen == ["not_supported", "supported"]
    assert finding.target_finding_ids == [T1]
    (item,) = env.open_items
    assert item.reason_code == "EVIDENCE_INSUFFICIENT"
    assert not item.blocking  # the target is not blocking
    assert "RC-17" in env.review.reason_codes
    rc17 = [c for c in env.checks_run if c.check_id == "RC-17"]
    assert [c.result for c in rc17] == ["fail"]
    # the outcome cites the reviewer's own verified quote (side=reviewer)
    (ev,) = env.evidence
    assert (ev.side, ev.verified) == ("reviewer", True)


@pytest.mark.asyncio
async def test_second_trial_is_one_tool_free_call_and_no_third() -> None:
    run = await _replay("rf_pipeline_trials_disagree")
    calls = _llm(run)
    assert len(calls) == 2  # trial 1 and trial 2; disagreement never asks a third time
    assert all(c["role"] == "reviewer" for c in calls)
    # trial 2 runs no tools: no tool call follows the first submit_verdict
    tools = [e.payload["tool"] for e in run.sink.events if e.kind == "tool.call"]
    assert tools[-1] == "submit_verdict"
    assert tools.count("submit_verdict") == 1


@pytest.mark.asyncio
async def test_supported_on_a_non_blocking_target_needs_no_second_trial() -> None:
    run = await _replay("rf_pipeline_supported")
    assert len(_llm(run)) == 1
    (finding,) = run.envelope.findings
    assert JudgedPayload.model_validate(finding.payload).trial_verdicts == ["supported"]


@pytest.mark.asyncio
async def test_agreeing_trials_release_the_flag_with_medium_band() -> None:
    run = await _replay("rf_agentic_mismatch")
    (finding,) = run.envelope.findings
    assert finding.type == "source_mismatch"
    assert finding.confidence.band == "medium"


@pytest.mark.asyncio
async def test_a_run_cap_with_no_room_for_the_second_trial_says_so() -> None:
    """The run's 4 tool calls are all trial 1's (`tools_per_trial` x 1 target): no call is held
    for RC-17, a checks_run row says so, and the negative first verdict is not released."""
    name = "rf_pipeline_trials_disagree"
    s = SCENARIOS[name]
    gateway, replay = replay_gateway(name, profile_id(name))
    run = await run_model_tool(
        s.store(), s.task, tool=s.tool, mode=s.mode, llm=gateway, tools=4, settings=s.settings
    )
    env = run.envelope
    assert replay.remaining == 1  # the recorded second trial is never asked
    rc17 = [c for c in env.checks_run if c.check_id == "RC-17"]
    assert [c.result for c in rc17] == ["skipped"]
    assert "0 of 1 second-trial tool call(s) reserved" in rc17[0].message
    (finding,) = env.findings
    payload = InconclusivePayload.model_validate(finding.payload)
    assert (finding.type, payload.reason) == ("review_inconclusive", "budget_exhausted")
