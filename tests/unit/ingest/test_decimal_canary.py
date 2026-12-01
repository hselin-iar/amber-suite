"""Decimal-corruption canary: every planted decimal survives byte for byte (DOC3-overall §3.3)."""

from __future__ import annotations

from amber.core.ingest import IngestConfig, document_tables, parse_page
from tests.integration.ingest.make_fixtures import (
    DECIMAL_CANARIES,
    DECIMAL_COMMA,
    LAYOUT_FILE,
    TABLE_FILE,
    TABLE_ROWS,
)
from tests.unit.ingest.conftest import Register


def test_planted_decimals_survive_in_cells(register: Register, config: IngestConfig) -> None:
    record, path = register(TABLE_FILE)
    cells = [cell.text for row in document_tables(record, path, config)[0].rows for cell in row]
    for canary in DECIMAL_CANARIES:
        assert canary in cells, canary
    planted = [value for row in TABLE_ROWS for value in row]
    assert [c.encode() for c in cells] == [v.encode() for v in planted]


def test_planted_decimals_survive_in_tokens(register: Register, config: IngestConfig) -> None:
    record, path = register(TABLE_FILE)
    tokens = [
        token.text
        for page_no in (1, 2)
        for token in parse_page(record, path, page_no, config).tokens
    ]
    for canary in DECIMAL_CANARIES:
        assert canary in tokens, canary
    assert "\u22123.5" in tokens
    assert "-3.5" not in tokens


def test_decimal_comma_and_rotated_decimal_survive(
    register: Register, config: IngestConfig
) -> None:
    record, path = register(LAYOUT_FILE)
    page1 = [t.text for t in parse_page(record, path, 1, config).tokens]
    page2 = [t.text for t in parse_page(record, path, 2, config).tokens]
    assert DECIMAL_COMMA in page1
    assert "12.070" in page2
