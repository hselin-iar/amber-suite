"""cite() builds quotes from stored text only; price tagging fails closed."""

from __future__ import annotations

import pytest

from amber.core.contract.evidence import Locator
from amber.core.contract.registries import DataClass
from amber.core.evidence.cite import cite, evidence_content_hash
from amber.core.evidence.errors import CiteError, ScopeViolation
from tests.unit.evidence.pages import DOC, FakeDocs, record, table, text_page

LINES = ["Generator start time 15 s maximum", "Fuel tank 1,234.50 gal"]


def _docs(**kw: object) -> FakeDocs:
    docs = FakeDocs()
    docs.add(record(**kw), text_page(LINES, tables=[table("T-p1-1", [["A", "$1,200.00"]])]))  # type: ignore[arg-type]
    return docs


def test_cite_builds_canonical_quote_from_tokens() -> None:
    loc = Locator(page=1, bbox=(70.0, 98.0, 430.0, 112.0))
    ev = cite(_docs(), DOC, loc)
    assert ev.quote == "Generator start time 15 s maximum"
    assert ev.verified is False
    assert ev.tier == "document_text"
    assert ev.side == "requirement"
    assert ev.content_hash == evidence_content_hash(ev.quote)


def test_cite_quote_narrows_but_never_invents() -> None:
    loc = Locator(page=1, bbox=(70.0, 98.0, 430.0, 112.0))
    ev = cite(_docs(), DOC, loc, quote="start  time 15 s")
    assert ev.quote == "start time 15 s"
    with pytest.raises(CiteError, match="not in the text"):
        cite(_docs(), DOC, loc, quote="start time 10 s")


def test_cite_char_span_and_table() -> None:
    page = text_page(LINES)
    start = page.text.index("1,234.50")
    ev = cite(_docs(), DOC, Locator(page=1, bbox=None, char_span=(start, start + 8)))
    assert ev.quote == "1,234.50"
    cell = cite(_docs(), DOC, Locator(page=1, bbox=None, table_id="T-p1-1", row=1, col=1))
    assert cell.quote == "A"
    assert cell.tier == "document_table"


def test_cite_price_fails_closed() -> None:
    docs = FakeDocs()
    docs.add(record(doc_type="bid"), text_page(["Total $1,200.00 lump sum"], price=True))
    ev = cite(
        docs, DOC, Locator(page=1, bbox=(70.0, 98.0, 400.0, 112.0)), data_class=DataClass.INTERNAL
    )
    assert ev.data_class == "price"
    assert ev.side == "bid"


def test_cite_out_of_scope_and_bad_locator() -> None:
    with pytest.raises(ScopeViolation):
        cite(_docs(scope_id="S-other"), DOC, Locator(page=1, bbox=(70.0, 98.0, 430.0, 112.0)))
    with pytest.raises(CiteError, match="no text under bbox"):
        cite(_docs(), DOC, Locator(page=1, bbox=(400.0, 600.0, 500.0, 700.0)))
    with pytest.raises(CiteError, match="row 3 out of range"):
        cite(_docs(), DOC, Locator(page=1, bbox=None, table_id="T-p1-1", row=3, col=1))


def test_cite_side_required_for_unknown_doc_type_and_web_word_cap() -> None:
    with pytest.raises(CiteError, match="side required"):
        cite(_docs(doc_type="spec_section"), DOC, Locator(page=1, bbox=(70.0, 98.0, 430.0, 112.0)))
    docs = FakeDocs()
    words = " ".join(f"w{i}" for i in range(16))
    docs.add(record(doc_type="web"), text_page([words], route="web"))
    with pytest.raises(CiteError, match="max 15"):
        cite(
            docs,
            DOC,
            Locator(page=1, bbox=None, char_span=(0, len(words))),
            tier="manufacturer_web",
        )
