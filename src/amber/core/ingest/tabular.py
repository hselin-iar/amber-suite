"""Tabular route hook (CR-DOC3-schedule_risk-01, accepted hook-based).

core never parses schedule files. A specialist track registers a `TabularReader` per doc_type;
the reader turns the stored original into virtual tables of raw stored values (strings). Each
table becomes one page: `page_no` = 1-based table index, `table_id` = table name, and cells
address as `Locator(page, table_id, row, col)` with 1-based data rows.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from amber.core.ingest.models import Cell, DocumentRecord, PageData, TableData

__all__ = [
    "TabularReader",
    "VirtualTable",
    "register_tabular_reader",
    "tabular_pages",
    "tabular_reader_for",
]


@dataclass(frozen=True)
class VirtualTable:
    name: str
    header: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    """Raw stored values, as strings, in file order."""


class TabularReader(Protocol):
    def read_tables(self, path: Path) -> Sequence[VirtualTable]: ...


_READERS: dict[str, TabularReader] = {}


def register_tabular_reader(doc_type: str, reader: TabularReader) -> None:
    """Register (or replace) the reader for a doc_type, e.g. `schedule`."""
    _READERS[doc_type] = reader


def tabular_reader_for(doc_type: str) -> TabularReader | None:
    return _READERS.get(doc_type)


def _table(table: VirtualTable, index: int) -> TableData:
    return TableData(
        table_id=table.name,
        page_no=index,
        header=tuple(Cell(text=value) for value in table.header),
        rows=tuple(tuple(Cell(text=value) for value in row) for row in table.rows),
        page_span=(index,),
        ruled=True,
    )


def tabular_pages(
    record: DocumentRecord, path: Path, reader: TabularReader
) -> tuple[PageData, ...]:
    pages: list[PageData] = []
    for index, table in enumerate(reader.read_tables(path), start=1):
        pages.append(
            PageData(
                document_id=record.document_id,
                page_no=index,
                width=0.0,
                height=0.0,
                rotation=0,
                route="tabular",
                tokens=(),
                tables=(_table(table, index),),
            )
        )
    return tuple(pages)
