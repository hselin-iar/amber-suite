"""Ingest data model (DOC3-overall §3.3): documents, pages, tokens and tables.

These are core-internal value types. They mirror the store's `document`, `page`, `token` and
`doc_table` rows (§3.5) so the SQL repositories (A3) and the in-memory repository here hold the
same shapes. Coordinates are PDF points, origin top-left, after rotation normalisation; the
locked `Locator.bbox` (L-4) uses the same frame.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

__all__ = [
    "BBox",
    "Cell",
    "DocumentRecord",
    "IngestIssue",
    "PageData",
    "Route",
    "TableData",
    "Token",
]

BBox = tuple[float, float, float, float]
"""(x0, top, x1, bottom) in PDF points, origin top-left."""

Route = Literal["text", "ocr", "vlm", "docling", "tabular", "web"]
"""How a page's tokens were produced. `tabular` = schedule-file virtual tables
(CR-DOC3-schedule_risk-01, accepted hook-based); `web` = WEB- documents from a FetchReceipt."""


@dataclass(frozen=True)
class Token:
    """One word (or OCR word) with its box. `idx` is the reading-order index on the page."""

    idx: int
    text: str
    bbox: BBox | None
    """None only for `web` and `tabular` pages, which address text by `char_span` or cell."""
    font: str | None = None
    size: float | None = None
    color: str | None = None
    """Non-stroking fill colour as a hex string (#rrggbb) when known."""
    confidence: float | None = None
    """OCR/VLM confidence in [0, 1]; None for the text layer (exact)."""
    char_span: tuple[int, int] | None = None
    """[start, end) offsets into `PageData.text` (web pages; also set for text pages)."""
    data_class: Literal["price"] | None = None
    """`price` on money tokens of bid-side documents, tagged at ingest (bid_leveling Q-4)."""


@dataclass(frozen=True)
class Cell:
    text: str
    bbox: BBox | None = None
    data_class: Literal["price"] | None = None


@dataclass(frozen=True)
class TableData:
    """A table addressable by `Locator(page, table_id, row, col)`.

    `rows` holds data rows only, 1-based in locators (`rows[row - 1][col - 1]`); `header` is the
    header row (repeated headers removed by the stitcher). `page_span` lists the pages the table
    covers; `stitched_from` the per-page table ids it was built from.
    """

    table_id: str
    page_no: int
    """First page of the table (the locator's `page`)."""
    header: tuple[Cell, ...]
    rows: tuple[tuple[Cell, ...], ...]
    bbox: BBox | None = None
    page_span: tuple[int, ...] = ()
    stitched_from: tuple[str, ...] = ()
    ruled: bool = True
    """False when the table had no borders (route decision input)."""


@dataclass(frozen=True)
class PageData:
    document_id: str
    page_no: int
    """1-based."""
    width: float
    height: float
    rotation: int
    route: Route
    tokens: tuple[Token, ...]
    tables: tuple[TableData, ...] = ()
    text_layer_chars: int = 0
    text: str = ""
    """Page text in reading order: tokens joined by single spaces (newline between lines);
    every token's `char_span` indexes into it."""


@dataclass(frozen=True)
class DocumentRecord:
    """Mirrors the A3 store `DocumentRecord` (document table)."""

    document_id: str
    scope_id: str
    doc_type: str
    version: str | None
    document_version_hash: str
    """sha256 hex of the original bytes."""
    path: str | None
    page_count: int | None
    provenance: Mapping[str, Any] | None = field(default=None)


@dataclass(frozen=True)
class IngestIssue:
    """A located ingest observation the caller turns into a finding (§3.3).

    `hidden_text_present`: hidden/off-page/white/tiny text, reported and never followed.
    `page_unreadable`: OCR confidence below threshold; never silence.
    """

    kind: Literal["hidden_text_present", "page_unreadable"]
    document_id: str
    page_no: int
    bbox: BBox | None
    detail: str
    reason: str | None = None
    """Sub-kind, e.g. white_text, tiny_text, off_page, clipped, invisible_render_mode."""
