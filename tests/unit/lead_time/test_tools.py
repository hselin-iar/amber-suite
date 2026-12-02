from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from amber.core.agent.pipeline import CoreOutcome, PipelineRunner, Step, UnitState
from amber.core.contract import Evidence, FetchReceipt
from amber.core.contract.tasks.lead_time import EvidenceRowRecord, MilestonePair
from amber.core.fetch.gateway import FetchedPage, FetchGateway, FetchTarget
from amber.core.tools.base import ToolSet, evidence_ledger
from amber.specialists.lead_time.adapters.sources_registry import SourceRegistryEntry
from amber.specialists.lead_time.config import load_config
from amber.specialists.lead_time.models import ClockContext
from amber.specialists.lead_time.tools import (
    FetchedSource,
    FetchPageArgs,
    FetchPageTool,
    LtClassifyArgs,
    LtClassifyTool,
    LtDatesArgs,
    LtDatesTool,
    LtExtractQuoteArgs,
    LtExtractQuoteTool,
    LtNormalizeClockArgs,
    LtNormalizeClockTool,
    LtProposeRowArgs,
    LtProposeRowResult,
    LtProposeRowTool,
    LtRegistrySourcesArgs,
    LtRegistrySourcesTool,
    QuoteFieldClaim,
    VerifiedClockInput,
)
from tests.integration.toy.toy import DOC_A, SCOPE_A, make_context


@pytest.mark.asyncio
async def test_propose_row_rejects_changed_figures_and_keeps_verified_rows() -> None:
    harness = make_context(
        {},
        texts={
            DOC_A: (
                SCOPE_A,
                "Q3 2026: generator lead time was 12 to 16 weeks.",
            )
        },
    )
    ledger: dict[str, Evidence] = {}
    evidence_ledger(ledger)
    url = "https://example.test/lead-time"
    source = SourceRegistryEntry(
        source_id="SYN-SOURCE",
        publisher="Synthetic",
        rank="R1",
        class_subclasses=("generator_diesel",),
        url=url,
        storage_allowed="snapshot",
    )
    receipt = FetchReceipt(
        receipt_id="SYN-RECEIPT",
        url=url,
        final_url=url,
        http_status=200,
        fetched_at=harness.clock.now(),
        content_hash="SYN-HASH",
        warc_record_id="SYN-WARC",
        provider="snapshot",
        terms_decision="allowed",
        liveness_checked_at=None,
    )
    rows: dict[str, EvidenceRowRecord] = {}
    settings = load_config(Path("config"))
    tool = LtProposeRowTool({DOC_A: FetchedSource(source, receipt)}, rows, settings.clock_phrases)
    args = LtProposeRowArgs(
        page_id=DOC_A,
        figure_quote="12 to 16 weeks",
        low=Decimal(12),
        high=Decimal(17),
        unit="weeks",
        class_key="generator_diesel|single|standard|unknown|unknown",
        as_of_text="Q3 2026",
        original_source="Synthetic",
    )
    rulepack = replace(harness.ctx.rulepack, values={"months_to_days": 30.44})
    ctx = replace(harness.ctx, rulepack=rulepack)
    denied = await tool.run(args, ctx)
    assert denied.reject_reason == "number_parse_mismatch"
    assert not ledger
    proposal = args.model_copy(update={"high": Decimal(16)})
    state = UnitState(unit_id="run", phase="core", data=None, prior=CoreOutcome())
    unit = await PipelineRunner().run_unit(
        steps=[Step("row", tool.name, args=lambda _: proposal)],
        toolset=ToolSet.of(tool),
        ctx=ctx,
        state=state,
        package="amber.specialists.lead_time",
    )
    assert unit.status == "complete"
    result = state.observations["row"]
    assert isinstance(result, LtProposeRowResult)
    assert result.accepted
    assert result.row_id is not None
    assert rows[result.row_id].high_weeks == Decimal(16)
    assert rows[result.row_id].verified
    assert len(state.evidence) == 2
    assert all(evidence.verified for evidence in state.evidence.values())


