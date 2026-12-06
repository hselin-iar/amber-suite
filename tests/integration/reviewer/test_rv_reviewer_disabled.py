"""A2 hook (DOC3-RC §P.10, §P.11 `test_reviewer_disabled.py`): with `reviewer.enabled=false`
the coordinator sends the triggered targets to a person and still asks the reviewer, which runs
its code-lane checks (RC-1/RC-4/RC-8/RC-13) and plans no model unit."""

from __future__ import annotations

from dataclasses import replace

import pytest

from amber.core.llm import LLMGateway, load_models
from amber.core.wiring import CONFIG_ROOT
from amber.specialists.reviewer.specialist import ReviewerSpecialist
from tests.fakes import FakeEventSink
from tests.integration.reviewer.rv_model_harness import make_ctx
from tests.integration.reviewer.rv_replays import T1, lead_time_target


@pytest.mark.asyncio
async def test_rv_disabled_reviewer_plans_no_model_unit() -> None:
    sink = FakeEventSink()
    ctx = make_ctx(
        lead_time_target(),
        {"target_finding_ids": [T1], "check_kinds": ["source_support"]},
        tool="reviewer.review_findings",
        mode="agentic",
        # placeholder cloud models: any model call would fail the run
        llm=LLMGateway(load_models(CONFIG_ROOT / "models.yaml"), "cloud", environ={}),
        sink=sink,
    )
    off = ctx.profile.model_copy(update={"flags": {"reviewer.enabled": False}})
    ctx = replace(ctx, profile=off)
    env = await ReviewerSpecialist().run("reviewer.review_findings", ctx.request, ctx)
    assert env.status != "error", env.errors
    assert not [e for e in sink.events if e.kind == "llm.call"]
    (a2,) = [c for c in env.checks_run if c.check_id == "A2"]
    assert a2.result == "skipped"
