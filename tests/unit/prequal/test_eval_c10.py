"""Pre-qualification C10 tests: determinism, recompute purity, and scorers (DOC4 C10)."""

from __future__ import annotations

import ast
import hashlib
from decimal import Decimal
from pathlib import Path

from amber.core.contract import Confidence, Evidence, EvidenceSide, EvidenceTier, Finding, Locator
from amber.core.contract.tasks.prequal import SPECIALIST_ID
from amber.eval import prequal_recompute, scorers
from amber.eval.scorers.prequal import (
    score_abstention_quality,
    score_criterion_status_accuracy,
    score_false_clear_rate,
    score_false_hard_fail_rate,
    score_recompute_agreement,
)
from amber.generator.case import write_case
from amber.generator.families import get_family, load_families
from amber.generator.families.prequal.insurance import InsuranceParams
from amber.generator.families.prequal.safety import SafetyParams
from tests.unit.store.conftest import make_envelope

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _hash_tree(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def test_pq_family_determinism_by_seed(tmp_path: Path) -> None:
    load_families()
    fam = get_family("prequal.insurance")
    a = write_case(fam.generate(1, InsuranceParams(issue="PQ-PI-INS-01")), tmp_path / "a")
    b = write_case(fam.generate(1, InsuranceParams(issue="PQ-PI-INS-01")), tmp_path / "b")
    c = write_case(fam.generate(2, InsuranceParams(issue="PQ-PI-INS-01")), tmp_path / "c")
    assert _hash_tree(a) == _hash_tree(b)
    assert _hash_tree(a) != _hash_tree(c)


def test_prequal_recompute_imports_nothing_from_specialists_and_matches_formulas() -> None:
    src = (_REPO_ROOT / "src" / "amber" / "eval" / "prequal_recompute.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("amber.specialists")
        elif isinstance(node, ast.Import):
            assert all(not alias.name.startswith("amber.specialists") for alias in node.names)

    assert prequal_recompute.trir_rate(3, 100_000) == Decimal("6")
    assert prequal_recompute.dart_rate(2, 100_000) == Decimal("4")
    assert prequal_recompute.weighted_emr(["0.90", "1.00", "1.10"]) == Decimal("1")
    assert prequal_recompute.working_capital_ratio("1500000", "1000000") == Decimal("1.5")
    assert prequal_recompute.debt_to_equity("1800000", "1000000") == Decimal("1.8")


def test_pq_scorers_catch_false_clear_and_verify_recompute() -> None:
    load_families()
    ins_fam = get_family("prequal.insurance")
    fail_case = ins_fam.generate(0, InsuranceParams(issue="PQ-PI-INS-01"))
    summary_sk = fail_case.key.rows[1].subject_key

    saf_fam = get_family("prequal.safety")
    saf_case = saf_fam.generate(0, SafetyParams(issue="PQ-PI-SAF-01"))
    saf_sk = saf_case.key.rows[0].subject_key

    ev = Evidence(
        evidence_id="EV-PQ-1",
        tier=EvidenceTier.DOCUMENT_TEXT,
        side=EvidenceSide.CLAIM,
        document_id=fail_case.documents[0].document_id,
        document_version_hash="vh-1",
        locator=Locator(page=1, bbox=None),
        content_hash="ch-1",
        quote="GL policy limit",
        verified=True,
    )
    false_clear_env = make_envelope(
        [
            Finding(
                finding_id="F-PQ-CLEAR",
                subject_key=summary_sk,
                type="vendor_screen_summary",
                statement="Screen cleared erroneously.",
                severity="info",
                evidence_ids=["EV-PQ-1"],
                payload={"screen_result": "criteria_met"},
                confidence=Confidence(
                    band="high", kind="extraction", calibration="uncalibrated", method="pq"
                ),
            )
        ],
        [ev],
        request_id=fail_case.case_id,
    ).model_copy(update={"specialist": {"id": SPECIALIST_ID, "version": "0.1.0"}})
    saf_env = make_envelope(
        [
            Finding(
                finding_id="F-PQ-SAF",
                subject_key=saf_sk,
                type="criterion_result",
                statement="TRIR recomputed at 6.0.",
                severity="review",
                evidence_ids=["EV-PQ-1"],
                payload={"observed_value": "6.00", "criterion_status": "conflicting"},
                confidence=Confidence(
                    band="high", kind="extraction", calibration="uncalibrated", method="pq"
                ),
            )
        ],
        [ev],
        request_id=saf_case.case_id,
    ).model_copy(update={"specialist": {"id": SPECIALIST_ID, "version": "0.1.0"}})

    assert score_false_clear_rate([fail_case], [false_clear_env]).k == 1
    assert score_false_hard_fail_rate([fail_case], [false_clear_env]).k == 0
    assert score_recompute_agreement([saf_case], [saf_env]).value == 1.0
    assert score_criterion_status_accuracy([fail_case], [false_clear_env]).value == 0.0
    assert score_abstention_quality([fail_case], [false_clear_env]).value == 1.0
    assert any(
        i.dangerous_error for i in scorers.get_scorer(SPECIALIST_ID)(fail_case, false_clear_env)
    )
