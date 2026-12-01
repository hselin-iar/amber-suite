"""Split-table stitcher (DOC3-overall §3.3): header repeat + column x-alignment.

The last table on page p continues as the first table on page p+1 when both have the same
column edges within tolerance. A repeated header on the continuation is dropped; otherwise its
first row is data. Rows equal to the header are removed anywhere in the stitched table. The
result keeps the first table's id and page, with `page_span` and `stitched_from`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from amber.core.ingest.models import Cell, TableData

__all__ = ["stitch_tables"]


def _edges(table: TableData) -> list[tuple[float, float]] | None:
    rows = (table.header, *table.rows)
    width = len(table.header)
    if any(len(row) != width for row in rows):
        return None
    edges: list[tuple[float, float]] = []
    for col in range(width):
        boxes = [box for row in rows if (box := row[col].bbox) is not None]
        if not boxes:
            return None
        edges.append((min(b[0] for b in boxes), max(b[2] for b in boxes)))
    return edges


def _texts(row: Sequence[Cell]) -> tuple[str, ...]:
    return tuple(cell.text for cell in row)


def _aligned(a: TableData, b: TableData, tolerance: float) -> bool:
    ea, eb = _edges(a), _edges(b)
    if ea is None or eb is None or len(ea) != len(eb):
        return False
    return all(
        abs(x0 - y0) <= tolerance and abs(x1 - y1) <= tolerance
        for (x0, x1), (y0, y1) in zip(ea, eb, strict=True)
    )


def _join(a: TableData, b: TableData) -> TableData:
    header = _texts(a.header)
    continuation = b.rows if _texts(b.header) == header else (b.header, *b.rows)
    rows = tuple(row for row in (*a.rows, *continuation) if _texts(row) != header)
    return replace(
        a,
        rows=rows,
        page_span=(*(a.page_span or (a.page_no,)), *(b.page_span or (b.page_no,))),
        stitched_from=(*(a.stitched_from or (a.table_id,)), *(b.stitched_from or (b.table_id,))),
    )


def stitch_tables(tables: Sequence[TableData], x_tolerance: float) -> tuple[TableData, ...]:
    """`tables` in document order (page, then position on the page)."""
    out: list[TableData] = []
    for index, table in enumerate(tables):
        previous = out[-1] if out else None
        last_page = (previous.page_span or (previous.page_no,))[-1] if previous else None
        first_on_page = index == 0 or tables[index - 1].page_no != table.page_no
        if (
            previous is not None
            and last_page is not None
            and table.page_no == last_page + 1
            and first_on_page
            and _is_last_on_its_page(tables, previous, last_page)
            and _aligned(previous, table, x_tolerance)
        ):
            out[-1] = _join(previous, table)
        else:
            out.append(table)
    return tuple(out)


def _is_last_on_its_page(tables: Sequence[TableData], candidate: TableData, page_no: int) -> bool:
    on_page = [t for t in tables if t.page_no == page_no]
    if not on_page:
        return False
    last = on_page[-1]
    return last.table_id == (candidate.stitched_from or (candidate.table_id,))[-1]
