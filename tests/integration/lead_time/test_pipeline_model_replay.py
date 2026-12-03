"""Run with --record to capture the synthetic gateway exchange."""

import asyncio
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from amber.core.contract import Envelope
from amber.core.llm import LLMGateway, RecordingTransport, ReplayTransport
from amber.core.specialist import RulePackView
from amber.specialists.lead_time.specialist import LeadTimeSpecialist
from tests.integration.toy.replays import gateway_over
from tests.integration.toy.toy import DOC_A, SCOPE_A, make_context
from tests.unit.llm.fake_openai import FakeOpenAIServer, Reply

FIXTURE = Path(__file__).resolve().parents[3] / "fixtures/llm/lead_time/check_quote.json"
WORKED_EXAMPLE_FIXTURE = FIXTURE.with_name("worked_example.json")


async def run_quote_check(gateway: LLMGateway, figure: str = "12 weeks") -> Envelope:
    task = {
        "item": {"item_id": "SYN-LT", "equipment_class": "generator_diesel", "quantity": 1},
        "quote_ref": {"document_id": DOC_A},
        "accept_default_milestones": True,
    }
    harness = make_context(
        task,
        texts={DOC_A: (SCOPE_A, f"Estimated delivery: {figure} from order to site.")},
        llm=gateway,
    )
    ctx = replace(
        harness.ctx,
        specialist_id="lead_time_prediction",
        tool="lead_time.check_quote",
        rulepack=RulePackView.load(Path("config/rulepacks/lead_time.yaml")),
        request=harness.ctx.request.model_copy(update={"document_ids": [DOC_A]}),
    )
    return await LeadTimeSpecialist().run(ctx.tool, ctx.request, ctx)


@pytest.mark.asyncio
async def test_quote_check_uses_recorded_model_replay() -> None:
    replay = ReplayTransport.load(FIXTURE)
    assert replay.remaining == 1
    result = await run_quote_check(gateway_over(replay, "cloud"))
    assert not result.errors
    assert replay.remaining == 0
    assert result.findings[0].payload["normalized_days"] == 84
    assert all(item.verified for item in result.evidence)


@pytest.mark.asyncio
async def test_quote_check_drops_model_changed_duration() -> None:
    server = FakeOpenAIServer().script(Reply(content='{"duration_quote":"14 weeks"}'))
    result = await run_quote_check(gateway_over(server.transport(), "cloud"))
    assert not result.errors
    assert not result.findings
    assert result.status == "needs_human"


async def _record() -> None:
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    for path, figure, days in [
        (FIXTURE, "12 weeks", 84),
        (WORKED_EXAMPLE_FIXTURE, "449 days", 449),
    ]:
        server = FakeOpenAIServer().script(Reply(content='{"duration_quote":"' + figure + '"}'))
        recorder = RecordingTransport(server.transport())
        result = await run_quote_check(gateway_over(recorder, "cloud"), figure)
        assert result.findings, result
        assert result.findings[0].payload["normalized_days"] == days
        recorder.save(path, specialist="lead_time", name=path.stem)


if __name__ == "__main__" and sys.argv[1:] == ["--record"]:
    asyncio.run(_record())