@pytest.mark.asyncio
async def test_registry_sources_filters_and_ranks_for_the_equipment_subclass() -> None:
    rows = tuple(
        SourceRegistryEntry.model_validate(
            {
                "source_id": source_id,
                "publisher": "Synthetic",
                "rank": rank,
                "class_subclasses": [subclass],
                "storage_allowed": "snapshot",
            }
        )
        for source_id, rank, subclass in [
            ("SYN-LOW", "R4", "generator_diesel"),
            ("SYN-DRAFT", "D", "generator_diesel"),
            ("SYN-HIGH", "R1", "generator_diesel"),
            ("SYN-OTHER", "R1", "chiller_air_cooled"),
        ]
    )
    harness = make_context({})
    ctx = replace(harness.ctx, rulepack=replace(harness.ctx.rulepack, values={"top_k_sources": 1}))
    tool = LtRegistrySourcesTool(rows)
    args = LtRegistrySourcesArgs(class_key="generator_diesel|single|standard|unknown|unknown")
    result = await tool.run(args, ctx)
    assert [row.source_id for row in result.sources] == ["SYN-HIGH"]


@pytest.mark.asyncio
async def test_fetch_page_rejects_unregistered_source_before_fetching() -> None:
    harness = make_context({})
    fetch = Mock()
    ctx = replace(harness.ctx, fetch=fetch)
    tool = FetchPageTool((), {"SYN-UNREGISTERED": "SYN-PAGE"})
    with pytest.raises(ValueError, match="source_id"):
        await tool.run(FetchPageArgs(source_id="SYN-UNREGISTERED"), ctx)
    fetch.fetch.assert_not_called()


@pytest.mark.asyncio
async def test_fetch_page_uses_snapshot_id_and_keeps_only_unpriced_text() -> None:
    harness = make_context({}, texts={DOC_A: (SCOPE_A, "Delivery in 12 weeks.\nPrice: $20,000.")})
    url = "https://example.test/lead-time"
    source = SourceRegistryEntry.model_validate(
        {
            "source_id": "SYN-REGISTERED",
            "publisher": "Synthetic",
            "rank": "R1",
            "class_subclasses": ["generator_diesel"],
            "storage_allowed": "snapshot",
            "url": url,
        }
    )
    receipt = FetchReceipt(
        receipt_id="SYN-RECEIPT",
        url=url,
        final_url=url,
        http_status=200,
        fetched_at=harness.clock.now(),
        content_hash="SYN-HASH",
        warc_record_id="SYN-WARC",
        provider="snapshot",
        terms_decision="allowed",
        liveness_checked_at=None,
    )
    fetch = Mock(spec=FetchGateway)
    fetch.fetch.return_value = FetchedPage(
        receipt=receipt,
        document_id=DOC_A,
        content_type="text/plain",
        page_count=1,
        links=[],
        robots="allowed",
    )
    rulepack = replace(harness.ctx.rulepack, values={"page_section_max_tokens": 100})
    ctx = replace(harness.ctx, fetch=fetch, rulepack=rulepack)
    tool = FetchPageTool((source,), {"SYN-REGISTERED": "SYN-SNAPSHOT-PAGE"})
    result = await tool.run(FetchPageArgs(source_id="SYN-REGISTERED"), ctx)
    fetch.fetch.assert_awaited_once_with(
        FetchTarget(snapshot_page_id="SYN-SNAPSHOT-PAGE"), purpose="verify_candidate"
    )
    assert result.fetch_receipt_id == receipt.receipt_id
    assert ctx.blobs.get(result.text_ref.ref) == b"Delivery in 12 weeks."


