"""WEB- documents from a FetchReceipt + WARC response record (DOC3-overall §3.3).

trafilatura (>= 1.8) extracts the main text from the HTTP payload. The page is page 1, route
"web": tokens split on whitespace, `char_span` into the extracted text, no bbox. The stored
original is the WARC record; the payload must hash to the receipt's `content_hash`.
"""

from __future__ import annotations

import hashlib
import io
from collections.abc import Iterable
from typing import BinaryIO, Protocol, cast

import trafilatura  # pyright: ignore[reportMissingTypeStubs]
from warcio.archiveiterator import ArchiveIterator  # pyright: ignore[reportMissingTypeStubs]

from amber.core.contract.evidence import FetchReceipt
from amber.core.contract.ids import web_document_id
from amber.core.ingest.models import DocumentRecord, PageData, Token
from amber.core.ingest.register import Provenance
from amber.core.ingest.repo import DocumentRepoPort, OriginalStore

__all__ = ["WebRecordError", "register_web_document", "web_page", "web_page_from_warc"]

WEB_DOC_TYPE = "web"


class WebRecordError(ValueError):
    """No matching response record, or its payload does not match the receipt's hash."""


class _Headers(Protocol):
    def get_header(self, name: str) -> str | None: ...


class _Record(Protocol):
    rec_type: str
    rec_headers: _Headers

    def content_stream(self) -> BinaryIO: ...


def _payload(warc_bytes: bytes, warc_record_id: str | None) -> bytes:
    stream = io.BytesIO(warc_bytes)
    for record in cast("Iterable[_Record]", ArchiveIterator(stream)):
        if record.rec_type != "response":
            continue
        if warc_record_id and record.rec_headers.get_header("WARC-Record-ID") != warc_record_id:
            continue
        return record.content_stream().read()
    raise WebRecordError(f"no WARC response record {warc_record_id or ''}".strip())


def _main_text(payload: bytes) -> str:
    html = payload.decode("utf-8", errors="replace")
    text: str | None = trafilatura.extract(  # pyright: ignore[reportUnknownMemberType]
        html, include_comments=False, include_tables=True, deduplicate=False
    )
    return text or ""


def _tokens(text: str) -> tuple[Token, ...]:
    tokens: list[Token] = []
    offset = 0
    for line in text.split("\n"):
        position = 0
        for word in line.split():
            start = line.index(word, position)
            position = start + len(word)
            tokens.append(
                Token(
                    idx=len(tokens),
                    text=word,
                    bbox=None,
                    char_span=(offset + start, offset + position),
                )
            )
        offset += len(line) + 1
    return tuple(tokens)


def web_page_from_warc(
    document_id: str, warc_bytes: bytes, *, warc_record_id: str | None, content_hash: str | None
) -> PageData:
    payload = _payload(warc_bytes, warc_record_id)
    if content_hash is not None and hashlib.sha256(payload).hexdigest() != content_hash:
        raise WebRecordError("WARC payload does not match the receipt content_hash")
    text = _main_text(payload)
    return PageData(
        document_id=document_id,
        page_no=1,
        width=0.0,
        height=0.0,
        rotation=0,
        route="web",
        tokens=_tokens(text),
        text_layer_chars=sum(1 for ch in text if not ch.isspace()),
        text=text,
    )


def web_page(record: DocumentRecord, receipt: FetchReceipt, warc_record_bytes: bytes) -> PageData:
    return web_page_from_warc(
        record.document_id,
        warc_record_bytes,
        warc_record_id=receipt.warc_record_id,
        content_hash=receipt.content_hash,
    )


def register_web_document(
    repo: DocumentRepoPort,
    originals: OriginalStore,
    *,
    scope_id: str,
    receipt: FetchReceipt,
    warc_bytes: bytes,
    provenance: Provenance,
) -> DocumentRecord:
    """Store the WARC bytes and record a `web` document with id `WEB-<26>`.

    The id hashes the receipt's final URL and content hash, so the same page content gets the
    same id. Idempotent per WARC sha256, like `register_document`.
    """
    sha256 = hashlib.sha256(warc_bytes).hexdigest()
    existing = repo.by_hash(sha256)
    if existing is not None:
        return existing
    document_id = web_document_id(
        {"final_url": receipt.final_url, "content_hash": receipt.content_hash}
    )
    web_page_from_warc(
        document_id,
        warc_bytes,
        warc_record_id=receipt.warc_record_id,
        content_hash=receipt.content_hash,
    )
    _, stored = originals.put(warc_bytes)
    record = DocumentRecord(
        document_id=document_id,
        scope_id=scope_id,
        doc_type=WEB_DOC_TYPE,
        version=None,
        document_version_hash=sha256,
        path=str(stored),
        page_count=1,
        provenance={
            **provenance.model_dump(mode="json"),
            "fetch_receipt_id": receipt.receipt_id,
            "url": receipt.final_url,
            "warc_record_id": receipt.warc_record_id,
            "content_hash": receipt.content_hash,
            "retrieved_at": receipt.fetched_at.isoformat(),
        },
    )
    repo.add(record)
    return record
