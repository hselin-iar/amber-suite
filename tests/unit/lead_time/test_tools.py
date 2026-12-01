from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from amber.specialists.lead_time.config import load_config
from amber.specialists.lead_time.tools import (
    LtClassifyArgs,
    LtClassifyTool,
    LtDatesArgs,
    LtDatesTool,
)
from tests.integration.toy.toy import make_context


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
