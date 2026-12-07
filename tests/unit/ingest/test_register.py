from __future__ import annotations

import hashlib
import stat
from pathlib import Path

import pytest

from amber.core.contract.ids import digest26
from amber.core.ingest import (
    DocumentEncrypted,
    InMemoryDocumentRepo,
    OriginalStore,
    Provenance,
    load_ingest_config,
    parse_page,
    register_document,
)
from tests.integration.ingest.make_fixtures import ENCRYPTED_FILE, FIXTURES, LAYOUT_FILE

PROV = Provenance(
    origin="public",
    generator_version=None,
    seed=None,
    source_url="https://synthetic.example/doc.pdf",
    licence_tier="public_domain",
)


def _register(repo: InMemoryDocumentRepo, originals: OriginalStore, data: bytes | Path):
    return register_document(
        repo, originals, scope_id="SCOPE-1", data=data, doc_type="spec", provenance=PROV
    )


def test_register_hashes_mints_id_and_writes_provenance(tmp_path: Path) -> None:
    repo, originals = InMemoryDocumentRepo(), OriginalStore(tmp_path)
    data = (FIXTURES / LAYOUT_FILE).read_bytes()
    record = _register(repo, originals, FIXTURES / LAYOUT_FILE)
    h = hashlib.sha256(data).hexdigest()
    assert record.document_version_hash == h
    assert record.document_id == "DOC-" + digest26({"sha256": h})
    assert record.page_count == 2
    assert record.provenance == {
        "origin": "public",
        "generator_version": None,
        "seed": None,
        "source_url": "https://synthetic.example/doc.pdf",
        "licence_tier": "public_domain",
    }
    assert repo.get(record.document_id) == record
    assert repo.list("SCOPE-1") == [record]
    assert originals.read(h) == data
    assert record.path == str(originals.path(h))


def test_register_is_idempotent_per_hash(tmp_path: Path) -> None:
    repo, originals = InMemoryDocumentRepo(), OriginalStore(tmp_path)
    data = (FIXTURES / LAYOUT_FILE).read_bytes()
    first = _register(repo, originals, data)
    stored = originals.path(first.document_version_hash)
    mtime = stored.stat().st_mtime_ns
    second = register_document(
        repo,
        originals,
        scope_id="SCOPE-1",
        data=data,
        doc_type="spec",
        provenance=PROV,
        document_id="DOC-OTHER",
    )
    assert second is first
    assert repo.list("SCOPE-1") == [first]
    assert stored.stat().st_mtime_ns == mtime


def test_explicit_id_and_version_are_kept(tmp_path: Path) -> None:
    repo, originals = InMemoryDocumentRepo(), OriginalStore(tmp_path)
    record = register_document(
        repo,
        originals,
        scope_id="SCOPE-1",
        data=b"SYN plain text, not a PDF",
        doc_type="note",
        provenance=PROV,
        version="rev B",
        document_id="DOC-SYN-1",
        page_count=1,
    )
    assert (record.document_id, record.version, record.page_count) == ("DOC-SYN-1", "rev B", 1)
    assert repo.by_hash(record.document_version_hash) == record


def test_parse_page_on_non_pdf_raises_value_error(tmp_path: Path) -> None:
    repo, originals = InMemoryDocumentRepo(), OriginalStore(tmp_path)
    record = register_document(
        repo,
        originals,
        scope_id="SCOPE-1",
        data=b"<schedule><activity id='A1'/></schedule>",
        doc_type="schedule",
        provenance=PROV,
        document_id="DOC-XML-1",
    )
    with pytest.raises(ValueError, match="not a PDF or tabular"):
        parse_page(record, originals.path(record.document_version_hash), 1, load_ingest_config())


def test_encrypted_pdf_raises_and_stores_nothing(tmp_path: Path) -> None:
    repo, originals = InMemoryDocumentRepo(), OriginalStore(tmp_path / "o")
    with pytest.raises(DocumentEncrypted):
        _register(repo, originals, FIXTURES / ENCRYPTED_FILE)
    assert repo.list("SCOPE-1") == []
    assert list(tmp_path.rglob("*.pdf")) == []
    assert not (tmp_path / "o").exists()


def test_original_store_is_content_addressed_and_read_only(tmp_path: Path) -> None:
    store = OriginalStore(tmp_path)
    h, path = store.put(b"SYN-bytes")
    assert h == hashlib.sha256(b"SYN-bytes").hexdigest()
    assert store.put(b"SYN-bytes") == (h, path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o444
    assert store.read(h) == b"SYN-bytes"


def test_original_store_rejects_bad_hashes(tmp_path: Path) -> None:
    store = OriginalStore(tmp_path)
    with pytest.raises(ValueError, match="sha256"):
        store.path("../../etc/passwd")
    with pytest.raises(KeyError):
        store.path("0" * 64)


def test_original_store_detects_tampering(tmp_path: Path) -> None:
    store = OriginalStore(tmp_path)
    h, path = store.put(b"SYN-original")
    path.chmod(0o644)
    path.write_bytes(b"SYN-tampered")
    with pytest.raises(ValueError, match="hash mismatch"):
        store.read(h)


def test_repo_get_missing_raises_key_error() -> None:
    repo = InMemoryDocumentRepo()
    with pytest.raises(KeyError):
        repo.get("DOC-NONE")
    assert repo.by_hash("0" * 64) is None


def test_image_ingest_render_and_crop(tmp_path: Path) -> None:
    import io

    from PIL import Image

    from amber.core.ingest import crop_region, is_image, render_page

    buf = io.BytesIO()
    Image.new("RGB", (200, 100), (10, 80, 160)).save(buf, format="PNG")
    raw = buf.getvalue()
    assert is_image(raw)

    repo, originals = InMemoryDocumentRepo(), OriginalStore(tmp_path)
    rec = register_document(
        repo,
        originals,
        scope_id="SCOPE-IMG",
        data=raw,
        doc_type="submittal",
        provenance=PROV,
        document_id="DOC-IMG-1",
    )
    assert rec.page_count == 1
    path = originals.path(rec.document_version_hash)
    page = parse_page(rec, path, 1, load_ingest_config())
    assert page.route == "vlm"
    rendered = render_page(path, 1, 150)
    assert is_image(rendered)
    cropped = crop_region(path, 1, (10.0, 10.0, 40.0, 30.0), dpi=150)
    assert is_image(cropped)
