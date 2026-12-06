"""Unit tests for compliance eval scorers on synthetic matches (DOC3 §P.10, §P.13 row 13)."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from amber.core.contract.evidence import Locator
from amber.core.contract.ids import subject_key
from amber.eval.scorers import compliance as sc_scorer


def _req_finding(
    fid: str,
    rid: str,
    *,
    section: str = "26 32 15",
    article: str = "2.1",
    parameter: str = "rated_output_power",
    operator: str = "ge",
    value: Any = "2000",
    unit: str | None = "kW",
    safety_class: bool = True,
    must_check: bool = True,
) -> dict[str, Any]:
    return {
        "finding_id": fid,
        "type": "requirement_record",
        "subject_key": subject_key("requirement", {"requirement_id": rid}),
        "severity": "info",
        "confidence": {"score": 0.95, "band": "high", "kind": "extraction"},
        "evidence_ids": ["E-REQ"],
        "payload": {
            "requirement_id": rid,
            "requirement_set_id": "RS-1",
            "section": section,
            "article": article,
            "parameter": parameter,
            "operator": operator,
            "value": value,
            "unit": unit,
            "condition": {},
            "safety_class": safety_class,
            "must_check": must_check,
        },
    }


def _verdict_finding(
    fid: str,
    rid: str,
    offered_key: str,
    verdict: str,
    *,
    safety_class: bool = True,
    must_check: bool = True,
    band: str = "high",
    evidence_ids: list[str] | None = None,
) -> dict[str, Any]:
    ftype = f"verdict_{verdict}"
    return {
        "finding_id": fid,
        "type": ftype,
        "subject_key": subject_key(
            "requirement_offered_pair",
            {"requirement_id": rid, "offered_key": offered_key},
        ),
        "severity": "blocking" if verdict == "deviation_undisclosed" else "info",
        "confidence": {"score": 0.9 if band == "high" else 0.7, "band": band, "kind": "extraction"},
        "evidence_ids": evidence_ids or ["E-1"],
        "payload": {
            "requirement_id": rid,
            "offered_key": offered_key,
            "verdict": verdict,
            "safety_class": safety_class,
            "must_check": must_check,
        },
    }


def test_compliance_match_requirements_pairs_and_metrics(tmp_path: Path) -> None:
    key = sc_scorer.AnswerKeyCompliance(
        case_id="CASE-SC-1",
        family="gen_set_submittal",
        seed=42,
        split="dev",
        requirements=[
            sc_scorer.KeyRequirement(
                key_requirement_id="KR-1",
                section="26 32 15",
                article="2.1",
                parameter="rated_output_power",
                operator="ge",
                value=Decimal("2000"),
                unit="kW",
                safety_class=True,
                must_check=True,
                locator=Locator(page=2, bbox=(0.0, 0.0, 100.0, 20.0)),
                document_id="DOC-SPEC",
            ),
            sc_scorer.KeyRequirement(
                key_requirement_id="KR-2",
                section="26 32 15",
                article="2.2",
                parameter="sound_level_dba",
                operator="le",
                value=Decimal("75"),
                unit="dBA",
                safety_class=False,
                must_check=True,
                locator=Locator(page=3, bbox=None, table_id="T-SOUND", row=1),
                document_id="DOC-SPEC",
            ),
            sc_scorer.KeyRequirement(
                key_requirement_id="KR-3",
                section="26 32 15",
                article="2.3",
                parameter="enclosure_type",
                operator="has_feature",
                value="yes",
                unit=None,
                safety_class=False,
                must_check=False,
                locator=Locator(page=4, bbox=None),
                document_id="DOC-SPEC",
            ),
        ],
        pairs=[
            sc_scorer.KeyPair(
                key_requirement_id="KR-1",
                offered_key="SUB-1|IT-1",
                verdict="deviation_undisclosed",
                planted_issue_id="P-UND-01",
                planted_code="P-UND",
                expected_types=["verdict_deviation_undisclosed"],
                claim_locator=Locator(page=2, bbox=(10.0, 10.0, 50.0, 50.0)),
                claim_document_id="DOC-SUB",
                answerable=True,
            ),
            sc_scorer.KeyPair(
                key_requirement_id="KR-2",
                offered_key="SUB-1|IT-1",
                verdict="compliant",
                answerable=True,
            ),
            sc_scorer.KeyPair(
                key_requirement_id="KR-3",
                offered_key="SUB-1|IT-1",
                verdict="missing_evidence",
                answerable=False,
            ),
        ],
        package_issues=[
            {
                "planted_code": "P-PKG-01",
                "expected_type": "package_item_missing",
                "sd_code": "SD-09",
            }
        ],
    )

    preds: list[dict[str, Any]] = [
        _req_finding("F-R1", "REQ-GEN-01", value="2000", safety_class=True),
        _req_finding(
            "F-R2",
            "REQ-GEN-02",
            article="2.2",
            parameter="sound_level_dba",
            operator="le",
            value="75",
            unit="dBA",
            safety_class=False,
        ),
        _req_finding("F-HALL", "REQ-HALL", article="9.9", parameter="bogus_param"),
        # Verdict differs on KR-1 (wrongly predicted deviation_declared!), joins on subject_key
        _verdict_finding(
            "F-V1", "REQ-GEN-01", "SUB-1|IT-1", "deviation_declared", evidence_ids=["E-SUB-1"]
        ),
        _verdict_finding("F-V2", "REQ-GEN-02", "SUB-1|IT-1", "compliant", safety_class=False),
        # KR-3 missing prediction counts as abstention
        {
            "finding_id": "F-PKG1",
            "type": "package_item_missing",
            "subject_key": "SK-PKG",
            "payload": {"sd_code": "SD-09"},
        },
    ]

    rm = sc_scorer.match_requirements(preds, key)
    assert rm.matched == 2
    assert rm.omitted == 1
    assert rm.hallucinated == 1
    assert rm.req_id_map == {"REQ-GEN-01": "KR-1", "REQ-GEN-02": "KR-2"}
    assert rm.per_field_accuracy["operator"] == pytest.approx(1.0)

    ev_map = {
        "E-SUB-1": {
            "evidence_id": "E-SUB-1",
            "document_id": "DOC-SUB",
            "locator": {"page": 2, "bbox": [12.0, 12.0, 48.0, 48.0]},
        }
    }
    matches = sc_scorer.match_pairs(preds, key, req_id_map=rm.req_id_map, pred_evidence=ev_map)
    assert len(matches) == 3
    # Joined on subject_key even though verdict differs (deviation_declared vs undisclosed)
    assert matches[0].pred_verdict == "deviation_declared"
    assert matches[0].key_verdict == "deviation_undisclosed"
    assert matches[0].locator_match is True

    # Zero FCR overall and safety-only -> uses 3/n upper bound
    fcr_all = sc_scorer.false_compliant_rate(matches, safety_only=False)
    assert fcr_all.k == 0
    assert fcr_all.n == 2
    assert fcr_all.ci_high <= 1.0

    fcr_safety = sc_scorer.false_compliant_rate(matches, safety_only=True)
    assert fcr_safety.k == 0
    assert fcr_safety.n == 1

    uad = sc_scorer.undisclosed_as_declared_rate(matches)
    assert uad.k == 1
    assert uad.n == 1

    fcs = sc_scorer.false_compliant_share(matches)
    assert fcs.k == 0
    assert fcs.n == 1

    conf = sc_scorer.verdict_confusion(matches)
    assert conf.matrix["compliant"]["compliant"] == 1
    assert conf.matrix["deviation_undisclosed"]["deviation_declared"] == 1

    ptr = sc_scorer.planted_type_recall(matches, key)
    assert ptr["P-UND"].k == 0
    assert ptr["P-UND"].n == 1

    abst = sc_scorer.abstention_quality(matches)
    assert abst.n_unanswerable == 1
    assert abst.abstain_recall == pytest.approx(1.0)

    pkg = sc_scorer.package_check_recall(preds, key)
    assert pkg.k == 1
    assert pkg.n == 1

    jac = sc_scorer.staleness_correctness(["R1"], ["R1", "F1", "F2"], ["F1", "F3"])
    assert jac == Decimal("0.333333")

    cal_path = tmp_path / "sc14.json"
    sc_scorer.write_sc14_calibration(matches, cal_path)
    cal_data = json.loads(cal_path.read_text(encoding="utf-8"))
    assert "compliant" in cal_data
    assert "high" in cal_data["compliant"]


def test_match_pairs_rejects_duplicate_subject_type() -> None:
    key = sc_scorer.AnswerKeyCompliance(
        case_id="C-DUP",
        family="gen_set_submittal",
        seed=1,
        split="dev",
        requirements=[],
        pairs=[],
    )
    f1 = _verdict_finding("F-1", "REQ-1", "S|I", "compliant")
    f2 = _verdict_finding("F-2", "REQ-1", "S|I", "compliant")
    with pytest.raises(ValueError, match="duplicate finding"):
        sc_scorer.match_pairs([f1, f2], key)
