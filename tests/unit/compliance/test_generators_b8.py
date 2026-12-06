"""B8 unit tests for spec_submittal_compliance synthetic generators & PDF ingest (DOC4 B8)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from amber.core.evidence import DocumentReader
from amber.core.ingest import (
    InMemoryDocumentRepo,
    OriginalStore,
    Provenance,
    load_ingest_config,
    register_document,
)
from amber.eval import reextract
from amber.generator.case import write_case
from amber.generator.families import get_family, load_families

COMPLIANCE_FAMILIES = (
    "compliance.gen_set_submittal",
    "compliance.ups_submittal",
    "compliance.candidate_check",
    "compliance.requirement_build",
    "compliance.adversarial",
    "compliance.ood_layouts",
    "compliance.hero_compliance",
)


def _hashes(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def test_compliance_families_registered_and_deterministic(tmp_path: Path) -> None:
    load_families()
    for fname in COMPLIANCE_FAMILIES:
        fam = get_family(fname)
        c1 = fam.generate(2, fam.params_model())
        c2 = fam.generate(2, fam.params_model())
        slug = fname.split(".")[-1]
        h1 = _hashes(write_case(c1, tmp_path / f"{slug}_a"))
        h2 = _hashes(write_case(c2, tmp_path / f"{slug}_b"))
        assert h1 == h2


def test_compliance_pdfs_ingest_and_reextract_cleanly(tmp_path: Path) -> None:
    load_families()
    repo = InMemoryDocumentRepo()
    orig = OriginalStore(tmp_path / "orig")
    prov = Provenance(origin="synthetic", generator_version="B8-test", seed=1)
    for idx, fname in enumerate(COMPLIANCE_FAMILIES):
        fam = get_family(fname)
        case = fam.generate(idx, fam.params_model())
        for doc in case.documents:
            register_document(
                repo,
                orig,
                scope_id="SCOPE-1",
                data=doc.content,
                doc_type="requirement",
                provenance=prov,
                document_id=doc.document_id,
            )
            txt = reextract.page_text(doc.content, doc.media_type, 1)
            assert txt is not None
            assert txt.strip()
            if "SPEC" in doc.document_id:
                assert "2000 kW" in txt
    reader = DocumentReader(
        repo, orig, load_ingest_config(), scope_ids=frozenset({"SCOPE-1"}), temp_dir=tmp_path
    )
    assert reader.page_count("DOC-SC-SPEC-0000") == 1
