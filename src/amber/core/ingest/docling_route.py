"""Docling TRIAL route (DOC3-overall §3.15, CR-overall-02), behind `router.docling_enabled`.

Used for pages whose tables have no borders. Docling lives in the optional `docling` uv group
and is imported lazily, so the core install never needs it. Docling's layout and TableFormer
weights must be pre-baked: this module never downloads anything on purpose, and a missing
install raises DoclingUnavailable.
"""

from __future__ import annotations

import importlib
from functools import cache
from pathlib import Path
from typing import Any

from amber.core.ingest.models import BBox, Cell, TableData

__all__ = ["DoclingUnavailable", "docling_tables", "table_from_docling"]


class DoclingUnavailable(RuntimeError):
    """The optional `docling` group is not installed (uv sync --group docling)."""


@cache
def _converter() -> Any:
    try:
        module: Any = importlib.import_module("docling.document_converter")
    except ImportError as error:
        raise DoclingUnavailable(
            "docling is not installed (optional uv group `docling`)"
        ) from error
    return module.DocumentConverter()


def _box(bbox: Any, page_height: float) -> BBox | None:
    if bbox is None:
        return None
    top_left: Any = bbox.to_top_left_origin(page_height=page_height)
    return (float(top_left.l), float(top_left.t), float(top_left.r), float(top_left.b))


def table_from_docling(table: Any, page_no: int, page_height: float, table_id: str) -> TableData:
    """A Docling TableItem as TableData (row 0 = header; spanned cells repeat their text)."""
    data: Any = table.data
    rows, cols = int(data.num_rows), int(data.num_cols)
    grid: list[list[Cell]] = [[Cell(text="") for _ in range(cols)] for _ in range(rows)]
    for cell in data.table_cells:
        item = Cell(text=str(cell.text), bbox=_box(cell.bbox, page_height))
        for r in range(int(cell.start_row_offset_idx), int(cell.end_row_offset_idx)):
            for c in range(int(cell.start_col_offset_idx), int(cell.end_col_offset_idx)):
                grid[r][c] = item
    prov: Any = table.prov[0] if table.prov else None
    return TableData(
        table_id=table_id,
        page_no=page_no,
        header=tuple(grid[0]) if grid else (),
        rows=tuple(tuple(row) for row in grid[1:]),
        bbox=_box(prov.bbox, page_height) if prov is not None else None,
        page_span=(page_no,),
        ruled=False,
    )


def docling_tables(
    path: Path, page_no: int, *, page_height: float, first_index: int
) -> tuple[TableData, ...]:
    """Tables Docling finds on one page; ids continue the page's numbering from `first_index`."""
    result: Any = _converter().convert(path, page_range=(page_no, page_no))
    tables: list[TableData] = []
    for table in result.document.tables:
        table_id = f"T-p{page_no}-{first_index + len(tables)}"
        tables.append(table_from_docling(table, page_no, page_height, table_id))
    return tuple(tables)
