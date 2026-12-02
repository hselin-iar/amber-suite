from dataclasses import replace
from pathlib import Path

import pytest

from amber.core.specialist import RulePackView
from amber.specialists.lead_time.specialist import LeadTimeSpecialist
from tests.integration.toy.toy import DOC_A, SCOPE_A, make_context


@pytest.mark.asyncio
@pytest.mark.parametrize("signed_spread", [True, False])
async def test_quote_only_estimate_requires_configured_spread(signed_spread: bool) -> None:
    task = {
        "items": [
            {
                "item_id": "SYN-LT",
                "equipment_class": "generator_diesel",
                "equipment_subclass": "generator_diesel",
                "rating": {"value": 2000, "unit": "kW"},
                "quantity": 1,
                "quote_refs": [{"document_id": DOC_A}],
            }
        ],
        "ship_to_region": {"country": "US", "postal_code": "20101"},
        "accept_default_milestones": True,
    }
    harness = make_context(task)
    validity = harness.clock.now().date().isoformat()
    harness = make_context(
        task,
        texts={
            DOC_A: (
                SCOPE_A,
                (
                    "Delivery in 12 weeks from order to site.\n"
                    f"Valid until: {validity}\nQuantity: 1\nTerms: DAP"
                ),
            )
        },
    )
    rulepack = RulePackView.load(Path("config/rulepacks/lead_time.yaml"))
    if signed_spread:
        rulepack = replace(rulepack, values={**rulepack.values, "quote_slip_default": 0.15})
    ctx = replace(
        harness.ctx,
        specialist_id="lead_time_prediction",
        tool="lead_time.estimate_lead_time",
        rulepack=rulepack,
        request=harness.ctx.request.model_copy(update={"document_ids": [DOC_A]}),
    )
    result = await LeadTimeSpecialist().run(ctx.tool, ctx.request, ctx)
    assert not result.errors
    if signed_spread:
        (finding,) = result.findings
        assert finding.payload["p50_days"] == 84
        assert finding.payload["p80_days"] == 97
        assert result.evidence
        assert all(item.verified for item in result.evidence)
    else:
        assert result.status == "needs_human"
        assert not result.findings
