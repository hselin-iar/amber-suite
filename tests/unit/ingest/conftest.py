"""Shared ingest test helpers: committed fixtures, config and a registered-document factory."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from amber.core.ingest import (
    DocumentRecord,
    IngestConfig,
    InMemoryDocumentRepo,
    OriginalStore,
    Provenance,
    load_ingest_config,
    register_document,
)
from tests.integration.ingest.make_fixtures import FIXTURES

Register = Callable[..., tuple[DocumentRecord, Path]]

SYNTHETIC = Provenance(origin="synthetic", generator_version="A4-fixtures-1", seed=4004)


@pytest.fixture(scope="session")
def config() -> IngestConfig:
    return load_ingest_config()


@pytest.fixture
def repo() -> InMemoryDocumentRepo:
    return InMemoryDocumentRepo()


@pytest.fixture
def originals(tmp_path: Path) -> OriginalStore:
    return OriginalStore(tmp_path / "originals")


@pytest.fixture
def register(repo: InMemoryDocumentRepo, originals: OriginalStore) -> Register:
    def _register(name: str, doc_type: str = "spec") -> tuple[DocumentRecord, Path]:
        record = register_document(
            repo,
            originals,
            scope_id="SCOPE-1",
            data=FIXTURES / name,
            doc_type=doc_type,
            provenance=SYNTHETIC,
        )
        return record, originals.path(record.document_version_hash)

    return _register
