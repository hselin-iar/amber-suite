from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from amber.core.contract import Evidence
from amber.core.contract.tasks.lead_time import MilestonePair
from amber.core.tools.base import evidence_ledger
from amber.specialists.lead_time.config import load_config
from amber.specialists.lead_time.models import ClockContext
from amber.specialists.lead_time.tools import (
    LtClassifyArgs,
    LtClassifyTool,
    LtDatesArgs,
    LtDatesTool,
    LtExtractQuoteArgs,
    LtExtractQuoteTool,
    LtNormalizeClockArgs,
    LtNormalizeClockTool,
    QuoteFieldClaim,
    VerifiedClockInput,
)
from tests.integration.toy.toy import DOC_A, SCOPE_A, make_context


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
