"""WEB- documents from a FetchReceipt + WARC record (DOC3-overall §3.3, trafilatura)."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

import pytest

from amber.core.contract.evidence import FetchReceipt
from amber.core.contract.ids import web_document_id
from amber.core.ingest import (
    IngestConfig,
    InMemoryDocumentRepo,
    OriginalStore,
    Provenance,
    WebRecordError,
    document_tables,
    parse_page,
    register_web_document,
    scan_issues,
    web_page,
)
from tests.integration.ingest.make_fixtures import (
    FIXTURES,
    WARC_BOILERPLATE,
    WARC_FILE,
    WARC_HTML,
    WARC_MAIN_SENTENCE,
    WARC_RECORD_ID,
    WARC_URL,
)

WARC = (FIXTURES / WARC_FILE).read_bytes()


def _receipt(content_hash: str | None = None) -> FetchReceipt:
    return FetchReceipt(
        receipt_id="RCPT-SYN-1",
        url=WARC_URL,
        final_url=WARC_URL,
        http_status=200,
        fetched_at=datetime(2026, 11, 28, tzinfo=UTC),
        content_hash=content_hash or hashlib.sha256(WARC_HTML.encode()).hexdigest(),
        warc_record_id=WARC_RECORD_ID,
        provider="snapshot",
        terms_decision="allowed",
        liveness_checked_at=None,
    )


def _register(tmp_path: Path):
    repo, originals = InMemoryDocumentRepo(), OriginalStore(tmp_path)
    record = register_web_document(
        repo,
        originals,
        scope_id="SCOPE-1",
        receipt=_receipt(),
        warc_bytes=WARC,
        provenance=Provenance(origin="public", source_url=WARC_URL, licence_tier="snapshot"),
    )
    return repo, originals, record


def test_register_web_document(tmp_path: Path) -> None:
    repo, originals, record = _register(tmp_path)
    receipt = _receipt()
    assert record.document_id == web_document_id(
        {"final_url": WARC_URL, "content_hash": receipt.content_hash}
    )
    assert record.document_id.startswith("WEB-")
    assert (record.doc_type, record.page_count) == ("web", 1)
    assert record.document_version_hash == hashlib.sha256(WARC).hexdigest()
    assert record.provenance is not None
    assert record.provenance["fetch_receipt_id"] == "RCPT-SYN-1"
    assert record.provenance["origin"] == "public"
    assert originals.read(record.document_version_hash) == WARC
    again = register_web_document(
        repo,
        originals,
        scope_id="SCOPE-1",
        receipt=receipt,
        warc_bytes=WARC,
        provenance=Provenance(origin="public"),
    )
    assert again is record


def test_web_page_extracts_main_text_with_char_spans(tmp_path: Path) -> None:
    _, _, record = _register(tmp_path)
    page = web_page(record, _receipt(), WARC)
    assert (page.route, page.page_no) == ("web", 1)
    assert WARC_MAIN_SENTENCE in page.text
    assert WARC_BOILERPLATE not in page.text
    assert "\u221240" in page.text
    for token in page.tokens:
        assert token.bbox is None
        assert token.char_span is not None
        assert page.text[token.char_span[0] : token.char_span[1]] == token.text
    assert "1,234.50" in [t.text for t in page.tokens]


def test_parse_page_rebuilds_web_page_from_stored_warc(
    tmp_path: Path, config: IngestConfig
) -> None:
    _, originals, record = _register(tmp_path)
    path = originals.path(record.document_version_hash)
    assert parse_page(record, path, 1, config) == web_page(record, _receipt(), WARC)
    assert document_tables(record, path, config) == ()
    assert scan_issues(record, path, config) == ()


def test_payload_hash_mismatch_is_refused(tmp_path: Path) -> None:
    with pytest.raises(WebRecordError, match="content_hash"):
        register_web_document(
            InMemoryDocumentRepo(),
            OriginalStore(tmp_path),
            scope_id="SCOPE-1",
            receipt=_receipt(content_hash="0" * 64),
            warc_bytes=WARC,
            provenance=Provenance(origin="public"),
        )


def test_unknown_record_id_is_refused(tmp_path: Path) -> None:
    _, _, record = _register(tmp_path)
    receipt = _receipt().model_copy(update={"warc_record_id": "<urn:uuid:missing>"})
    with pytest.raises(WebRecordError, match="no WARC response record"):
        web_page(record, receipt, WARC)
