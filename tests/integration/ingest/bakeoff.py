"""A4 parser bake-off: pdfplumber (default text route) vs Docling (trial) on the committed fixtures.

Run: `uv run --frozen --group docling python -m tests.integration.ingest.bakeoff`.
Measures exact rows on the 60-row table, decimal fidelity (planted strings byte for byte), planted
layout strings, and parse time per page cold (first parse, caches cleared) and cached (second
call). Docling needs its layout/TableFormer weights; if loading or downloading them fails, its
column is reported NOT RUN with the error. Results go to stdout as JSON for ADR 0002.
"""

from __future__ import annotations

import importlib
import json
import tempfile
import time
from pathlib import Path
from typing import Any

from amber.core.ingest import (
    InMemoryDocumentRepo,
    OriginalStore,
    Provenance,
    document_tables,
    load_ingest_config,
    parse_page,
    register_document,
)
from amber.core.ingest import pages as pages_module
from tests.integration.ingest.make_fixtures import (
    BORDERLESS_ROWS,
    DECIMAL_CANARIES,
    DECIMAL_COMMA,
    FIXTURES,
    LAYOUT_FILE,
    LAYOUT_LINES,
    TABLE_FILE,
    TABLE_HEADER,
    TABLE_ROWS,
)

LAYOUT_DECIMALS = (DECIMAL_COMMA, "12.070", *[v for row in BORDERLESS_ROWS[1:] for v in row[1:]])


def _clear_caches() -> None:
    pages_module._text_layer.cache_clear()  # pyright: ignore[reportPrivateUsage]
    pages_module._ocr.cache_clear()  # pyright: ignore[reportPrivateUsage]


def _row_matches(rows: list[tuple[str, ...]]) -> int:
    planted = set(TABLE_ROWS)
    return sum(1 for row in rows if row in planted)


def pdfplumber_side() -> dict[str, Any]:
    config = load_ingest_config()
    with tempfile.TemporaryDirectory() as tmp:
        repo, originals = InMemoryDocumentRepo(), OriginalStore(Path(tmp))
        prov = Provenance(origin="synthetic", generator_version="A4-bakeoff")
        results: dict[str, Any] = {}
        for name in (TABLE_FILE, LAYOUT_FILE):
            record = register_document(
                repo,
                originals,
                scope_id="BAKEOFF",
                data=FIXTURES / name,
                doc_type="spec",
                provenance=prov,
            )
            path = originals.path(record.document_version_hash)
            count = record.page_count or 0
            _clear_caches()
            start = time.perf_counter()
            pages = [parse_page(record, path, n, config) for n in range(1, count + 1)]
            cold = (time.perf_counter() - start) / count
            start = time.perf_counter()
            for n in range(1, count + 1):
                parse_page(record, path, n, config)
            cached = (time.perf_counter() - start) / count
            tokens = {t.text for p in pages for t in p.tokens}
            entry: dict[str, Any] = {
                "cold_ms_per_page": round(cold * 1000, 2),
                "cached_ms_per_page": round(cached * 1000, 4),
            }
            if name == TABLE_FILE:
                tables = document_tables(record, path, config)
                rows = [tuple(c.text for c in r) for t in tables for r in t.rows]
                cells = {c for r in rows for c in r}
                entry |= {
                    "tables": len(tables),
                    "rows": len(rows),
                    "exact_rows": _row_matches(rows),
                    "header_ok": [tuple(c.text for c in t.header) for t in tables]
                    == [TABLE_HEADER],
                    "decimals_in_cells": sum(1 for d in DECIMAL_CANARIES if d in cells),
                    "decimals_in_tokens": sum(1 for d in DECIMAL_CANARIES if d in tokens),
                    "decimals_total": len(DECIMAL_CANARIES),
                }
            else:
                text = "\n".join(p.text for p in pages)
                entry |= {
                    "planted_lines_found": sum(1 for line in LAYOUT_LINES if line[0] in text),
                    "planted_lines_total": len(LAYOUT_LINES),
                    "decimals_in_tokens": sum(1 for d in LAYOUT_DECIMALS if d in tokens),
                    "decimals_total": len(LAYOUT_DECIMALS),
                    "borderless_tables": sum(1 for p in pages for t in p.tables if not t.ruled),
                }
            results[name] = entry
        return results


def _docling_cells(table: Any) -> list[tuple[str, ...]]:
    data: Any = table.data
    grid = [["" for _ in range(int(data.num_cols))] for _ in range(int(data.num_rows))]
    for cell in data.table_cells:
        grid[int(cell.start_row_offset_idx)][int(cell.start_col_offset_idx)] = str(cell.text)
    return [tuple(row) for row in grid]


def docling_side() -> dict[str, Any]:
    try:
        module: Any = importlib.import_module("docling.document_converter")
        converter: Any = module.DocumentConverter()
        results: dict[str, Any] = {}
        for name in (TABLE_FILE, LAYOUT_FILE):
            path = FIXTURES / name
            start = time.perf_counter()
            first: Any = converter.convert(path)
            cold = time.perf_counter() - start
            start = time.perf_counter()
            converter.convert(path)
            warm = time.perf_counter() - start
            document: Any = first.document
            count = max(1, len(document.pages))
            text = str(document.export_to_markdown())
            grids = [_docling_cells(t) for t in document.tables]
            rows = [r for g in grids for r in g if r != TABLE_HEADER]
            cells = {c for r in rows for c in r}
            entry: dict[str, Any] = {
                "cold_ms_per_page_incl_model_load": round(cold * 1000 / count, 2),
                "warm_ms_per_page": round(warm * 1000 / count, 2),
                "tables": len(grids),
            }
            if name == TABLE_FILE:
                entry |= {
                    "rows": len(rows),
                    "exact_rows": _row_matches(rows),
                    "decimals_in_cells": sum(1 for d in DECIMAL_CANARIES if d in cells),
                    "decimals_in_text": sum(1 for d in DECIMAL_CANARIES if d in text),
                    "decimals_total": len(DECIMAL_CANARIES),
                }
            else:
                entry |= {
                    "planted_lines_found": sum(1 for line in LAYOUT_LINES if line[0] in text),
                    "planted_lines_total": len(LAYOUT_LINES),
                    "decimals_in_text": sum(1 for d in LAYOUT_DECIMALS if d in text),
                    "decimals_total": len(LAYOUT_DECIMALS),
                }
            results[name] = entry
        return results
    except Exception as error:  # report, never hide: the ADR records NOT RUN with the reason
        return {"status": "NOT RUN", "error": f"{type(error).__name__}: {error}"[:500]}


def main() -> None:
    print(json.dumps({"pdfplumber": pdfplumber_side(), "docling": docling_side()}, indent=2))


if __name__ == "__main__":
    main()
