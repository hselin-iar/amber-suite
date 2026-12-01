"""Regression tests for the A4 review: partial-number quotes, borrowed numbers on fuzzy pages,
producer-supplied units, several Values citing one evidence, superscript digits, params."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

import pytest

from amber.core.contract import ids
from amber.core.contract.evidence import Evidence, Locator, Normalized
from amber.core.contract.finding import Confidence, Finding, Value
from amber.core.contract.registries import DataClass, EvidenceSide, EvidenceTier
from amber.core.evidence.cite import cite, evidence_content_hash
from amber.core.evidence.errors import CiteError
from amber.core.evidence.normalize import normalize_quote
from amber.core.evidence.numbers import cross_check
from amber.core.ingest.models import Route
from amber.core.verifier import Calc, CalcRegistry, Claim, Verifier, computed_content_hash
from tests.unit.evidence.pages import DOC, FakeDocs, record, table, text_page

ROW = Locator(page=1, bbox=(70.0, 98.0, 612.0, 112.0))


def _docs(line: str, route: Route = "text", **kw: Any) -> FakeDocs:
    docs = FakeDocs()
    docs.add(record(**kw), text_page([line], route=route))
    return docs


def _with_quote(ev: Evidence, quote: str) -> Evidence:
    return ev.model_copy(update={"quote": quote, "content_hash": evidence_content_hash(quote)})


def _v(docs: FakeDocs) -> Verifier:
    return Verifier(docs, prose_min_ratio=Decimal(90))


@pytest.mark.parametrize(
    ("line", "quote", "value", "unit"),
    [
        ("start time 15 s", "5 s", Decimal(5), "s"),
        ("price 11.50 each", "1.5", Decimal("1.5"), None),
        ("rated 15 kVA", "15 kV", Decimal(15), "kV"),
        ("offset -5 mm", "5 mm", Decimal(5), "mm"),
        ("range 15.5 s", "15", Decimal(15), None),
    ],
)
def test_partial_token_quote_never_verifies(
    line: str, quote: str, value: Decimal, unit: str | None
) -> None:
    for route in ("text", "ocr"):
        docs = _docs(line, route=route)
        ev = _with_quote(cite(docs, DOC, ROW), quote)
        res = _v(docs).verify(ev, Claim(value=value, unit=unit))
        assert not res.verified, (route, line, quote, res.message)


def test_cite_rejects_partial_token_quote_and_span() -> None:
    docs = _docs("start time 15 s")
    with pytest.raises(CiteError):
        cite(docs, DOC, ROW, quote="5 s")
    with pytest.raises(CiteError):
        cite(docs, DOC, Locator(page=1, bbox=None, char_span=(12, 15)))  # "5 s"
    assert cite(docs, DOC, ROW, quote="15 s").quote == "15 s"


def test_ocr_quote_cannot_borrow_a_number_from_elsewhere() -> None:
    docs = _docs("Start time 10 s, restart 15 s", route="ocr")
    ev = _with_quote(cite(docs, DOC, ROW), "Start time 15 s")
    res = _v(docs).verify(ev, Claim(value=Decimal(15), unit="s"))
    assert not res.verified, res.message


def test_ocr_quote_cannot_change_a_unit_or_add_max() -> None:
    docs = _docs("Generator rated output 15 kVA at site", route="ocr")
    ev = _with_quote(cite(docs, DOC, ROW), "Generator rated output 15 kW at site")
    assert not _v(docs).verify(ev, Claim(value=Decimal(15), unit="kW")).verified
    docs = _docs("Generator start time 15 s at full load", route="ocr")
    ev = _with_quote(cite(docs, DOC, ROW), "Generator start time 15 s maximum at full load")
    assert not _v(docs).verify(ev, Claim(value=Decimal(15), unit="s", comparator="max")).verified


def test_v3_unit_comes_from_the_document_not_the_producer() -> None:
    docs = _docs("rated 15 kVA")
    ev = cite(docs, DOC, ROW, quote="rated 15").model_copy(
        update={"normalized": Normalized(comparator="eq", value="15", unit="kW")}
    )
    assert not _v(docs).verify(ev, Claim(value=Decimal(15), unit="kW")).verified


def test_v3_unit_from_table_header() -> None:
    docs = FakeDocs()
    t = table("T-p1-1", [["SYN-GEN-1", "15"]])
    t = t.__class__(
        table_id=t.table_id,
        page_no=1,
        header=(t.header[0].__class__("Unit"), t.header[0].__class__("Start time (s)")),
        rows=t.rows,
    )
    docs.add(record(), text_page(["x"], tables=[t]))
    ev = cite(docs, DOC, Locator(page=1, bbox=None, table_id="T-p1-1", row=1, col=2))
    v = _v(docs)
    assert v.verify(ev, Claim(value=Decimal(15), unit="s")).verified
    assert not v.verify(ev, Claim(value=Decimal(15), unit="ms")).verified


def test_every_value_citing_an_evidence_is_checked() -> None:
    docs = _docs("Output 15 kW at 480 V")
    ev = cite(docs, DOC, ROW)
    conf = Confidence(band="high", kind="extraction", calibration="uncalibrated", method="t")

    def finding(*values: Value) -> Finding:
        return Finding(
            finding_id="F-1",
            subject_key="SK-1",
            type="t",
            statement="s",
            severity="info",
            values=list(values),
            confidence=conf,
            evidence_ids=[ev.evidence_id],
        )

    def val(field: str, value: str, unit: str) -> Value:
        return Value(
            field=field, value=Decimal(value), unit=unit, status="ok", evidence_ids=[ev.evidence_id]
        )

    v = _v(docs)
    bad = finding(val("rating", "20", "kW"), val("voltage", "480", "V"))
    assert [r.verified for r in v.verify_finding(bad, {ev.evidence_id: ev})] == [False]
    good = finding(val("rating", "15", "kW"), val("voltage", "480", "V"))
    assert [r.verified for r in v.verify_finding(good, {ev.evidence_id: ev})] == [True]


def test_verifier_rechecks_price_data_class() -> None:
    docs = FakeDocs()
    docs.add(record(doc_type="bid"), text_page(["Total $1,200.00 lump sum"], price=True))
    ev = cite(docs, DOC, ROW)
    assert ev.data_class == DataClass.PRICE
    stripped = ev.model_copy(update={"data_class": None})
    assert not _v(docs).verify(stripped).verified


def test_table_locator_checks_its_page() -> None:
    docs = FakeDocs()
    docs.add(record(pages=2), text_page(["x"], tables=[table("T-p1-1", [["a", "b"]])]))
    docs.add(record(pages=2), text_page(["y"], page_no=2))
    with pytest.raises(CiteError):
        cite(docs, DOC, Locator(page=2, bbox=None, table_id="T-p1-1", row=1, col=1))


def test_superscript_and_fraction_digits_survive_normalisation() -> None:
    assert normalize_quote("10\u2076 cycles") != "106 cycles"
    assert normalize_quote("\u00bd in") != "1\u20442 in"
    assert normalize_quote("\ufb01nal") == "final"


def test_cross_check_is_token_exact() -> None:
    assert not cross_check("12.07", ["12.070"])
    assert not cross_check("5", ["15"])
    assert cross_check("12.070", ["value", "12.070", "kg"])


def _sum(inputs: Sequence[Evidence], params: Mapping[str, Any]) -> Decimal:
    return Decimal(str(params.get("scale", 1))) * len(inputs)


def test_computed_params_are_bound_by_content_hash() -> None:
    calcs = CalcRegistry()
    calcs.register(Calc(expr_id="x.v1", version="1", fn=_sum, function="t.sum"))
    inp = Evidence(
        evidence_id="E-A",
        tier=EvidenceTier.HUMAN,
        side=EvidenceSide.HUMAN,
        document_id=None,
        document_version_hash=None,
        locator=None,
        content_hash="h",
        quote="q",
        verified=True,
    )

    def computed(params: dict[str, Any], hash_params: dict[str, Any]) -> Evidence:
        return Evidence(
            evidence_id=ids.evidence_id(params),
            tier=EvidenceTier.COMPUTED,
            side=EvidenceSide.COMPUTED,
            document_id=None,
            document_version_hash=None,
            locator=None,
            content_hash=computed_content_hash("t.sum", "1", ["E-A"], hash_params),
            quote="x.v1|C|s|2",
            normalized=Normalized(comparator="eq", value="2"),
            verified=False,
            verifier_log={"expr_id": "x.v1", "version": "1", "inputs": ["E-A"], "params": params},
        )

    v = Verifier(None, prose_min_ratio=Decimal(90), evidence_lookup={"E-A": inp}.get, calcs=calcs)
    ok = v.verify(computed({"scale": 2}, {"scale": 2}))
    assert ok.verified, ok.message
    assert ok.log["params"] == {"scale": 2}
    assert not v.verify(computed({"scale": 2}, {})).verified


@pytest.mark.parametrize(
    ("line", "quote", "value"),
    [
        ("price 11.50 each", "price 11.", Decimal(11)),
        ("time 11.5 s", ".5 s", Decimal("0.5")),
        ("range 10-20 s", "-20 s", Decimal(-20)),
        ("value 1,234.50 kg", ",234.50 kg", Decimal("234.50")),
    ],
)
def test_punctuation_edged_partial_quote_never_verifies(
    line: str, quote: str, value: Decimal
) -> None:
    for route in ("text", "ocr"):
        docs = _docs(line, route=route)
        ev = _with_quote(cite(docs, DOC, ROW), quote)
        assert not _v(docs).verify(ev, Claim(value=value)).verified, (route, quote)


def test_bounded_find_allows_sentence_punctuation() -> None:
    from amber.core.evidence.normalize import bounded_find

    assert bounded_find("15 s.", "start time 15 s. Next") >= 0
    assert bounded_find("(15 s)", "time (15 s) max") >= 0
    assert bounded_find("$1,200.00", "Total $1,200.00 lump") >= 0


def test_ocr_quote_longer_than_stored_text_fails() -> None:
    docs = FakeDocs()
    docs.add(record(), text_page(["15 s"], route="ocr"))
    ev = _with_quote(cite(docs, DOC, ROW), "Generator start time 15 s")
    assert not _v(docs).verify(ev, Claim(value=Decimal(15), unit="s")).verified


def test_vlm_page_fails_closed_even_on_exact_quote() -> None:
    docs = _docs("start time 15 s", route="vlm")
    ev = cite(docs, DOC, ROW)
    res = _v(docs).verify(ev)
    assert not res.verified
    assert "vlm" in res.checks["V2"].reason
