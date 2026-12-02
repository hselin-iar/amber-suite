from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from amber.core.contract import FetchReceipt
from amber.core.fetch.gateway import FetchedPage, FetchGateway
from amber.core.specialist import RulePackView
from amber.specialists.lead_time.adapters.sources_registry import load_sources_registry
from amber.specialists.lead_time.specialist import LeadTimeSpecialist
from tests.integration.toy.toy import DOC_A, DOC_B, SCOPE_A, SCOPE_B, make_context


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("with_quote", "quantiles"),
    [(True, (420, 456, 519)), (False, (420, 504, 567))],
)
async def test_estimate_pools_verified_reference_ranges(
    with_quote: bool, quantiles: tuple[int, int, int]
) -> None:
    task = {
        "items": [
            {
                "item_id": "SYN-LT",
                "equipment_class": "other",
                "equipment_subclass": "distribution_transformer",
                "quantity": 1,
                "quote_refs": [{"document_id": DOC_A}] if with_quote else [],
                "testing": "witness_fat",
            }
        ],
        "ship_to_region": {"country": "US", "postal_code": "20101"},
        "accept_default_milestones": True,
    }
    today = make_context(task).clock.now().date()
    harness = make_context(
        task,
        texts={
            DOC_A: (
                SCOPE_A,
                "Delivery in 449 days from order to site.\n"
                f"Valid until: {today.isoformat()}\nQuantity: 1\nTerms: DAP",
            ),
            DOC_B: (
                SCOPE_B,
                "Distribution transformer lead time: 392 to 602 days "
                f"in {today.year} from order to site.",
            ),
        },
    )
    source = load_sources_registry(Path("config/sources.yaml"))[0]
    assert source.url
    fetch = Mock(spec=FetchGateway)
    fetch.snapshot_id = "SYN-ESTIMATE"
    fetch.fetch_snapshot_source.return_value = FetchedPage(
        receipt=FetchReceipt(
            receipt_id="SYN-RECEIPT",
            url=source.url,
            final_url=source.url,
            http_status=200,
            fetched_at=harness.clock.now(),
            content_hash="SYN-HASH",
            warc_record_id="SYN-WARC",
            provider="snapshot",
            terms_decision="allowed",
            liveness_checked_at=None,
        ),
        document_id=DOC_B,
        content_type="text/plain",
        page_count=1,
        links=[],
        robots="allowed",
    )
    rulepack = RulePackView.load(Path("config/rulepacks/lead_time.yaml"))
    rulepack = replace(rulepack, values={**rulepack.values, "rank_weights": {"R1": 1.0}})
    ctx = replace(
        harness.ctx,
        specialist_id="lead_time_prediction",
        tool="lead_time.estimate_lead_time",
        fetch=fetch,
        rulepack=rulepack,
        request=harness.ctx.request.model_copy(update={"snapshot_id": "SYN-ESTIMATE"}),
    )
    result = await LeadTimeSpecialist().run(ctx.tool, ctx.request, ctx)
    assert not result.errors
    (finding,) = result.findings
    assert tuple(finding.payload[key] for key in ("p10_days", "p50_days", "p80_days")) == quantiles
    assert finding.payload["evidence_rows"][0]["included"]
    assert any(evidence.document_id == DOC_B for evidence in result.evidence)
    assert all(evidence.verified for evidence in result.evidence)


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
