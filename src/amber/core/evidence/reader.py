"""DocumentReader: the object behind `ctx.docs` (DOC3-overall §3.3; DOC4 A4).

pages, tokens, tables, cite and `open_original`. Reads are scope-checked against the run's
`scope_ids`; pages are parsed lazily on first access and cached by (hash, page, route).
`open_original` (CR-DOC3-schedule_risk-03) copies the stored bytes to a read-only temp file and
checks the copy's sha256 against `document_version_hash` before handing out the path.
"""

from __future__ import annotations

import hashlib
import os
import stat
import tempfile
from collections.abc import Callable, Collection
from pathlib import Path

from amber.core.contract.evidence import Evidence, Locator
from amber.core.contract.registries import TolerantDataClass
from amber.core.evidence.cite import cite
from amber.core.evidence.errors import EvidenceError, OriginalCorrupted, ScopeViolation
from amber.core.evidence.locator import Resolved, resolve
from amber.core.ingest import (
    DocumentRepoPort,
    IngestConfig,
    OriginalStore,
    document_tables,
    parse_page,
)
from amber.core.ingest.models import DocumentRecord, PageData, Route, TableData, Token

__all__ = ["DocumentReader"]


PageParser = Callable[[DocumentRecord, Path, int, IngestConfig], PageData]
TableParser = Callable[[DocumentRecord, Path, IngestConfig], tuple[TableData, ...]]


class DocumentReader:
    """`ctx.docs`. One instance per run: `scope_ids` are the run's readable scopes."""

    def __init__(
        self,
        repo: DocumentRepoPort,
        originals: OriginalStore,
        config: IngestConfig,
        *,
        scope_ids: Collection[str],
        temp_dir: Path | None = None,
        page_parser: PageParser = parse_page,
        table_parser: TableParser = document_tables,
    ) -> None:
        self._repo = repo
        self._originals = originals
        self._config = config
        self._scope_ids = frozenset(scope_ids)
        self._temp_dir = temp_dir
        self._parse_page = page_parser
        self._parse_tables = table_parser
        self._pages: dict[tuple[str, int, Route | None], PageData] = {}
        self._tables: dict[str, tuple[TableData, ...]] = {}

    # --- documents -------------------------------------------------------------------------

    def document(self, document_id: str) -> DocumentRecord:
        try:
            record = self._repo.get(document_id)
        except KeyError:
            raise EvidenceError(f"unknown document {document_id!r}") from None
        if record.scope_id not in self._scope_ids:
            raise ScopeViolation(
                f"document {document_id!r} is in scope {record.scope_id!r}, outside the run's "
                f"scopes"
            )
        return record

    def page_count(self, document_id: str) -> int:
        record = self.document(document_id)
        if record.page_count is None:
            raise EvidenceError(f"document {document_id!r} has no page count")
        return record.page_count

    def _source_path(self, record: DocumentRecord) -> Path:
        return self._originals.path(record.document_version_hash)

    # --- pages, tokens, tables -------------------------------------------------------------

    def page(self, document_id: str, page_no: int) -> PageData:
        record = self.document(document_id)
        key = (record.document_version_hash, page_no, None)
        cached = self._pages.get(key)
        if cached is not None:
            return cached
        count = record.page_count
        if count is not None and not 1 <= page_no <= count:
            raise EvidenceError(f"page {page_no} out of range 1..{count} in {document_id!r}")
        page = self._parse_page(record, self._source_path(record), page_no, self._config)
        self._pages[key] = page
        self._pages[(record.document_version_hash, page_no, page.route)] = page
        return page

    def tokens(self, document_id: str, page_no: int) -> tuple[Token, ...]:
        return self.page(document_id, page_no).tokens

    def tables(self, document_id: str) -> tuple[TableData, ...]:
        record = self.document(document_id)
        cached = self._tables.get(record.document_version_hash)
        if cached is None:
            cached = self._parse_tables(record, self._source_path(record), self._config)
            self._tables[record.document_version_hash] = cached
        return cached

    def resolve(self, document_id: str, locator: Locator) -> Resolved:
        page = self.page(document_id, locator.page)
        tables = self.tables(document_id) if locator.table_id is not None else ()
        return resolve(page, locator, tables)

    # --- cite ------------------------------------------------------------------------------

    def cite(
        self,
        document_id: str,
        locator: Locator,
        quote: str | None = None,
        data_class: TolerantDataClass | None = None,
        *,
        side: str | None = None,
        tier: str | None = None,
        claim_supported: str | None = None,
    ) -> Evidence:
        return cite(
            self,
            document_id,
            locator,
            quote,
            data_class,
            side=side,
            tier=tier,
            claim_supported=claim_supported,
        )

    # --- originals -------------------------------------------------------------------------

    def open_original(self, document_id: str) -> Path:
        """A read-only temp copy of the original bytes, hash-checked (CR-DOC3-schedule_risk-03).

        The caller owns the returned file and may delete it; the stored original is untouched.
        """
        record = self.document(document_id)
        data = self._originals.read(record.document_version_hash)
        if hashlib.sha256(data).hexdigest() != record.document_version_hash:
            raise OriginalCorrupted(
                f"original bytes of {document_id!r} do not match document_version_hash"
            )
        suffix = Path(record.path).suffix if record.path else ""
        fd, name = tempfile.mkstemp(prefix="amber-orig-", suffix=suffix, dir=self._temp_dir)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        path = Path(name)
        path.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        if hashlib.sha256(path.read_bytes()).hexdigest() != record.document_version_hash:
            path.unlink(missing_ok=True)
            raise OriginalCorrupted(f"temp copy of {document_id!r} failed its hash check")
        return path
