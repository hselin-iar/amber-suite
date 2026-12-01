"""register_document: hash, store and record a document (DOC3-overall §3.3).

Idempotent per sha256 (`document_version_hash`): registering the same bytes again returns the
existing record and writes nothing. Provenance is stored as a plain mapping on the record.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Literal

import pypdfium2 as pdfium  # pyright: ignore[reportMissingTypeStubs]
import pypdfium2.raw as pdfium_c  # pyright: ignore[reportMissingTypeStubs]

from amber.core.contract.base import StrictModel
from amber.core.contract.ids import digest26
from amber.core.ingest.models import DocumentRecord
from amber.core.ingest.repo import DocumentRepoPort, OriginalStore
from amber.core.ingest.tabular import tabular_reader_for

__all__ = ["DocumentEncrypted", "Provenance", "is_pdf", "pdf_page_count", "register_document"]


class DocumentEncrypted(Exception):
    """The PDF needs a password. The caller maps this to DOCUMENT_MISSING plus an open item
    asking for an unlocked copy (DOC3-overall §3.3 error handling)."""


class Provenance(StrictModel):
    origin: Literal["synthetic", "public", "user"]
    generator_version: str | None = None
    seed: int | None = None
    source_url: str | None = None
    licence_tier: str | None = None


def is_pdf(data: bytes) -> bool:
    return data[:1024].lstrip().startswith(b"%PDF-")


def pdf_page_count(data: bytes | Path) -> int:
    """Page count via pdfium; DocumentEncrypted when a password is required."""
    try:
        document = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as error:
        if getattr(error, "err_code", None) == pdfium_c.FPDF_ERR_PASSWORD:
            raise DocumentEncrypted("PDF requires a password") from error
        raise
    try:
        return len(document)
    finally:
        document.close()


def register_document(
    repo: DocumentRepoPort,
    originals: OriginalStore,
    *,
    scope_id: str,
    data: bytes | Path,
    doc_type: str,
    provenance: Provenance,
    version: str | None = None,
    document_id: str | None = None,
    page_count: int | None = None,
) -> DocumentRecord:
    raw = data.read_bytes() if isinstance(data, Path) else data
    sha256 = hashlib.sha256(raw).hexdigest()
    existing = repo.by_hash(sha256)
    if existing is not None:
        return existing
    if is_pdf(raw):
        page_count = pdf_page_count(raw)
    _, stored = originals.put(raw)
    reader = tabular_reader_for(doc_type)
    if reader is not None and page_count is None:
        page_count = len(reader.read_tables(stored))
    record = DocumentRecord(
        document_id=document_id or "DOC-" + digest26({"sha256": sha256}),
        scope_id=scope_id,
        doc_type=doc_type,
        version=version,
        document_version_hash=sha256,
        path=str(stored),
        page_count=page_count,
        provenance=provenance.model_dump(mode="json"),
    )
    repo.add(record)
    return record
