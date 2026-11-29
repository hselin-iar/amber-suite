"""Money tokens and cells on bid-side documents are tagged `price` (bid_leveling Q-4)."""

from __future__ import annotations

import pytest

from amber.core.ingest import IngestConfig, document_tables, is_money, parse_page
from tests.integration.ingest.make_fixtures import TABLE_FILE
from tests.unit.ingest.conftest import Register


@pytest.mark.parametrize(
    "text",
    ["1,234.50", "0.15", "$1,200", "$12.5", "€1.234,56", "1.234,56", "\u221212.00", "(1,907.53)"],
)
def test_money_shapes(text: str) -> None:
    assert is_money(text)


@pytest.mark.parametrize("text", ["12.070", "\u22123.5", "7", "SYN-ITEM-001", "1.5", "2026", ""])
def test_not_money(text: str) -> None:
    assert not is_money(text)


def test_bid_document_money_is_tagged(register: Register, config: IngestConfig) -> None:
    assert "bid" in config.price_doc_types
    record, path = register(TABLE_FILE, doc_type="bid")
    (table,) = document_tables(record, path, config)
    first = table.rows[0]
    assert [c.data_class for c in first] == [None, None, None, "price", "price"]
    assert all(c.data_class is None for c in table.header)
    tokens = parse_page(record, path, 1, config).tokens
    tagged = {t.text for t in tokens if t.data_class == "price"}
    assert "1,907.53" in tagged
    assert "173.29" in tagged
    assert "1.037" not in tagged
    assert "SYN-ITEM-001" not in tagged


def test_non_bid_document_is_not_tagged(register: Register, config: IngestConfig) -> None:
    record, path = register(TABLE_FILE, doc_type="spec")
    (table,) = document_tables(record, path, config)
    assert all(c.data_class is None for row in table.rows for c in row)
    assert all(t.data_class is None for t in parse_page(record, path, 1, config).tokens)
