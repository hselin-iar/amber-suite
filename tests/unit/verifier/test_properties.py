"""V1-V4 property tests (DOC3-overall §3.4): perturbed quote fails V2, wrong unit fails V3,
out-of-scope locator fails V1. Numbers are never fuzzy-matched."""

from __future__ import annotations

from decimal import Decimal

from hypothesis import assume, given
from hypothesis import strategies as st

from amber.core.contract.evidence import Locator
from amber.core.evidence.cite import cite, evidence_content_hash
from amber.core.evidence.normalize import normalize_quote
from amber.core.verifier import Claim, Verifier
from tests.unit.evidence.pages import DOC, FakeDocs, record, text_page

LINE = "Generator start time 15 s maximum at 1,234.50 kW"
ROW = Locator(page=1, bbox=(70.0, 98.0, 612.0, 112.0))


def _docs(route: str = "text", scope: str = "S-1") -> FakeDocs:
    docs = FakeDocs(scope_ids=(scope,))
    docs.add(record(), text_page([LINE, "Second line of SYN-Acme prose"], route=route))  # type: ignore[arg-type]
    return docs


def _verifier(docs: FakeDocs) -> Verifier:
    return Verifier(docs, prose_min_ratio=Decimal(90))


def test_clean_round_trip_verifies() -> None:
    docs = _docs()
    ev = cite(docs, DOC, ROW)
    res = _verifier(docs).verify(ev, Claim(value=Decimal(15), unit="s", comparator="max"))
    assert res.verified, res.message
    assert {k: v.status for k, v in res.checks.items()} == dict.fromkeys(
        ("V1", "V2", "V3", "V4"), "pass"
    )


@given(st.integers(min_value=0, max_value=len(LINE) - 1), st.characters(categories=("L", "N")))
def test_perturbed_quote_fails_v2(pos: int, ch: str) -> None:
    docs = _docs()
    ev = cite(docs, DOC, ROW)
    perturbed = ev.quote[:pos] + ch + ev.quote[pos + 1 :]
    assume(normalize_quote(perturbed) not in normalize_quote(ev.quote))
    bad = ev.model_copy(
        update={"quote": perturbed, "content_hash": evidence_content_hash(perturbed)}
    )
    res = _verifier(docs).verify(bad)
    assert res.checks["V1"].status == "pass"
    assert res.checks["V2"].status == "fail"
    assert not res.verified
    assert res.repairable


@given(st.sampled_from(["15.0001", "16", "150", "1,234.5", "1234.51", "-15"]))
def test_changed_number_fails_v2_even_on_fuzzy_ocr_pages(number: str) -> None:
    """On an OCR page prose may be fuzzy, but a changed number is never accepted."""
    docs = _docs(route="ocr")
    ev = cite(docs, DOC, ROW)
    original = "15" if "1,234" not in number and "1234" not in number else "1,234.50"
    bad_quote = ev.quote.replace(original, number, 1)
    assume(bad_quote != ev.quote)
    bad = ev.model_copy(
        update={"quote": bad_quote, "content_hash": evidence_content_hash(bad_quote)}
    )
    res = _verifier(docs).verify(bad)
    assert res.checks["V2"].status == "fail"
    assert "numbers" in res.checks["V2"].reason


def test_ocr_prose_is_fuzzy_but_text_layer_is_exact() -> None:
    quote = "Generator start tirne 15 s maximum"  # OCR-style rn/m confusion, numbers intact
    for route, expected in (("ocr", "pass"), ("text", "fail")):
        docs = _docs(route=route)
        ev = cite(docs, DOC, ROW).model_copy(
            update={"quote": quote, "content_hash": evidence_content_hash(quote)}
        )
        assert _verifier(docs).verify(ev).checks["V2"].status == expected, route


@given(st.sampled_from(["ms", "min", "h", "kW", "°F", "mm", "kVA"]))
def test_wrong_unit_fails_v3(unit: str) -> None:
    docs = _docs()
    ev = cite(docs, DOC, ROW)
    res = _verifier(docs).verify(ev, Claim(value=Decimal(15), unit=unit))
    assert res.checks["V1"].status == "pass"
    assert res.checks["V2"].status == "pass"
    assert res.checks["V3"].status == "fail"
    assert "claim says 15" in res.message


def test_unit_conversion_is_exact() -> None:
    docs = _docs()
    ev = cite(docs, DOC, ROW)
    v = _verifier(docs)
    assert v.verify(ev, Claim(value=Decimal("0.25"), unit="min")).checks["V3"].status == "pass"
    assert v.verify(ev, Claim(value=Decimal("1234500"), unit="W")).checks["V3"].status == "pass"
    assert v.verify(ev, Claim(value=Decimal("1234.5001"), unit="kW")).checks["V3"].status == "fail"
    tol = Claim(value=Decimal("1234.6"), unit="kW", tolerance=Decimal("0.1"))
    assert v.verify(ev, tol).checks["V3"].status == "pass"


def _off_page(x: float, y: float) -> Locator:
    return Locator(page=1, bbox=(x, y, x + 10, y + 10))


def _other_page(p: int) -> Locator:
    return Locator(page=p, bbox=(70.0, 98.0, 612.0, 112.0))


def _far_span(s: int) -> Locator:
    return Locator(page=1, bbox=None, char_span=(s, s + 5))


def _missing_table(r: int) -> Locator:
    return Locator(page=1, bbox=None, table_id="T-missing", row=r, col=1)


@given(
    st.one_of(
        st.builds(
            _off_page,
            st.floats(min_value=620, max_value=2000),
            st.floats(min_value=0, max_value=700),
        ),
        st.builds(_other_page, st.integers(2, 50)),
        st.builds(_far_span, st.integers(200, 10_000)),
        st.builds(_missing_table, st.integers(1, 10)),
    )
)
def test_out_of_range_locator_fails_v1(loc: Locator) -> None:
    docs = _docs()
    ev = cite(docs, DOC, ROW).model_copy(update={"locator": loc})
    res = _verifier(docs).verify(ev)
    assert res.checks["V1"].status == "fail"
    assert res.checks["V2"].status == "skipped"
    assert not res.verified


def test_out_of_scope_document_fails_v1_not_repairable() -> None:
    ev = cite(_docs(), DOC, ROW)
    res = _verifier(_docs(scope="S-other")).verify(ev)
    assert res.checks["V1"].status == "fail"
    assert "outside" in res.checks["V1"].reason
    assert not res.repairable


def test_stale_version_fails_v1() -> None:
    docs = _docs()
    ev = cite(docs, DOC, ROW).model_copy(update={"document_version_hash": "0" * 64})
    assert _verifier(docs).verify(ev).checks["V1"].status == "fail"


def test_v4_claim_type_fit() -> None:
    docs = _docs()
    ev = cite(docs, DOC, Locator(page=1, bbox=(70.0, 98.0, 350.0, 112.0)))  # "Generator ... 15 s"
    v = _verifier(docs)
    assert (
        v.verify(ev, Claim(value=Decimal(15), unit="s", comparator="max")).checks["V4"].status
        == "fail"
    )
    assert v.verify(ev, Claim(value=Decimal(15), unit="s")).checks["V4"].status == "skipped"
    wrong_side = Claim(value=Decimal(15), unit="s", allowed_sides=frozenset({"claim"}))
    assert v.verify(ev, wrong_side).checks["V4"].status == "fail"
