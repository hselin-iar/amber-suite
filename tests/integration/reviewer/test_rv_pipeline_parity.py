"""Pipeline parity (DOC3-RC §P.3.8, ablation A9): the same item through the agentic loop and
through the fixed pipeline order uses the same six tools and releases the same outcome, so A9
compares orchestration only."""

from __future__ import annotations

import pytest

from amber.specialists.reviewer import ids
from tests.integration.reviewer.rv_model_harness import replay_gateway
from tests.integration.reviewer.rv_replays import profile_id, run_scenario


async def _run(name: str):  # type: ignore[no-untyped-def]
    gateway, _ = replay_gateway(name, profile_id(name))
    return await run_scenario(name, gateway)


@pytest.mark.asyncio
async def test_pipeline_and_agentic_release_the_same_outcome() -> None:
    agentic = await _run("rf_agentic_supported")
    pipeline = await _run("rf_pipeline_supported")
    a, p = agentic.envelope, pipeline.envelope
    assert (a.run.mode, p.run.mode) == ("agentic", "pipeline")
    assert a.status == p.status == "complete"
    (fa,), (fp,) = a.findings, p.findings
    assert (fa.type, fa.subject_key, fa.evidence_ids) == (fp.type, fp.subject_key, fp.evidence_ids)
    keys = ("verdict", "rubric_item", "statement_answers", "check_kind", "heterogeneity")
    assert {k: fa.payload[k] for k in keys} == {k: fp.payload[k] for k in keys}
    assert fa.finding_id == fp.finding_id
    assert fa.confidence == fp.confidence


@pytest.mark.asyncio
async def test_pipeline_runs_the_fixed_order_over_the_same_tools() -> None:
    run = await _run("rf_pipeline_supported")
    tools = [e.payload["tool"] for e in run.sink.events if e.kind == "tool.call"]
    assert tools == [ids.T_GET_FINDING, ids.T_READ_PAGE, ids.T_QUOTE_SPAN, ids.T_SUBMIT_VERDICT]
    assert len([e for e in run.sink.events if e.kind == "llm.call"]) == 1
    assert "rv_core@v1#" in run.envelope.run.prompt_version
