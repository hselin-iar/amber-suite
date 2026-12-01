"""Generic scorer (omission is not hallucination) and the independent citation check."""

from __future__ import annotations

from typing import Any

from amber.core.contract.evidence import Evidence, Locator
from amber.core.contract.finding import Confidence, Finding, Value
from amber.core.contract.registries import EvidenceSide, EvidenceTier
from amber.eval.digest import outcome_digest
from amber.eval.reextract import check_citations
from amber.eval.scorers import match_by_subject_key, score_fields
from amber.generator.case import GoldRow


def _finding(fid: str, key: str, values: dict[str, Any]) -> Finding:
    return Finding(
        finding_id=fid,
        subject_key=key,
        type="t",
        statement="s",
        severity="info",
        values=[Value(field=k, value=v, status="ok") for k, v in values.items()],
        confidence=Confidence(
            band="high", kind="extraction", calibration="uncalibrated", method="m"
        ),
        evidence_ids=["EV-1"],
    )


def _gold(key: str, fields: dict[str, Any]) -> GoldRow:
    return GoldRow(subject_key=key, finding_type="t", fields=fields)


def test_omitted_wrong_exact_and_hallucinated_are_distinct() -> None:
    f = _finding("F-1", "k1", {"a": "1", "b": "2"})
    scores = {
        s.field_type: s.score for s in score_fields(f, _gold("k1", {"a": "1", "b": "3", "c": "x"}))
    }
    assert scores == {"a": "exact", "b": "wrong", "c": "omitted"}
    extra = score_fields(_finding("F-2", "k9", {"z": "9"}), None)
    assert [(s.field_type, s.score) for s in extra] == [("z", "hallucinated")]


def test_matching_is_by_subject_key_and_deterministic() -> None:
    f1, f2 = _finding("F-2", "k2", {}), _finding("F-1", "k1", {})
    pairs = match_by_subject_key([f1, f2], [_gold("k1", {}), _gold("k3", {})])
    assert [(f and f.finding_id, g and g.subject_key) for f, g in pairs] == [
        ("F-1", "k1"),
        (None, "k3"),
        ("F-2", None),
    ]


def test_outcome_digest_ignores_ids_and_evidence() -> None:
    a = _finding("F-1", "k1", {"a": "1"})
    b = a.model_copy(update={"finding_id": "F-other", "evidence_ids": ["EV-9"]})
    c = _finding("F-1", "k1", {"a": "2"})
    assert outcome_digest(a) == outcome_digest(b) != outcome_digest(c)


def _ev(eid: str, doc: str, page: int, quote: str) -> Evidence:
    return Evidence(
        evidence_id=eid,
        tier=EvidenceTier.DOCUMENT_TEXT,
        side=EvidenceSide.REQUIREMENT,
        document_id=doc,
        document_version_hash="h",
        locator=Locator(page=page, bbox=None),
        content_hash="c",
        quote=quote,
        verified=True,
    )


def test_reextract_checks_quotes_on_the_cited_page() -> None:
    docs = {"D": (b"Panel rated  480 V.\fPage two text.", "text/plain")}
    checks = {
        c.evidence_id: (c.supported, c.reason)
        for c in check_citations(
            [
                _ev("E1", "D", 1, "rated 480 V"),
                _ev("E2", "D", 2, "rated 480 V"),
                _ev("E3", "D", 3, "x"),
                _ev("E4", "X", 1, "x"),
                _ev("E5", "D", 1, ""),
            ],
            docs,
        )
    }
    assert checks == {
        "E1": (True, "quote found"),
        "E2": (False, "quote not on page"),
        "E3": (False, "page out of range"),
        "E4": (False, "document not in case"),
        "E5": (False, "empty quote"),
    }


def test_reextract_reads_pdfs_with_its_own_library() -> None:
    from io import BytesIO

    from reportlab.pdfgen import canvas

    buf = BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(72, 720, "Breaker rated 600 V")
    c.save()
    [check] = check_citations(
        [_ev("E1", "D", 1, "rated 600 V")], {"D": (buf.getvalue(), "application/pdf")}
    )
    assert check.supported
