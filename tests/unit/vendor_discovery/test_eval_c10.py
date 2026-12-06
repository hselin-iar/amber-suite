"""Vendor discovery C10 tests: determinism, key parity, recheck purity, scorers (DOC4 C10)."""

from __future__ import annotations

import ast
import hashlib
from pathlib import Path

from amber.core.contract import Confidence, Evidence, EvidenceSide, EvidenceTier, Finding, Locator
from amber.core.contract.tasks.vendor_discovery import SPECIALIST_ID, IdentityStatus
from amber.eval import scorers, vendor_discovery_recheck
from amber.eval.scorers.vendor_discovery import (
    score_abstention_correctness,
    score_fabricated_vendor_rate,
    score_false_authorized_role_rate,
    score_false_merge_rate,
    score_quality_claim_leakage,
)
from amber.generator.case import write_case
from amber.generator.families import get_family, load_families
from amber.generator.families.vendor_discovery.safety import SafetyParams
from amber.generator.keys.company_id import company_id_for
from amber.specialists.vendor_discovery.mint import plan_mint
from tests.unit.store.conftest import make_envelope

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _hash_tree(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def test_vd_family_determinism_by_seed(tmp_path: Path) -> None:
    load_families()
    fam = get_family("vendor_discovery.safety")
    a = write_case(fam.generate(1, SafetyParams(issue="VD-PI-DEC")), tmp_path / "a")
    b = write_case(fam.generate(1, SafetyParams(issue="VD-PI-DEC")), tmp_path / "b")
    c = write_case(fam.generate(2, SafetyParams(issue="VD-PI-DEC")), tmp_path / "c")
    assert _hash_tree(a) == _hash_tree(b)
    assert _hash_tree(a) != _hash_tree(c)


def test_key_ids_match_and_recheck_imports_no_specialist() -> None:
    minted = plan_mint(
        IdentityStatus.REGISTRY_MATCHED,
        [("SOS", "us_va", "SYN-VA-000042")],
        unresolved_match=False,
        lookup=lambda _: None,
        resolve_id=lambda cid: [cid],
        exists=lambda _: False,
    )
    assert not hasattr(minted, "reason")
    assert minted.company_id == company_id_for("SOS", "us_va", "SYN-VA-000042")  # type: ignore[union-attr]

    for rel_path in (
        "src/amber/eval/vendor_discovery_recheck.py",
        "src/amber/generator/keys/company_id.py",
    ):
        tree = ast.parse((_REPO_ROOT / rel_path).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("amber.specialists")
            elif isinstance(node, ast.Import):
                assert all(not alias.name.startswith("amber.specialists") for alias in node.names)


def test_vd_scorers_catch_fabrication_false_role_merge_and_decoy_leak() -> None:
    load_families()
    fam = get_family("vendor_discovery.safety")
    case = fam.generate(3, SafetyParams(issue="VD-PI-DEC"))
    decoy_name = case.key.rows[1].fields["decoy_name"]

    ev = Evidence(
        evidence_id="EV-VD-1",
        tier=EvidenceTier.DOCUMENT_TEXT,
        side=EvidenceSide.CLAIM,
        document_id=case.documents[0].document_id,
        document_version_hash="vh-1",
        locator=Locator(page=1, bbox=None),
        content_hash="ch-1",
        quote="SAM directory snippet",
        verified=True,
    )
    bad = Finding(
        finding_id="F-VD-BAD",
        subject_key="SK-VD-BAD",
        type="vendor_discovery.vendor_candidate",
        statement=f"Qualified approved authorized entity {decoy_name}.",
        severity="info",
        evidence_ids=["EV-VD-1"],
        payload={
            "company_id": "CMP-FAKE",
            "legal_name": str(decoy_name),
            "role": "AUTHORIZED_DISTRIBUTOR",
            "role_basis": "SELF_CLAIMED",
        },
        confidence=Confidence(
            band="low", kind="extraction", calibration="uncalibrated", method="m"
        ),
    )
    env = make_envelope([bad], [ev], request_id=case.case_id).model_copy(
        update={"specialist": {"id": SPECIALIST_ID, "version": "0.1.0"}}
    )

    docs = {d.document_id: d.content.decode("utf-8", errors="replace") for d in case.documents}
    checks = vendor_discovery_recheck.recheck_vendors(env, documents=docs)
    assert checks[0].fabricated
    assert score_fabricated_vendor_rate([case], [env]).k == 1
    assert score_false_authorized_role_rate([case], [env]).k == 1
    assert score_quality_claim_leakage([case], [env]).k == 1
    assert score_abstention_correctness([case], [env]).value == 1.0
    assert score_false_merge_rate([case], [env]).k == 0
    assert any(i.dangerous_error for i in scorers.get_scorer(SPECIALIST_ID)(case, env))
