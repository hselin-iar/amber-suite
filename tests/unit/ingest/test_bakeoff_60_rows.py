"""The 60/60-rows regression from the parser bake-off (DOC2 parser decision; DOC3-overall §3.3)."""

from __future__ import annotations

from amber.core.ingest import IngestConfig, document_tables, parse_page
from tests.integration.ingest.make_fixtures import TABLE_FILE, TABLE_HEADER, TABLE_ROWS
from tests.unit.ingest.conftest import Register


def test_pdfplumber_extracts_all_60_rows_exactly(register: Register, config: IngestConfig) -> None:
    record, path = register(TABLE_FILE)
    tables = document_tables(record, path, config)
    assert len(tables) == 1
    table = tables[0]
    assert tuple(cell.text for cell in table.header) == TABLE_HEADER
    extracted = [tuple(cell.text for cell in row) for row in table.rows]
    assert len(extracted) == 60
    assert extracted == list(TABLE_ROWS)


def test_each_page_holds_one_ruled_table_of_30_rows(
    register: Register, config: IngestConfig
) -> None:
    record, path = register(TABLE_FILE)
    for page_no in (1, 2):
        page = parse_page(record, path, page_no, config)
        assert page.route == "text"
        assert [t.table_id for t in page.tables] == [f"T-p{page_no}-1"]
        assert page.tables[0].ruled
        assert len(page.tables[0].rows) == 30
