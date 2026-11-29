"""In-memory pages and a DocumentView fake for evidence/verifier unit tests (no PDFs)."""

from __future__ import annotations

import hashlib
from collections.abc import Collection, Sequence

from amber.core.contract.evidence import Locator
from amber.core.evidence.errors import EvidenceError, ScopeViolation
from amber.core.evidence.locator import Resolved, resolve
from amber.core.ingest.models import Cell, DocumentRecord, PageData, Route, TableData, Token

DOC = "DOC-SYN-TEST"
SCOPE = "S-1"


def text_page(
    lines: Sequence[str],
    *,
    page_no: int = 1,
    route: Route = "text",
    document_id: str = DOC,
    price: bool = False,
    tables: Sequence[TableData] = (),
) -> PageData:
    """One token per word; line i at y = 100 + 20*i; words 60 pt apart starting at x = 72."""
    tokens: list[Token] = []
    text = ""
    for li, line in enumerate(lines):
        if li:
            text += "\n"
        for wi, word in enumerate(line.split()):
            if wi:
                text += " "
            start = len(text)
            text += word
            x0 = 72.0 + 60.0 * wi
            y0 = 100.0 + 20.0 * li
            is_money = price and word.startswith("$")
            tokens.append(
                Token(
                    idx=len(tokens),
                    text=word,
                    bbox=(x0, y0, x0 + 50.0, y0 + 10.0),
                    char_span=(start, len(text)),
                    data_class="price" if is_money else None,
                    confidence=0.9 if route == "ocr" else None,
                )
            )
    return PageData(
        document_id=document_id,
        page_no=page_no,
        width=612.0,
        height=792.0,
        rotation=0,
        route=route,
        tokens=tuple(tokens),
        tables=tuple(tables),
        text_layer_chars=len(text),
        text=text,
    )


def table(table_id: str, rows: Sequence[Sequence[str]], *, page_no: int = 1) -> TableData:
    return TableData(
        table_id=table_id,
        page_no=page_no,
        header=tuple(Cell(f"c{i}") for i in range(len(rows[0]))),
        rows=tuple(tuple(Cell(v) for v in r) for r in rows),
    )


def record(
    document_id: str = DOC,
    *,
    scope_id: str = SCOPE,
    doc_type: str = "requirement",
    content: bytes = b"synthetic",
    pages: int = 1,
) -> DocumentRecord:
    return DocumentRecord(
        document_id=document_id,
        scope_id=scope_id,
        doc_type=doc_type,
        version=None,
        document_version_hash=hashlib.sha256(content).hexdigest(),
        path=None,
        page_count=pages,
    )


class FakeDocs:
    """DocumentView over in-memory records and pages, scope-checked like DocumentReader."""

    def __init__(self, scope_ids: Collection[str] = (SCOPE,)) -> None:
        self.scope_ids = frozenset(scope_ids)
        self.records: dict[str, DocumentRecord] = {}
        self.pages: dict[tuple[str, int], PageData] = {}

    def add(self, rec: DocumentRecord, *pages: PageData) -> None:
        self.records[rec.document_id] = rec
        for p in pages:
            self.pages[(rec.document_id, p.page_no)] = p

    def document(self, document_id: str) -> DocumentRecord:
        rec = self.records.get(document_id)
        if rec is None:
            raise EvidenceError(f"unknown document {document_id!r}")
        if rec.scope_id not in self.scope_ids:
            raise ScopeViolation(f"document {document_id!r} outside the run's scopes")
        return rec

    def page(self, document_id: str, page_no: int) -> PageData:
        self.document(document_id)
        page = self.pages.get((document_id, page_no))
        if page is None:
            raise EvidenceError(f"page {page_no} out of range in {document_id!r}")
        return page

    def tables(self, document_id: str) -> tuple[TableData, ...]:
        return tuple(t for (d, _), p in self.pages.items() if d == document_id for t in p.tables)

    def resolve(self, document_id: str, locator: Locator) -> Resolved:
        return resolve(self.page(document_id, locator.page), locator, self.tables(document_id))
