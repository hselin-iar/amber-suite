from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from amber.core.contract import Locator
from amber.core.contract.envelope import HandoffCitation, HandoffContext, HandoffRequest
from amber.core.coordinator import ControlCommand
from amber.core.specialist import FindingEvidenceReader, RulePackView, RunContext
from amber.specialists.bid_leveling.handoffs import build_bl_ho_2
from amber.specialists.lead_time.specialist import LeadTimeSpecialist
from tests.integration.coordinator.harness import (
    OPERATOR,
    ToyWiring,
    coordinator,
    request,
    tool_of,
    toy,
)
from tests.integration.toy.toy import DOC_A, SCOPE_A, FakeDocs, make_context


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


@pytest.mark.asyncio
async def test_release_three_bid_delivery_handoffs_runs_real_quote_checks_once(
    record_property: Callable[[str, object], None],
) -> None:
    cases = [
        ("D-Q1", 12, "from order", "PO_PLACED", "2030-12-31"),
        ("D-Q2", 18, "after approved drawings", "SUBMITTAL_APPROVED", "2020-01-01"),
        ("D-Q3", 9, "after receipt of order", "PO_PLACED", None),
    ]
    texts = {
        doc: (
            SCOPE_A,
            f"Delivery in {weeks} weeks {phrase} to site.\nQuantity: 1\nTerms: DAP"
            "\nDelivery in 30 weeks from order to site for a different option."
            + (f"\nValid until: {validity}" if validity else ""),
        )
        for doc, weeks, phrase, _, validity in cases
    }
    docs = FakeDocs(frozenset({SCOPE_A}), texts)
    reader = Mock(spec=FindingEvidenceReader)
    by_id: dict[str, Any] = {}
    findings: dict[str, Any] = {}
    handoffs: list[HandoffRequest] = []
    for doc, weeks, _, clock, _ in cases:
        evidence = docs.cite(
            doc, Locator(page=1, bbox=None), texts[doc][1].splitlines()[0]
        ).model_copy(update={"verified": True})
        by_id[evidence.evidence_id] = evidence
        finding_id = f"F-{doc}"
        findings[finding_id] = Mock(type="delivery_claim", evidence_ids=[evidence.evidence_id])
        handoffs.append(
            build_bl_ho_2(
                item_id="SYN-LT",
                equipment_class="generator_diesel",
                rating_value=Decimal(500),
                rating_unit="kW",
                quantity=1,
                spec_section="263215",
                claim_finding_id=finding_id,
                delivery_weeks_low=Decimal(weeks),
                delivery_weeks_high=Decimal(weeks),
                delivery_clock_start=clock,
                delivery_evidence_id=evidence.evidence_id,
            )
        )
        handoffs[-1] = handoffs[-1].model_copy(
            update={
                "context": HandoffContext(
                    question="What delivery clock does this quote state?",
                    citations=[
                        HandoffCitation(
                            document_id=doc,
                            page=1,
                            evidence_id=evidence.evidence_id,
                        )
                    ],
                )
            }
        )
    record_property(
        "handoff_bytes_without_context",
        sum(len(handoff.model_dump_json(exclude={"context"}).encode()) for handoff in handoffs),
    )
    record_property(
        "handoff_bytes_with_context",
        sum(len(handoff.model_dump_json().encode()) for handoff in handoffs),
    )
    reader.get.side_effect = findings.__getitem__
    reader.evidence.side_effect = by_id.__getitem__
    checked: list[str] = []
    rulepack = RulePackView.load(Path("config/rulepacks/lead_time.yaml"))

    class Wiring(ToyWiring):
        def context(self, **kwargs: Any) -> RunContext:
            ctx = super().context(**kwargs)
            if ctx.specialist_id == "lead_time_prediction":
                checked.append(ctx.run_id)
                context = HandoffContext.model_validate(ctx.request.task["handoff_context"])
                assert context.result_ids
                assert context.finding_ids
                return replace(ctx, docs=docs, findings=reader, rulepack=rulepack)
            return replace(ctx, docs=docs)

    bid = toy("bid_leveling", handoffs=handoffs)
    coord, _ = coordinator(bid, LeadTimeSpecialist, wiring=Wiring())
    req = request(size_hint="large").model_copy(update={"document_ids": list(texts)})
    first = await coord.run(
        req, access=OPERATOR, tool=tool_of("bid_leveling"), specialist="bid_leveling"
    )
    gates = [item.needed.rsplit(" ", 1)[-1] for item in first.open_items]
    assert len(gates) == 3
    assert not checked
    base_ids = {f.finding_id for f in first.findings}
    final = first
    for gate in gates:
        release = await coord.control(
            ControlCommand(
                command_id=f"C-{gate}", command="approve_handoff", args={"handoff_id": gate}
            ),
            actor="amber",
            roles=("operator",),
        )
        assert release.state == "applied"
        final = await coord.continue_handoff(gate, actor="amber", access=OPERATOR)

    assert final.request_id == first.request_id
    assert base_ids <= {f.finding_id for f in final.findings}
    quotes = {
        f.payload["clock_phrase_quote"]: f
        for f in final.findings
        if f.type == "lead_time.quote_check"
    }
    assert len(quotes) == 3
    cited = {e.evidence_id: e for e in final.evidence}
    for doc, weeks, phrase, clock, validity in cases:
        finding = quotes[phrase]
        assert finding.payload["normalized_days"] == weeks * 7
        assert finding.payload["clock_start_event"] == clock
        assert finding.payload["valid_until"] == validity
        assert finding.evidence_ids
        for eid in finding.evidence_ids:
            assert cited[eid].document_id == doc
            locator = cited[eid].locator
            assert locator is not None
            assert locator.page == 1
    assert any(item.reason_code == "DOCUMENT_MISSING" for item in final.open_items)
    assert len(checked) == reader.get.call_count == 3
    assert len(bid.contexts) == 1
    replayed = await coord.continue_handoff(gates[-1], actor="amber", access=OPERATOR)
    assert {f.finding_id for f in replayed.findings} == {f.finding_id for f in final.findings}
    assert len(checked) == 3
