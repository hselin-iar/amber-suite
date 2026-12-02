"""FindingFactory, subject keys, status and confidence (DOC3-RC §P.2.5, §P.3.9; §P.11)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, get_args

import pytest

from amber.core.contract import ids as core_ids
from amber.core.contract.base import Severity
from amber.core.contract.finding import Confidence, Finding
from amber.core.contract.tasks.reviewer import SUBJECT_FAMILY, ReviewFindingType
from amber.core.verifier import Verifier
from amber.specialists.reviewer import ids
from amber.specialists.reviewer.confidence import confidence_for
from amber.specialists.reviewer.config import ReviewerConfig
from amber.specialists.reviewer.findings import (
    GATE_CALC,
    RC13_CALC,
    FindingFactory,
    code_evidence,
    pair_params,
    register_reviewer_calcs,
)
from amber.specialists.reviewer.models import Extracted
from amber.specialists.reviewer.status import decide_envelope_status

CFG = ReviewerConfig.load()
CONF = Confidence(band="low", kind="judgment", calibration="uncalibrated", method="rubric+1_trial")


def _judged(verdict: str, *, item: str = "R-SS-1", kind: str = "source_support") -> dict[str, Any]:
    return {
        "check_kind": kind,
        "rubric_version": "rc-rubric-0.3",
        "target_specialist": "bid_leveling",
        "target_type": "exclusion",
        "target_subject_key": "SK-TARGET",
        "target_output_hash": "h",
        "verdict": verdict,
        "rubric_item": item,
        "trial_verdicts": [verdict],
        "heterogeneity": "different_family",
    }


def _build(f: FindingFactory, type_: Any, payload: dict[str, Any], ev: str = "E-1") -> Finding:
    return f.build(
        type_,
        payload,
        statement="s",
        severity="review",
        confidence=CONF,
        evidence_ids=[ev],
        target_finding_ids=["F-TARGET"],
        reviewer_role="estimator",
    )


def test_subject_key_outcome_free() -> None:
    a = _build(FindingFactory(), "no_challenge_raised", _judged("supported"))
    b = _build(FindingFactory(), "source_mismatch", _judged("not_supported", item="R-SS-4"), "E-2")
    assert a.subject_key == b.subject_key
    assert a.subject_key == core_ids.subject_key("review_target", ["SK-TARGET", "source_support"])  # type: ignore[arg-type]
    assert a.finding_id != b.finding_id


def test_one_finding_per_family_subject_type() -> None:
    f = FindingFactory()
    _build(f, "no_challenge_raised", _judged("supported"))
    with pytest.raises(ValueError, match=r"duplicate|second outcome"):
        _build(f, "source_mismatch", _judged("not_supported"), "E-9")
    _build(f, "no_challenge_raised", _judged("supported", item="R-AS-1", kind="assumption"))


def test_values_and_payload_agree_and_targets_set() -> None:
    finding = _build(FindingFactory(), "partial_support", _judged("partial", item="R-SS-2"))
    values = {v.field: v.value for v in finding.values}
    assert values["verdict"] == finding.payload["verdict"] == "partial"
    assert values["check_kind"] == "source_support"
    assert finding.target_finding_ids == ["F-TARGET"]
    with pytest.raises(ValueError, match="target_finding_ids"):
        FindingFactory().build(
            "partial_support",
            _judged("partial"),
            statement="s",
            severity="review",
            confidence=CONF,
            evidence_ids=["E-1"],
            target_finding_ids=[],
            reviewer_role="x",
        )


def test_consistency_subject_ids() -> None:
    payload = {
        "check_kind": "consistency",
        "rubric_version": "rc-rubric-0.3",
        "target_specialist": None,
        "target_type": None,
        "target_subject_key": None,
        "target_output_hash": None,
        "field_key": "p50_days",
        "row_id": "CC-05",
        "subject_kind": "item",
        "subject_ref_id": "IT-1",
        "compared": [
            {"finding_id": "F-A", "field": "p50_days", "value": 63},
            {"finding_id": "F-B", "field": "p50_days", "value": 70},
        ],
        "lane": "code",
        "code_result": "mismatch",
        "verdict": "inconsistent",
    }
    assert ids.subject_ids_for("cross_specialist_inconsistency", payload) == [
        "item",
        "IT-1",
        "p50_days",
    ]
    eq = dict(payload, code_result="equal", verdict="supported")
    assert ids.subject_key_for("no_challenge_raised", eq) == ids.subject_key_for(
        "cross_specialist_inconsistency", payload
    )


def test_subject_family_complete() -> None:
    assert set(get_args(ReviewFindingType)) == set(SUBJECT_FAMILY)


def test_code_evidence_verifies_with_the_real_verifier() -> None:
    register_reviewer_calcs()
    row = next(r for r in CFG.registry.rows if r.field_key == "need_by_date")
    a = Extracted(finding_id="F-A", field="need_by_date", values=["2027-03-01"])
    b = Extracted(finding_id="F-B", field="need_by_date", values=["2027-03-09"])
    params = pair_params(row, a, b, None, CFG.name_bands)
    ev = code_evidence(RC13_CALC, params, "mismatch", quote="CC-07 need_by_date: mismatch")
    verifier = Verifier(None, prose_min_ratio=Decimal(90))
    assert verifier.verify(ev).verified
    lie = code_evidence(RC13_CALC, params, "equal", quote="CC-07 need_by_date: equal")
    assert not verifier.verify(lie).verified
    gate = code_evidence(
        GATE_CALC,
        {"rule_id": "RC-1", "evidence_ids": 0},
        "no_evidence_ids",
        quote="RC-1 F-T: no_evidence_ids",
    )
    assert verifier.verify(gate).verified


def _f(type_: str, severity: Severity = "review") -> Finding:
    return Finding(
        finding_id=f"F-{type_}",
        subject_key="SK",
        type=type_,
        statement="s",
        severity=severity,
        confidence=CONF,
        evidence_ids=["E"],
    )  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("findings", "kw", "expected"),
    [
        ([], {}, "abstained"),
        ([_f("missing_evidence"), _f("review_inconclusive")], {}, "abstained"),
        ([_f("no_challenge_raised", "info")], {}, "complete"),
        ([_f("source_mismatch")], {}, "complete"),
        ([_f("source_mismatch", "blocking")], {}, "needs_human"),
        ([_f("no_challenge_raised", "info")], {"needs_human_rule": True}, "needs_human"),
        ([_f("no_challenge_raised", "info")], {"budget_cut": True}, "partial"),
        ([_f("source_mismatch", "blocking")], {"gate_blocked": True}, "blocked"),
    ],
)
def test_status_table(findings: list[Finding], kw: dict[str, bool], expected: str) -> None:
    assert decide_envelope_status(findings, **kw) == expected


@pytest.mark.parametrize(
    ("kw", "band", "kind", "method"),
    [
        ({"lane": "code", "rule_id": "RC-13", "match": True}, "high", "match", "code_rule:RC-13"),
        ({"lane": "code", "rule_id": "RC-1"}, "high", "extraction", "code_rule:RC-1"),
        (
            {"lane": "model", "trials": 1, "heterogeneity": "different_family"},
            "low",
            "judgment",
            "rubric+1_trial",
        ),
        (
            {
                "lane": "model",
                "trials": 2,
                "trials_agree": True,
                "heterogeneity": "different_family",
            },
            "medium",
            "judgment",
            "rubric+2_trials_agree",
        ),
        (
            {
                "lane": "model",
                "trials": 2,
                "trials_agree": True,
                "heterogeneity": "different_family",
                "checker_label": "supported",
            },
            "medium",
            "judgment",
            "rubric+2_trials_agree+checker_agrees",
        ),
        (
            {"lane": "model", "trials": 2, "trials_agree": True, "heterogeneity": "same_model"},
            "medium",
            "judgment",
            "rubric+2_trials_agree+same_family_cap",
        ),
        (
            {"lane": "model", "inconclusive_reason": "trials_disagree"},
            "low",
            "judgment",
            "inconclusive:trials_disagree",
        ),
    ],
)
def test_confidence_table(kw: dict[str, Any], band: str, kind: str, method: str) -> None:
    c = confidence_for(**kw, cap_band=CFG.cap_band)
    assert (c.band, c.kind, c.method, c.calibration) == (band, kind, method, "uncalibrated")


def test_model_lane_never_high() -> None:
    for trials in (0, 1, 2):
        for agree in (True, False):
            for h in (None, "same_model", "different_model_same_family", "different_family"):
                c = confidence_for(
                    "model",
                    trials=trials,
                    trials_agree=agree,
                    heterogeneity=h,
                    checker_label="supported",
                    cap_band=CFG.cap_band,
                )
                assert c.band != "high"


def test_model_lane_cap_band_from_rule_pack() -> None:
    c = confidence_for(
        "model", trials=2, trials_agree=True, heterogeneity="same_model", cap_band="low"
    )
    assert c.band == "low"
    with pytest.raises(ValueError, match="cap_band"):
        confidence_for("model", trials=1, heterogeneity="different_family")


def test_raw_score_never_used() -> None:
    from pathlib import Path

    import amber.specialists.reviewer.confidence as mod

    assert "raw_score" not in Path(mod.__file__).read_text()
