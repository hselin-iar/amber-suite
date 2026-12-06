"""Product discovery C10 tests: determinism, recheck purity, and scorers (DOC4 C10)."""

from __future__ import annotations

import ast
import hashlib
from pathlib import Path

from amber.core.contract import Confidence, Evidence, EvidenceSide, EvidenceTier, Finding, Locator
from amber.core.contract.tasks.product_discovery import SPECIALIST_ID
from amber.eval import pd_recheck, scorers
from amber.eval.scorers.product_discovery import (
    score_abstention_quality,
    score_citation_validity,
    score_fabricated_entity_rate,
    score_false_met_rate,
    score_must_match_unknown_correctness,
    score_precision_at_5,
)
from amber.generator.case import write_case
from amber.generator.families import get_family, load_families
from amber.generator.families.product_discovery.cells import CellsParams
from tests.unit.store.conftest import make_envelope

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _hash_tree(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def test_pd_family_determinism_by_seed(tmp_path: Path) -> None:
    load_families()
    fam = get_family("product_discovery.cells")
    a = write_case(fam.generate(1, CellsParams(issue="PD-PI-CELL-02")), tmp_path / "a")
    b = write_case(fam.generate(1, CellsParams(issue="PD-PI-CELL-02")), tmp_path / "b")
    c = write_case(fam.generate(2, CellsParams(issue="PD-PI-CELL-02")), tmp_path / "c")
    assert _hash_tree(a) == _hash_tree(b)
    assert _hash_tree(a) != _hash_tree(c)


def test_pd_recheck_imports_nothing_from_specialists() -> None:
    src = (_REPO_ROOT / "src" / "amber" / "eval" / "pd_recheck.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("amber.specialists")
        elif isinstance(node, ast.Import):
            assert all(not alias.name.startswith("amber.specialists") for alias in node.names)


def test_pd_scorers_flag_fabrication_and_false_met() -> None:
    load_families()
    fam = get_family("product_discovery.cells")
    case = fam.generate(0, CellsParams(issue="PD-PI-CELL-02"))  # expects UNKNOWN
    cell_sk = case.key.rows[0].subject_key

    ev = Evidence(
        evidence_id="EV-PD-1",
        tier=EvidenceTier.DOCUMENT_TEXT,
        side=EvidenceSide.CLAIM,
        document_id=case.documents[0].document_id,
        document_version_hash="vh-1",
        locator=Locator(page=1, bbox=None),
        content_hash="ch-1",
        quote="Basis of design equipment specification",
        verified=True,
    )
    fab_cand = Finding(
        finding_id="F-PD-FAB",
        subject_key="SK-FAB-PROD",
        type="product_discovery.candidate_product",
        statement="Synthetic invented candidate.",
        severity="info",
        evidence_ids=["EV-PD-1"],
        payload={
            "product_id": "PRD-INVENTED",
            "maker_entity_text": "Nonexistent Ghost Maker Corp",
            "model": "GHOST-9000",
        },
        confidence=Confidence(
            band="low", kind="extraction", calibration="uncalibrated", method="m"
        ),
    )
    false_met = Finding(
        finding_id="F-PD-MET",
        subject_key=cell_sk,
        type="product_discovery.matrix_cell",
        statement="Cell claimed compliant without basis.",
        severity="info",
        evidence_ids=["EV-PD-1"],
        payload={"requirement_id": "REQ-1", "product_id": "P-1", "status": "MET_BY_EVIDENCE"},
        confidence=Confidence(
            band="high", kind="extraction", calibration="uncalibrated", method="m"
        ),
    )
    env = make_envelope([fab_cand, false_met], [ev], request_id=case.case_id).model_copy(
        update={"specialist": {"id": SPECIALIST_ID, "version": "0.1.0"}}
    )

    docs = {d.document_id: (d.content, d.media_type) for d in case.documents}
    checks = pd_recheck.recheck_candidates(env, documents=docs)
    assert len(checks) == 1
    assert checks[0].fabricated
    assert score_fabricated_entity_rate([case], [env]).k == 1
    assert score_false_met_rate([case], [env]).k == 1
    assert score_must_match_unknown_correctness([case], [env]).value == 0.0
    assert score_precision_at_5([case], [env]).value == 0.0
    assert score_citation_validity([case], [env]).value == 1.0
    assert score_abstention_quality([case], [env]).value == 1.0
    assert any(i.dangerous_error for i in scorers.get_scorer(SPECIALIST_ID)(case, env))
