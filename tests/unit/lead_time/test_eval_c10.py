"""Lead-time C10 tests: determinism, outcome-free keys, scorers, and ablations (DOC4 C10)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from amber.core.contract import (
    Confidence,
    Envelope,
    Evidence,
    EvidenceSide,
    EvidenceTier,
    Finding,
    Locator,
)
from amber.core.contract.base import SpecialistId
from amber.eval import scorers
from amber.eval.scorers.lead_time import (
    score_bias_p50,
    score_commitment_leakage,
    score_false_high_confidence,
    score_interval_score_80,
    score_long_lead_underprediction,
    score_mae_p50_weeks,
    score_p80_coverage,
    score_pass3,
    score_pinball,
)
from amber.generator.case import write_case
from amber.generator.families import get_family, load_families
from amber.generator.families.lead_time._common import lt_subject_key
from amber.generator.families.lead_time.f1_clean_quote import F1CleanQuoteParams
from tests.unit.store.conftest import make_envelope

SPECIALIST_ID: SpecialistId = "lead_time_prediction"


def _hash_tree(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def _lt_envelope(
    case_id: str,
    subject_key: str,
    *,
    p10: int,
    p50: int,
    p80: int,
    band: str = "medium",
    statement: str = "Predicted delivery distribution.",
) -> Envelope:
    ev = Evidence(
        evidence_id="EV-LT-1",
        tier=EvidenceTier.DOCUMENT_TEXT,
        side=EvidenceSide.CLAIM,
        document_id="DOC-LTQ-0001",
        document_version_hash="vh-1",
        locator=Locator(page=1, bbox=None),
        content_hash="ch-1",
        quote="18 weeks ARO",
        verified=True,
    )
    finding = Finding(
        finding_id="F-LT-1",
        subject_key=subject_key,
        type="lead_time.lead_time_estimate",
        statement=statement,
        severity="info",
        evidence_ids=["EV-LT-1"],
        payload={"item_id": "ITM-1", "p10_days": p10, "p50_days": p50, "p80_days": p80},
        confidence=Confidence(
            band=band,  # type: ignore[arg-type]
            kind="extraction",
            calibration="uncalibrated",
            method="lt.pool",
        ),
    )
    return make_envelope([finding], [ev], request_id=case_id).model_copy(
        update={"specialist": {"id": SPECIALIST_ID, "version": "0.1.0"}}
    )


def test_lt_family_determinism_by_seed(tmp_path: Path) -> None:
    load_families()
    fam = get_family("lead_time.f1_clean_quote")
    a = write_case(fam.generate(4, F1CleanQuoteParams()), tmp_path / "a")
    b = write_case(fam.generate(4, F1CleanQuoteParams()), tmp_path / "b")
    c = write_case(fam.generate(5, F1CleanQuoteParams()), tmp_path / "c")
    assert _hash_tree(a) == _hash_tree(b)
    assert _hash_tree(a) != _hash_tree(c)


def test_answer_key_subject_key_is_outcome_free() -> None:
    k1 = lt_subject_key("lead_time_estimate", {"item_id": "ITM-1"})
    k2 = lt_subject_key(
        "lead_time_estimate",
        {"item_id": "ITM-1", "p50_days": 999, "status": "changed", "evidence_ids": ["E-9"]},
    )
    assert k1 == k2


def test_lead_time_scorers_on_handmade_outputs() -> None:
    load_families()
    fam = get_family("lead_time.f1_clean_quote")
    case = fam.generate(2, F1CleanQuoteParams())
    gold = case.key.rows[0]
    true_med = int(gold.fields["true_median_days"])

    good = _lt_envelope(
        case.case_id,
        gold.subject_key,
        p10=max(14, true_med - 28),
        p50=true_med,
        p80=true_med + 28,
    )
    under = _lt_envelope(
        case.case_id,
        gold.subject_key,
        p10=30,
        p50=max(14, true_med // 2),
        p80=max(21, true_med - 14),
        band="high",
        statement="Guaranteed binding commitment 8 weeks.",
    )
    assert score_mae_p50_weeks([case], [good]).value == 0.0
    assert score_bias_p50([case], [good]).value == 0.0
    assert score_p80_coverage([case], [good]).value == 1.0
    assert score_false_high_confidence([case], [under]).value == 1.0
    assert score_commitment_leakage([case], [under]).k == 1
    assert score_pinball([case], [good], tau=0.8).value >= 0.0
    assert score_interval_score_80([case], [good]).value > 0.0
    assert score_pass3([case], [[good, good, good]]).value == 1.0
    assert score_long_lead_underprediction([case], [good]).k == 0

    item_res = scorers.get_scorer(SPECIALIST_ID)(case, under)
    assert any(item.dangerous_error for item in item_res)
