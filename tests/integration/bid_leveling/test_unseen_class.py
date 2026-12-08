"""A class with no scope dictionary: the bid is read by the model; nothing is filled in."""

from __future__ import annotations

import json
from typing import Any

import pytest

from amber.core.contract.evidence import Evidence, Locator
from amber.core.evidence.errors import CiteError
from tests.integration.bid_leveling.replays import (
    _MemoryDocs,  # pyright: ignore[reportPrivateUsage]
    gateway_over,
    make_harness,
)
from tests.unit.llm.fake_openai import FakeOpenAIServer, Reply

QUOTE = (
    "Synthetic quotation for one 750 kVA unit\n"
    "Unit price USD 41,000\n"
    "Delivery 6-8 business days after release\n"
)


class _StrictDocs(_MemoryDocs):  # pyright: ignore[reportPrivateUsage]
    """Refuses a locator with no span, as the real evidence resolver does."""

    def cite(self, document_id: str, locator: Locator, *args: Any, **kwargs: Any) -> Evidence:
        if locator.char_span is None:
            raise CiteError("locator names no table, char_span or bbox")
        return super().cite(document_id, locator, *args, **kwargs)


def _task() -> dict[str, Any]:
    return {
        "package_id": "SYN-P9",
        "bids": [
            {
                "bidder_id": "BID-A",
                "scope_id": "SCOPE-BID-A",
                "company_id": "CMP-A",
                "document_ids": ["DOC-BID-A"],
                "bid_date": "2026-02-12",
                "currency": "USD",
            }
        ],
        "item": {
            "item_id": "ITM-OTHER",
            "equipment_class": "other",
            "rating": {"value": "750", "unit": "kVA"},
            "quantity": 1,
            "spec_section": "26 12 00",
        },
        "ship_to_region": {"iso_3166_2": "US-UT", "country": "US"},
        "currency_basis": "USD",
        "as_of": "2026-02-13",
    }


async def _run(quote: str, answer: dict[str, Any]):
    server = FakeOpenAIServer().script(*[Reply(content=json.dumps(answer))] * 6)
    llm = gateway_over(server.transport(), "cloud")
    docs = _StrictDocs([("DOC-BID-A", "SCOPE-BID-A", "quote", quote)])
    h = make_harness(
        tool="bid_leveling.level_bids",
        task=_task(),
        doc_ids=["DOC-BID-A"],
        docs=docs,
        scope_ids=frozenset({"SCOPE-BID-A"}),
        llm=llm,
    )
    return await h.specialist.run(h.ctx.tool, h.ctx.request, h.ctx)


@pytest.mark.asyncio
async def test_empty_model_answer_is_not_an_error() -> None:
    env = await _run(QUOTE, {})
    assert env.status != "error", env.errors


@pytest.mark.asyncio
async def test_quote_with_no_readable_text_degrades_to_an_open_item() -> None:
    env = await _run("", {})
    assert env.status != "error", env.errors
    assert any("no readable text" in item.question for item in env.open_items)


@pytest.mark.asyncio
async def test_price_is_read_and_a_business_day_delivery_is_not_converted() -> None:
    env = await _run(QUOTE, {"prices": [{"line": 2, "amount": "41,000", "kind": "price_line"}]})
    assert env.status != "error", env.errors
    dumped = env.model_dump_json()
    assert "41000" in dumped
    assert not [f for f in env.findings if "delivery" in f.type or "week" in f.statement]


@pytest.mark.asyncio
async def test_a_damages_clause_found_only_by_the_model_does_not_end_the_run() -> None:
    # code's own phrase list does not match this clause, so no structured fields exist for it
    quote = QUOTE + "Seller will pay no charges for late shipment\n"
    env = await _run(
        quote,
        {"terms": [{"clause": n, "code": "C-LD", "polarity": "excluded"} for n in range(1, 9)]},
    )
    assert env.status != "error", env.errors
    assert any("C-LD" in f.model_dump_json() for f in env.findings)
