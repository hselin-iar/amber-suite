"""Lazy per-page parsing, document tables and ingest issues (DOC3-overall §3.3).

`parse_page` runs the text route, asks `router.choose` and re-parses through OCR, Docling or the
VLM route when told to. Results are cached by (document hash, page, config) and the route is
part of the result. Schedule-like doc types with a registered TabularReader use the tabular
route; `web` documents are rebuilt from their stored WARC record. Money tokens and cells on
bid-side documents (`price_tagging.doc_types`) get `data_class="price"` (bid_leveling Q-4).
"""

from __future__ import annotations

import re
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from typing import Final

from amber.core.ingest.config import IngestConfig
from amber.core.ingest.docling_route import docling_tables
from amber.core.ingest.models import Cell, DocumentRecord, IngestIssue, PageData, TableData, Token
from amber.core.ingest.ocr import ocr_page
from amber.core.ingest.pdf_text import TextLayer, extract_text_layer
from amber.core.ingest.register import image_size, is_image, is_pdf, pdf_page_count
from amber.core.ingest.router import choose
from amber.core.ingest.stitch import stitch_tables
from amber.core.ingest.tabular import tabular_pages, tabular_reader_for
from amber.core.ingest.vlm import VlmCaller, vlm_page
from amber.core.ingest.web import WEB_DOC_TYPE, web_page_from_warc

__all__ = ["document_tables", "is_money", "parse_page", "scan_issues"]

_SIGN: Final = r"[-\u2212+]?"
_CURRENCY: Final = r"(?:[$€£¥]\s?|(?:USD|EUR|GBP|CAD|AUD)\s?)"
_DOT2: Final = r"(?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2}"
_COMMA2: Final = r"(?:\d{1,3}(?:\.\d{3})+|\d+),\d{2}"
_INT: Final = r"(?:\d{1,3}(?:,\d{3})+|\d+)"
_SCALE: Final = r"(?:\s?(?:[kKmMbB]|MM|mm|bn|BN|thousand|million|billion)\b)?"
_MONEY: Final = re.compile(
    rf"\(?{_SIGN}(?:{_CURRENCY}{_SIGN}(?:{_DOT2}|{_COMMA2}|{_INT}(?:\.\d+)?){_SCALE}"
    rf"|(?:{_DOT2}|{_COMMA2})(?:\s?{_CURRENCY})?)\)?"
)
_EDGE_PUNCT: Final = ".,;:!?\"'"
_CURRENCY_ONLY: Final = re.compile(r"^(?:[$€£¥]|USD|EUR|GBP|CAD|AUD)$")


def is_money(text: str) -> bool:
    """A currency amount, or a number with exactly two decimals (1,234.50 / 1.234,56).

    Trailing sentence punctuation is ignored ("$12,500.00."), and a cell or phrase counts when
    any part of it is money ("Total $12,500.00"): tagging fails closed, over-tagging is safe.
    """
    stripped = text.strip().strip(_EDGE_PUNCT)
    return bool(_MONEY.fullmatch(stripped)) or _has_money(text)


def _has_money(text: str) -> bool:
    for m in _MONEY.finditer(text):
        piece = m.group(0).strip()
        if any(ch.isdigit() for ch in piece) and (
            re.search(_CURRENCY, piece)
            or re.search(rf"^\(?{_SIGN}(?:{_DOT2}|{_COMMA2})\)?$", piece)
        ):
            start, end = m.span()
            before = text[start - 1] if start > 0 else " "
            after = text[end] if end < len(text) else " "
            if not (
                before.isalnum()
                or after.isalnum()
                or (after in ".," and text[end + 1 : end + 2].isdigit())
            ):
                return True
    return False


def _tag_token(token: Token) -> Token:
    return replace(token, data_class="price") if is_money(token.text) else token


def _tag_cell(cell: Cell) -> Cell:
    return replace(cell, data_class="price") if is_money(cell.text) else cell


def _tag_table(table: TableData) -> TableData:
    return replace(
        table,
        header=tuple(_tag_cell(c) for c in table.header),
        rows=tuple(tuple(_tag_cell(c) for c in row) for row in table.rows),
    )


def _price_tagged(page: PageData) -> PageData:
    tokens = [_tag_token(t) for t in page.tokens]
    for i in range(1, len(tokens)):
        # "$ 1,234": a bare currency token tags the number after it, and itself.
        if _CURRENCY_ONLY.match(tokens[i - 1].text.strip()) and any(
            ch.isdigit() for ch in tokens[i].text
        ):
            tokens[i - 1] = replace(tokens[i - 1], data_class="price")
            tokens[i] = replace(tokens[i], data_class="price")
    return replace(
        page,
        tokens=tuple(tokens),
        tables=tuple(_tag_table(t) for t in page.tables),
    )


@lru_cache(maxsize=1024)
def _text_layer(
    sha256: str, path: str, document_id: str, page_no: int, config: IngestConfig
) -> TextLayer:
    del sha256  # cache key only: the path is content-addressed
    return extract_text_layer(Path(path), document_id, page_no, config)


@lru_cache(maxsize=256)
def _ocr(
    sha256: str, path: str, document_id: str, page_no: int, base: PageData, dpi: int
) -> PageData:
    del sha256
    return ocr_page(
        Path(path),
        document_id,
        page_no,
        width=base.width,
        height=base.height,
        rotation=base.rotation,
        dpi=dpi,
    )


