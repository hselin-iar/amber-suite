"""Split-table stitching (DOC3-overall §3.3): header repeat + column x-alignment."""

from __future__ import annotations

from amber.core.ingest import Cell, IngestConfig, TableData, document_tables, stitch_tables
from tests.integration.ingest.make_fixtures import TABLE_FILE
from tests.unit.ingest.conftest import Register

EDGES = ((50.0, 90.0), (90.0, 230.0), (230.0, 330.0))
HEADER = ("Line", "Item", "Qty")


def _row(texts: tuple[str, ...], top: float, shift: float = 0.0) -> tuple[Cell, ...]:
    return tuple(
        Cell(text=t, bbox=(x0 + shift, top, x1 + shift, top + 20))
        for t, (x0, x1) in zip(texts, EDGES, strict=True)
    )


def _table(
    page: int,
    n: int,
    rows: list[tuple[str, ...]],
    *,
    header: tuple[str, ...] = HEADER,
    shift: float = 0.0,
) -> TableData:
    return TableData(
        table_id=f"T-p{page}-{n}",
        page_no=page,
        header=_row(header, 60, shift),
        rows=tuple(_row(r, 80 + 20 * i, shift) for i, r in enumerate(rows)),
        page_span=(page,),
    )


def _texts(table: TableData) -> list[tuple[str, ...]]:
    return [tuple(c.text for c in row) for row in table.rows]


def test_repeated_header_is_dropped_and_ids_recorded() -> None:
    a = _table(1, 1, [("1", "a", "0.15")])
    b = _table(2, 1, [("2", "b", "12.070")])
    (out,) = stitch_tables([a, b], x_tolerance=2.0)
    assert out.table_id == "T-p1-1"
    assert out.page_no == 1
    assert out.page_span == (1, 2)
    assert out.stitched_from == ("T-p1-1", "T-p2-1")
    assert _texts(out) == [("1", "a", "0.15"), ("2", "b", "12.070")]


def test_aligned_continuation_without_header_keeps_first_row_as_data() -> None:
    a = _table(1, 1, [("1", "a", "0.15")])
    b = _table(2, 1, [("3", "c", "1.0")], header=("2", "b", "12.070"))
    (out,) = stitch_tables([a, b], x_tolerance=2.0)
    assert _texts(out) == [("1", "a", "0.15"), ("2", "b", "12.070"), ("3", "c", "1.0")]


def test_misaligned_columns_are_not_stitched() -> None:
    a = _table(1, 1, [("1", "a", "0.15")])
    b = _table(2, 1, [("2", "b", "1")], shift=10.0)
    assert stitch_tables([a, b], x_tolerance=2.0) == (a, b)


def test_tables_on_non_consecutive_pages_are_not_stitched() -> None:
    a = _table(1, 1, [("1", "a", "0.15")])
    b = _table(3, 1, [("2", "b", "1")])
    assert stitch_tables([a, b], x_tolerance=2.0) == (a, b)


def test_only_last_table_on_a_page_joins_first_on_next() -> None:
    a1 = _table(1, 1, [("1", "a", "1")])
    a2 = _table(1, 2, [("9", "z", "9")], header=("X", "Y", "Z"), shift=10.0)
    b = _table(2, 1, [("2", "b", "2")])
    out = stitch_tables([a1, a2, b], x_tolerance=2.0)
    assert [t.table_id for t in out] == ["T-p1-1", "T-p1-2", "T-p2-1"]


def test_three_page_chain_and_duplicated_header_rows_removed() -> None:
    a = _table(1, 1, [("1", "a", "1"), HEADER, ("2", "b", "2")])
    b = _table(2, 1, [("3", "c", "3")])
    c = _table(3, 1, [("4", "d", "4")])
    (out,) = stitch_tables([a, b, c], x_tolerance=2.0)
    assert out.page_span == (1, 2, 3)
    assert out.stitched_from == ("T-p1-1", "T-p2-1", "T-p3-1")
    assert [r[0] for r in _texts(out)] == ["1", "2", "3", "4"]


def test_fixture_table_stitches_across_two_pages(register: Register, config: IngestConfig) -> None:
    record, path = register(TABLE_FILE)
    (table,) = document_tables(record, path, config)
    assert table.page_span == (1, 2)
    assert table.stitched_from == ("T-p1-1", "T-p2-1")
    assert len(table.rows) == 60
