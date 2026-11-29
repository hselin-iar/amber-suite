"""Ingest end to end on the committed fixtures: register, lazy parse, cache, tables, issues."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from amber.core.ingest import (
    DocumentEncrypted,
    InMemoryDocumentRepo,
    OriginalStore,
    Provenance,
    document_tables,
    load_ingest_config,
    parse_page,
    register_document,
    scan_issues,
)
from tests.integration.ingest.make_fixtures import (
    ENCRYPTED_FILE,
    FIXTURES,
    HIDDEN_FILE,
    LAYOUT_FILE,
    SCAN_FILE,
    TABLE_FILE,
)

PROV = Provenance(origin="synthetic", generator_version="A4-fixtures-1", seed=4004)


def test_committed_fixtures_are_small() -> None:
    for path in FIXTURES.iterdir():
        assert path.stat().st_size < 100_000, path.name


def test_every_fixture_parses_and_reports(tmp_path: Path) -> None:
    if shutil.which("tesseract") is None:
        pytest.skip("tesseract binary not installed")
    config = load_ingest_config()
    repo, originals = InMemoryDocumentRepo(), OriginalStore(tmp_path)
    routes: dict[str, list[str]] = {}
    for name in (TABLE_FILE, LAYOUT_FILE, HIDDEN_FILE, SCAN_FILE):
        record = register_document(
            repo,
            originals,
            scope_id="SCOPE-I",
            data=FIXTURES / name,
            doc_type="spec",
            provenance=PROV,
        )
        path = originals.path(record.document_version_hash)
        assert record.page_count is not None
        pages = [parse_page(record, path, n, config) for n in range(1, record.page_count + 1)]
        routes[name] = [p.route for p in pages]
        assert all(p.document_id == record.document_id for p in pages)
        document_tables(record, path, config)
        scan_issues(record, path, config)
    assert routes == {
        TABLE_FILE: ["text", "text"],
        LAYOUT_FILE: ["text", "text"],
        HIDDEN_FILE: ["text", "text"],
        SCAN_FILE: ["ocr", "ocr", "ocr"],
    }
    with pytest.raises(DocumentEncrypted):
        register_document(
            repo,
            originals,
            scope_id="SCOPE-I",
            data=FIXTURES / ENCRYPTED_FILE,
            doc_type="spec",
            provenance=PROV,
        )
    assert len(repo.list("SCOPE-I")) == 4


def test_pages_are_cached_after_first_parse(tmp_path: Path) -> None:
    config = load_ingest_config()
    repo, originals = InMemoryDocumentRepo(), OriginalStore(tmp_path)
    record = register_document(
        repo,
        originals,
        scope_id="SCOPE-I",
        data=FIXTURES / LAYOUT_FILE,
        doc_type="spec",
        provenance=PROV,
    )
    path = originals.path(record.document_version_hash)
    assert parse_page(record, path, 1, config) is parse_page(record, path, 1, config)
    with pytest.raises(IndexError):
        parse_page(record, path, 3, config)