@lru_cache(maxsize=256)
def _docling(sha256: str, path: str, base: PageData) -> PageData:
    del sha256
    ruled = tuple(t for t in base.tables if t.ruled)
    found = docling_tables(
        Path(path), base.page_no, page_height=base.height, first_index=len(ruled) + 1
    )
    return replace(base, route="docling", tables=ruled + found)


def _is_image_path(path: Path) -> bool:
    with path.open("rb") as fh:
        return is_image(fh.read(32))


def _page_count(record: DocumentRecord, path: Path) -> int:
    if record.page_count is not None:
        return record.page_count
    with path.open("rb") as fh:
        head = fh.read(1024)
    if is_image(head):
        return 1
    if not is_pdf(head):
        raise ValueError(
            f"{record.document_id} ({record.doc_type}) is not a PDF or tabular page document"
        )
    return pdf_page_count(path)


def parse_page(
    record: DocumentRecord,
    path: Path,
    page_no: int,
    config: IngestConfig,
    *,
    vlm_caller: VlmCaller | None = None,
) -> PageData:
    """One page (1-based), parsed lazily. `vlm_caller` is needed only when `vlm_enabled`."""
    reader = tabular_reader_for(record.doc_type)
    if reader is not None:
        pages = tabular_pages(record, path, reader)
        if not 1 <= page_no <= len(pages):
            raise IndexError(f"{record.document_id} has no table {page_no}")
        page = pages[page_no - 1]
        return _price_tagged(page) if record.doc_type in config.price_doc_types else page
    if record.doc_type == WEB_DOC_TYPE:
        if page_no != 1:
            raise IndexError(f"{record.document_id} is a web document with one page")
        provenance = record.provenance or {}
        return web_page_from_warc(
            record.document_id,
            path.read_bytes(),
            warc_record_id=provenance.get("warc_record_id"),
            content_hash=provenance.get("content_hash"),
        )
    if not 1 <= page_no <= _page_count(record, path):
        raise IndexError(f"{record.document_id} has no page {page_no}")
    if _is_image_path(path):
        w_px, h_px = image_size(path)
        width_pt = float(w_px * 72.0 / config.ui_dpi)
        height_pt = float(h_px * 72.0 / config.ui_dpi)
        if vlm_caller is not None:
            return vlm_page(
                path,
                record.document_id,
                page_no,
                vlm_caller,
                width=width_pt,
                height=height_pt,
                rotation=0,
                dpi=config.ocr_dpi,
            )
        return PageData(
            document_id=record.document_id,
            page_no=page_no,
            width=width_pt,
            height=height_pt,
            rotation=0,
            route="vlm",
            tokens=(),
            text="",
        )
    sha, where = record.document_version_hash, str(path)
    base = _text_layer(sha, where, record.document_id, page_no, config).page
    route = choose(base, config)
    if route == "ocr":
        page = _ocr(sha, where, record.document_id, page_no, base, config.ocr_dpi)
    elif route == "docling":
        page = _docling(sha, where, base)
    elif route == "vlm":
        if vlm_caller is None:
            raise ValueError("router chose the VLM route (vlm_enabled) but no VlmCaller was given")
        page = vlm_page(
            path,
            record.document_id,
            page_no,
            vlm_caller,
            width=base.width,
            height=base.height,
            rotation=base.rotation,
            dpi=config.ocr_dpi,
        )
    else:
        page = base
    if record.doc_type in config.price_doc_types:
        page = _price_tagged(page)
    return page


def document_tables(
    record: DocumentRecord, path: Path, config: IngestConfig
) -> tuple[TableData, ...]:
    """All tables in document order; tables split across pages are stitched."""
    reader = tabular_reader_for(record.doc_type)
    if reader is not None:
        pages = tabular_pages(record, path, reader)
        if record.doc_type in config.price_doc_types:
            pages = tuple(_price_tagged(p) for p in pages)
        return tuple(t for page in pages for t in page.tables)
    if record.doc_type == WEB_DOC_TYPE:
        return ()
    per_page = [
        table
        for page_no in range(1, _page_count(record, path) + 1)
        for table in parse_page(record, path, page_no, config).tables
    ]
    return stitch_tables(per_page, config.stitch_x_tolerance_pt)


def scan_issues(
    record: DocumentRecord, path: Path, config: IngestConfig
) -> tuple[IngestIssue, ...]:
    """`hidden_text_present` per hidden run; `page_unreadable` for OCR pages below threshold."""
    if tabular_reader_for(record.doc_type) is not None or record.doc_type == WEB_DOC_TYPE:
        return ()
    if _is_image_path(path):
        return ()
    issues: list[IngestIssue] = []
    sha, where = record.document_version_hash, str(path)
    for page_no in range(1, _page_count(record, path) + 1):
        layer = _text_layer(sha, where, record.document_id, page_no, config)
        issues.extend(layer.hidden)
        if choose(layer.page, config) != "ocr":
            continue
        page = _ocr(sha, where, record.document_id, page_no, layer.page, config.ocr_dpi)
        confidences = [t.confidence for t in page.tokens if t.confidence is not None]
        if confidences:
            mean = sum(confidences) / len(confidences)
            if mean >= config.ocr_min_confidence:
                continue
            detail = f"mean OCR word confidence {mean:.2f} is below {config.ocr_min_confidence:.2f}"
        elif layer.has_images:
            detail = "OCR found no words on an image page"
        else:
            continue
        issues.append(
            IngestIssue(
                kind="page_unreadable",
                document_id=record.document_id,
                page_no=page_no,
                bbox=None,
                detail=detail,
            )
        )
    return tuple(issues)
