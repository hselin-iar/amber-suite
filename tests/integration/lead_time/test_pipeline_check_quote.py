from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock

import pytest

from amber.core.contract import Locator
from amber.core.specialist import FindingEvidenceReader, RulePackView
from amber.specialists.bid_leveling.handoffs import build_bl_ho_2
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


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("linked", "weeks", "phrase", "clock", "validity"),
    [
        (True, 12, "from order", "PO_PLACED", "2030-12-31"),
        (True, 18, "after approved drawings", "SUBMITTAL_APPROVED", "2020-01-01"),
        (True, 9, "after receipt of order", "PO_PLACED", None),
        (False, 12, "from order", "PO_PLACED", "2030-12-31"),
    ],
)
async def test_bl_ho_2_resolves_only_linked_delivery_evidence(
    linked: bool, weeks: int, phrase: str, clock: str, validity: str | None
) -> None:
    text = f"Delivery in {weeks} weeks {phrase} to site.\nQuantity: 1\nTerms: DAP"
    if validity is not None:
        text += f"\nValid until: {validity}"
    harness = make_context({}, texts={DOC_A: (SCOPE_A, text)})
    evidence = harness.ctx.docs.cite(
        DOC_A, Locator(page=1, bbox=None), text.splitlines()[0]
    ).model_copy(update={"verified": True})
    handoff = build_bl_ho_2(
        item_id="SYN-LT",
        equipment_class="generator_diesel",
        rating_value=Decimal(500),
        rating_unit="kW",
        quantity=1,
        spec_section="263215",
        claim_finding_id="F-SYN",
        delivery_weeks_low=Decimal(weeks),
        delivery_weeks_high=Decimal(weeks),
        delivery_clock_start=clock,
        delivery_evidence_id=evidence.evidence_id,
    )
    reader = Mock(spec=FindingEvidenceReader)
    reader.get.return_value.type = "delivery_claim"
    reader.get.return_value.evidence_ids = [evidence.evidence_id] if linked else []
    reader.evidence.return_value = evidence
    ctx = replace(
        harness.ctx,
        specialist_id="lead_time_prediction",
        tool=handoff.tool,
        findings=reader,
        rulepack=RulePackView.load(Path("config/rulepacks/lead_time.yaml")),
        request=harness.ctx.request.model_copy(
            update={"document_ids": [DOC_A], "task": handoff.task}
        ),
    )
    result = await LeadTimeSpecialist().run(ctx.tool, ctx.request, ctx)
    assert not result.errors
    reader.get.assert_called_once_with("F-SYN")
    if not linked:
        reader.evidence.assert_not_called()
        assert not result.findings
        assert result.open_items[0].reason_code == "DOCUMENT_MISSING"
        return
    reader.evidence.assert_called_once_with(evidence.evidence_id)
    (finding,) = result.findings
    assert finding.payload["clock_start_event"] == clock
    assert finding.payload["valid_until"] == validity
    assert finding.payload["normalized_days"] == weeks * 7
    assert f"{weeks} weeks" in finding.statement
    assert finding.payload["stale"] is (validity == "2020-01-01")
    if validity is None:
        assert "validity" in finding.payload["missing_fields"]
        assert result.open_items
    assert result.evidence
    for cited in result.evidence:
        assert cited.document_id == DOC_A
        assert cited.locator is not None
        assert cited.locator.page == 1
        assert cited.verified
