from dataclasses import replace
from pathlib import Path

import pytest

from amber.core.specialist import RulePackView
from amber.specialists.lead_time.specialist import LeadTimeSpecialist
from tests.integration.toy.toy import DOC_A, SCOPE_A, make_context


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("text", "expects_finding"),
    [
        ("Delivery in 12 weeks from order to site.", True),
        ("No delivery duration was stated.", False),
        ("No delivery in 12 weeks from order to site.", False),
        ("Delivery within 12 weeks from order to site.", False),
    ],
)
async def test_quote_check_runs_through_the_pipeline(text: str, expects_finding: bool) -> None:
    task = {
        "item": {"item_id": "SYN-LT", "equipment_class": "generator_diesel", "quantity": 1},
        "quote_ref": {"document_id": DOC_A},
        "accept_default_milestones": True,
    }
    harness = make_context(task, texts={DOC_A: (SCOPE_A, text)})
    ctx = replace(
        harness.ctx,
        specialist_id="lead_time_prediction",
        tool="lead_time.check_quote",
        rulepack=RulePackView.load(Path("config/rulepacks/lead_time.yaml")),
        request=harness.ctx.request.model_copy(update={"document_ids": [DOC_A]}),
    )
    result = await LeadTimeSpecialist().run(ctx.tool, ctx.request, ctx)
    assert not result.errors
    if not expects_finding:
        assert result.status == "needs_human"
        assert not result.findings
        return
    assert result.findings[0].type == "lead_time.quote_check"
    assert result.findings[0].payload["normalized_days"] == 84
    assert result.evidence
    assert all(item.verified for item in result.evidence)
