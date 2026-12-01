"""ingest -> cite -> verify round trip on the committed planted-layout PDFs (DOC3-overall §3.3)."""

from __future__ import annotations

import os
import stat
from decimal import Decimal
from pathlib import Path

import pytest

from amber.core.contract.evidence import Locator
from amber.core.evidence import DocumentReader, ScopeViolation, evidence_content_hash
from amber.core.ingest import (
    InMemoryDocumentRepo,
    OriginalStore,
    Provenance,
    load_ingest_config,
    register_document,
)
from amber.core.verifier import Claim, Verifier, apply_result
from tests.integration.ingest.make_fixtures import FIXTURES, LAYOUT_FILE, TABLE_FILE

SYN = Provenance(origin="synthetic", generator_version="A4-fixtures-1", seed=4004)


@pytest.fixture
def reader(tmp_path: Path) -> tuple[DocumentReader, dict[str, str]]:
    repo = InMemoryDocumentRepo()
    originals = OriginalStore(tmp_path / "originals")
    layout = register_document(
        repo,
        originals,
        scope_id="S-1",
        data=FIXTURES / LAYOUT_FILE,
        doc_type="requirement",
        provenance=SYN,
    )
    table = register_document(
        repo, originals, scope_id="S-1", data=FIXTURES / TABLE_FILE, doc_type="bid", provenance=SYN
    )
    other = register_document(
        repo,
        originals,
        scope_id="S-other",
        data=(FIXTURES / LAYOUT_FILE).read_bytes() + b"\n%SYN-other-scope\n",
        doc_type="requirement",
        provenance=SYN,
    )
    docs = DocumentReader(
        repo, originals, load_ingest_config(), scope_ids={"S-1"}, temp_dir=tmp_path
    )
    ids = {"layout": layout.document_id, "table": table.document_id, "other": other.document_id}
    return docs, ids


def _span(docs: DocumentReader, doc: str, page: int, needle: str) -> Locator:
    text = docs.page(doc, page).text
    start = text.index(needle)
    return Locator(page=page, bbox=None, char_span=(start, start + len(needle)))


def test_decimal_comma_round_trip(reader: tuple[DocumentReader, dict[str, str]]) -> None:
    docs, ids = reader
    verifier = Verifier(docs)
    ev = docs.cite(ids["layout"], _span(docs, ids["layout"], 1, "1.234,56 EUR"))
    assert ev.quote == "1.234,56 EUR"
    assert ev.tier == "document_text"
    res = verifier.verify(ev, Claim(value=Decimal("1234.56"), locale="eu"))
    assert res.verified, res.message
    assert apply_result(ev, res).verified
    wrong = verifier.verify(ev, Claim(value=Decimal("1.23456"), locale="eu"))
    assert wrong.checks["V3"].status == "fail"


def test_ligature_and_hyphenation_quotes(reader: tuple[DocumentReader, dict[str, str]]) -> None:
    docs, ids = reader
    verifier = Verifier(docs)
    page = docs.page(ids["layout"], 1)
    lig = next(t for t in page.tokens if "nal" in t.text and t.bbox is not None)
    assert lig.bbox is not None
    ev = docs.cite(ids["layout"], Locator(page=1, bbox=lig.bbox), quote="final")
    assert verifier.verify(ev).verified
    start = page.text.index("meet the speci")
    end = page.text.index("fication") + len("fication")
    hy = docs.cite(ids["layout"], Locator(page=1, bbox=None, char_span=(start, end)))
    assert hy.quote == "meet the specification"
    assert verifier.verify(hy).verified


def test_rotated_page_units(reader: tuple[DocumentReader, dict[str, str]]) -> None:
    docs, ids = reader
    verifier = Verifier(docs)
    ev = docs.cite(ids["layout"], _span(docs, ids["layout"], 2, "12.070 kg"))
    assert verifier.verify(ev, Claim(value=Decimal("12.07"), unit="kg")).verified
    assert verifier.verify(ev, Claim(value=Decimal("12070"), unit="g")).verified
    wrong_unit = verifier.verify(ev, Claim(value=Decimal("12.07"), unit="g"))
    assert wrong_unit.checks["V3"].status == "fail"
    assert wrong_unit.repairable
    assert "V3 failed" in wrong_unit.message


def test_stitched_table_cell_is_price_and_verifies(
    reader: tuple[DocumentReader, dict[str, str]],
) -> None:
    docs, ids = reader
    tables = docs.tables(ids["table"])
    assert len(tables) == 1
    stitched = tables[0]
    assert len(stitched.rows) == 60
    loc = Locator(page=stitched.page_no, bbox=None, table_id=stitched.table_id, row=59, col=5)
    ev = docs.cite(ids["table"], loc)
    assert ev.quote == "1,234.50"
    assert ev.data_class == "price"
    assert ev.side == "bid"
    assert Verifier(docs).verify(ev, Claim(value=Decimal("1234.5"))).verified


def test_perturbed_quote_and_scope(reader: tuple[DocumentReader, dict[str, str]]) -> None:
    docs, ids = reader
    verifier = Verifier(docs)
    ev = docs.cite(ids["layout"], _span(docs, ids["layout"], 1, "1.234,56 EUR"))
    bad_quote = "1.234,65 EUR"
    bad = ev.model_copy(
        update={"quote": bad_quote, "content_hash": evidence_content_hash(bad_quote)}
    )
    assert verifier.verify(bad).checks["V2"].status == "fail"
    with pytest.raises(ScopeViolation):
        docs.page(ids["other"], 1)
    foreign = ev.model_copy(update={"document_id": ids["other"]})
    res = verifier.verify(foreign)
    assert res.checks["V1"].status == "fail"
    assert not res.repairable


def test_open_original_is_hash_checked_read_only(
    reader: tuple[DocumentReader, dict[str, str]],
) -> None:
    docs, ids = reader
    path = docs.open_original(ids["layout"])
    assert path.read_bytes() == (FIXTURES / LAYOUT_FILE).read_bytes()
    assert not os.stat(path).st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)
