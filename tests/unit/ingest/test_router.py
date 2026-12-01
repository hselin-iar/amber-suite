"""Deterministic per-page route choice (DOC3-overall §3.3)."""

from __future__ import annotations

import sys
from dataclasses import replace

import pytest

from amber.core.ingest import (
    Cell,
    DoclingUnavailable,
    IngestConfig,
    PageData,
    TableData,
    VlmWord,
    choose,
    garbled_ratio,
    parse_page,
)
from amber.core.ingest.docling_route import docling_tables
from tests.integration.ingest.make_fixtures import (
    BORDERLESS_ROWS,
    LAYOUT_FILE,
    SCAN_FILE,
    TABLE_FILE,
)
from tests.unit.ingest.conftest import Register


def _page(text: str, *, tables: tuple[TableData, ...] = ()) -> PageData:
    return PageData(
        document_id="DOC-X",
        page_no=1,
        width=612,
        height=792,
        rotation=0,
        route="text",
        tokens=(),
        tables=tables,
        text_layer_chars=sum(1 for ch in text if not ch.isspace()),
        text=text,
    )


BORDERLESS = TableData(
    table_id="T-p1-1", page_no=1, header=(Cell("a"),), rows=((Cell("1"),),), ruled=False
)
PROSE = "SYN-This page has a healthy text layer with plenty of characters."


def test_text_layer_page_stays_on_text(config: IngestConfig) -> None:
    assert choose(_page(PROSE), config) == "text"


def test_sparse_text_goes_to_ocr(config: IngestConfig) -> None:
    assert choose(_page("SYN-1"), config) == "ocr"
    assert choose(_page(""), config) == "ocr"


def test_garbled_text_goes_to_ocr(config: IngestConfig) -> None:
    garbled = "(cid:12)(cid:13)(cid:14) " * 10 + PROSE
    assert garbled_ratio(garbled) > config.max_garbled_ratio
    assert choose(_page(garbled), config) == "ocr"
    assert garbled_ratio("�" * 5 + "abcde") == 0.5
    assert garbled_ratio("") == 0.0


def test_borderless_table_routes_by_flags(config: IngestConfig) -> None:
    page = _page(PROSE, tables=(BORDERLESS,))
    assert choose(page, config) == "text"
    assert choose(page, replace(config, docling_enabled=True)) == "docling"
    assert choose(page, replace(config, vlm_enabled=True)) == "vlm"
    both = replace(config, docling_enabled=True, vlm_enabled=True)
    assert choose(page, both) == "docling"


def test_ruled_table_never_leaves_text(config: IngestConfig) -> None:
    ruled = replace(BORDERLESS, ruled=True)
    flags = replace(config, docling_enabled=True, vlm_enabled=True)
    assert choose(_page(PROSE, tables=(ruled,)), flags) == "text"


def test_fixture_pages_route_as_expected(register: Register, config: IngestConfig) -> None:
    table, table_path = register(TABLE_FILE)
    layout, layout_path = register(LAYOUT_FILE)
    assert parse_page(table, table_path, 1, config).route == "text"
    assert parse_page(layout, layout_path, 2, config).route == "text"


@pytest.mark.skipif(
    __import__("shutil").which("tesseract") is None, reason="tesseract binary not installed"
)
def test_scanned_page_routes_to_ocr(register: Register, config: IngestConfig) -> None:
    record, path = register(SCAN_FILE)
    assert parse_page(record, path, 1, config).route == "ocr"


def test_borderless_fixture_table_goes_to_docling_when_enabled(
    register: Register, config: IngestConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    record, path = register(LAYOUT_FILE)
    page = parse_page(record, path, 1, config)
    assert page.route == "text"
    (table,) = page.tables
    assert not table.ruled
    assert tuple(c.text for c in table.header) == BORDERLESS_ROWS[0]
    assert [tuple(c.text for c in row) for row in table.rows] == list(BORDERLESS_ROWS[1:])
    found = replace(table, table_id="T-p1-1", rows=table.rows[:1])

    def fake_docling(*args: object, **kwargs: object) -> tuple[TableData, ...]:
        return (found,)

    monkeypatch.setattr("amber.core.ingest.pages.docling_tables", fake_docling)
    docling_page = parse_page(record, path, 1, replace(config, docling_enabled=True))
    assert docling_page.route == "docling"
    assert docling_page.tables == (found,)
    assert docling_page.tokens == page.tokens


def test_vlm_route_needs_an_injected_caller(
    register: Register, config: IngestConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    record, path = register(LAYOUT_FILE)
    flags = replace(config, vlm_enabled=True)

    def always_vlm(*args: object) -> str:
        return "vlm"

    monkeypatch.setattr("amber.core.ingest.pages.choose", always_vlm)
    with pytest.raises(ValueError, match="VlmCaller"):
        parse_page(record, path, 1, flags)
    calls: list[tuple[int, int]] = []

    def caller(png: bytes, *, page_no: int, dpi: int) -> list[VlmWord]:
        assert png.startswith(b"\x89PNG")
        calls.append((page_no, dpi))
        return [VlmWord("SYN-vlm", (300.0, 300.0, 600.0, 350.0), 0.8)]

    page = parse_page(record, path, 1, flags, vlm_caller=caller)
    assert calls == [(1, 300)]
    assert page.route == "vlm"
    (token,) = page.tokens
    assert token.confidence == 0.8
    assert token.bbox == (72.0, 72.0, 144.0, 84.0)


def test_docling_unavailable_is_explicit(monkeypatch: pytest.MonkeyPatch) -> None:
    from amber.core.ingest import docling_route

    docling_route._converter.cache_clear()  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setitem(sys.modules, "docling.document_converter", None)
    monkeypatch.setitem(sys.modules, "docling", None)
    with pytest.raises(DoclingUnavailable):
        docling_tables(__import__("pathlib").Path("x.pdf"), 1, page_height=792, first_index=1)
    docling_route._converter.cache_clear()  # pyright: ignore[reportPrivateUsage]