@pytest.mark.asyncio
async def test_normalize_clock_uses_only_item_bound_quote_refs() -> None:
    harness = make_context({})
    timing = VerifiedClockInput(
        low=Decimal(60),
        high=Decimal(60),
        unit="weeks",
        day_type="calendar",
        source_start="SUBMITTAL_APPROVED",
        source_end="SHIPPED",
        phrase="after approved drawings",
        target=MilestonePair(
            start_event="PO_PLACED", end_event="DELIVERED_TO_SITE", calendar="CALENDAR_DAYS"
        ),
        stages=ClockContext(22, 30, "SYN-APPROVAL", None, None, 7, 7, "SYN-SHIPPING", False, None),
    )
    tool = LtNormalizeClockTool(
        {("SYN-ITEM", "SYN-QUOTE"): timing}, months_to_days=Decimal("30.44")
    )
    result = await tool.run(LtNormalizeClockArgs(item_id="SYN-ITEM", ref="SYN-QUOTE"), harness.ctx)
    assert (result.low_days, result.high_days) == (449, 457)
    assert result.lines[0].stage_codes == ["APPROVAL", "SHIPPING"]
    with pytest.raises(ValueError, match="not available"):
        await tool.run(LtNormalizeClockArgs(item_id="SYN-OTHER", ref="SYN-QUOTE"), harness.ctx)


@pytest.mark.asyncio
async def test_extract_quote_keeps_only_verified_delivery_evidence() -> None:
    harness = make_context({}, texts={DOC_A: (SCOPE_A, "Delivery in 12 weeks. Price: $20,000.")})
    ledger: dict[str, Evidence] = {}
    evidence_ledger(ledger)
    args = LtExtractQuoteArgs(
        document_id=DOC_A,
        fields=[
            QuoteFieldClaim(field="figure", quote="12 weeks", page=1),
            QuoteFieldClaim(field="clock_phrase", quote="after release", page=1),
        ],
    )
    result = await LtExtractQuoteTool().run(args, harness.ctx)
    assert result.quote_id is not None
    assert result.accepted_fields == ["figure"]
    assert [entry.field for entry in result.rejected] == ["clock_phrase"]
    assert [entry.quote for entry in ledger.values()] == ["12 weeks"]


def test_extract_quote_rejects_price_before_tool_tracing() -> None:
    with pytest.raises(ValidationError, match="Price text") as error:
        LtExtractQuoteArgs.model_validate(
            {
                "document_id": DOC_A,
                "fields": [{"field": "terms", "quote": "Price: $20,000", "page": 1}],
            }
        )
    assert "$20,000" not in str(error.value)


@pytest.mark.asyncio
async def test_dates_respects_working_day_holidays() -> None:
    harness = make_context({})
    args = LtDatesArgs(
        start_date=date(2026, 7, 2), days=1, calendar="WORKING_DAYS", calendar_id="US"
    )
    assert (await LtDatesTool().run(args, harness.ctx)).date == date(2026, 7, 6)


def test_dates_requires_working_day_calendar_id() -> None:
    with pytest.raises(ValidationError, match="calendar_id"):
        LtDatesArgs(start_date=date(2026, 7, 2), days=1, calendar="WORKING_DAYS")


@pytest.mark.asyncio
async def test_classification_uses_request_item_and_configured_size_band() -> None:
    harness = make_context(
        {
            "items": [
                {
                    "item_id": "SYN-LT",
                    "equipment_class": "other",
                    "rating": {"value": 2000, "unit": "kVA"},
                    "quantity": 1,
                }
            ],
            "ship_to_region": {"country": "US", "postal_code": "20101"},
        }
    )
    tool = LtClassifyTool(load_config(Path("config")).size_bands)
    args = LtClassifyArgs(item_id="SYN-LT", equipment_subclass="padmount_transformer")
    result = await tool.run(args, harness.ctx)
    assert result.class_key == "padmount_transformer|0-5MVA|standard|unknown|unknown"
    conflict = await tool.run(
        args.model_copy(update={"equipment_subclass": "generator_diesel"}), harness.ctx
    )
    assert conflict.error == "inconsistent_with_coarse"
