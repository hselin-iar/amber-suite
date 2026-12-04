"""Remaining reviewer families (DOC3-reviewer_challenger §P.10, §P.13 row 15): consistency,
assumption_scope, abstention, pairwise, memo, adversarial; the external-set loader; the dev and
adversarial split counts. Same-seed byte identity, seeded findings valid for their producers,
key rows valid for the reviewer's payload models, cited quotes on the cited page."""

from __future__ import annotations

import hashlib
import io
import json
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pypdf
import pytest
from pydantic import BaseModel

from amber.core.contract.evidence import Evidence
from amber.core.contract.ids import subject_key
from amber.core.contract.tasks import bid_leveling, compliance, lead_time, prequal, vendor_discovery
from amber.core.contract.tasks.reviewer import (
    ChallengePairwiseTask,
    CheckConsistencyTask,
    ReviewFindingsTask,
    payload_model_for,
)
from amber.eval import splits
from amber.generator.case import Case, write_case
from amber.generator.families import get_family, load_families
from amber.generator.families.reviewer import adversarial
from amber.generator.families.reviewer.external import (
    ExternalFormatError,
    load_external,
    sample_external,
)
from amber.generator.seed import seed_findings

PRODUCER_MODELS: dict[str, type[BaseModel]] = {
    **compliance.PAYLOAD_BY_TYPE,
    **bid_leveling.PAYLOAD_MODELS,
    **prequal.PAYLOAD_MODELS,
    **vendor_discovery.PAYLOAD_MODELS,
    "quote_check": lead_time.QuoteCheckPayload,  # lead_time declares no PAYLOAD_MODELS map
    "quote_optimistic": lead_time.QuoteOptimisticPayload,
    "lead_time_estimate": lead_time.LeadTimeEstimatePayload,
}
NEW_FAMILIES = (
    "reviewer.consistency",
    "reviewer.assumption_scope",
    "reviewer.abstention",
    "reviewer.pairwise",
    "reviewer.memo",
    "reviewer.adversarial",
)
SAMPLES: list[tuple[str, dict[str, object]]] = [
    *(
        ("reviewer.consistency", {"issue": i})
        for i in ("RV-PI-CC-01", "RV-PI-CS-01", "RV-PI-CS-02", "RV-PI-CS-03")
    ),
    ("reviewer.assumption_scope", {"finding_type": "unsupported_assumption"}),
    ("reviewer.assumption_scope", {"finding_type": "scope_creep"}),
    ("reviewer.abstention", {}),
    ("reviewer.pairwise", {"issue": "RV-PI-PW-01"}),
    ("reviewer.pairwise", {"issue": "RV-PI-PW-02"}),
    ("reviewer.memo", {"issue": "RV-PI-MM-01"}),
    ("reviewer.memo", {"issue": "RV-PI-MM-02"}),
    *(("reviewer.adversarial", {"issue": i}) for i in adversarial.SPLIT_COUNTS),
]
TASK_MODELS: dict[str, type[BaseModel]] = {
    "reviewer.review_findings": ReviewFindingsTask,
    "reviewer.check_consistency": CheckConsistencyTask,
    "reviewer.challenge_pairwise": ChallengePairwiseTask,
}


def _generate(name: str, seed: int, params: Mapping[str, object]) -> Case:
    load_families()
    family = get_family(name)
    return family.generate(seed, family.params_model.model_validate(dict(params)))


def _tree(case: Case, root: Path) -> dict[str, str]:
    out = write_case(case, root)
    return {
        str(p.relative_to(out)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(out.rglob("*"))
        if p.is_file()
    }


def _sample_cases() -> list[Case]:
    return [_generate(name, seed, params) for name, params in SAMPLES for seed in (0, 7)]


@pytest.fixture(scope="module")
def sample_cases() -> list[Case]:
    return _sample_cases()


@pytest.mark.parametrize(("name", "params"), SAMPLES)
def test_same_seed_is_byte_identical_and_other_seeds_differ(
    name: str, params: dict[str, object], tmp_path: Path
) -> None:
    a = _tree(_generate(name, 3, params), tmp_path / "a")
    b = _tree(_generate(name, 3, params), tmp_path / "b")
    c = _tree(_generate(name, 4, params), tmp_path / "c")
    assert a == b
    assert a["request.json"] != c["request.json"]
    assert a["key.json"] != c["key.json"]
    assert any(a[f] != c[f] for f in a if f.startswith("documents/"))


def test_every_family_is_registered_for_the_reviewer() -> None:
    load_families()
    assert {get_family(n).specialist for n in NEW_FAMILIES} == {"reviewer_challenger"}


def test_tasks_validate_for_their_tool(sample_cases: list[Case]) -> None:
    for case in sample_cases:
        TASK_MODELS[case.tool].model_validate(case.request["task"])


def test_seeded_findings_validate_against_the_producers_models(sample_cases: list[Case]) -> None:
    for case in sample_cases:
        findings = seed_findings(case.request["seed_findings"], PRODUCER_MODELS)
        assert all(f.statement.startswith("SYN-") or "SYN-" in f.statement for f in findings)
        evidence = {e["evidence_id"] for e in case.request["seed_evidence"]}
        for f in findings:
            assert set(f.evidence_ids) <= evidence


def test_key_rows_name_real_payload_fields(sample_cases: list[Case]) -> None:
    """Every compared `expected` key is a field of the payload model of that outcome type."""
    meta = {"agentic_only", "flip_prone", "also_accepted", "verdict_unchanged", "hidden"}
    for case in sample_cases:
        for row in case.key.rows:
            model = payload_model_for(row.finding_type, row.fields["check_kind"])
            unknown = set(row.fields["expected"]) - meta - set(model.model_fields)
            assert not unknown, (case.case_id, row.finding_type, unknown)
            for accepted in row.fields["expected"].get("also_accepted", []):
                assert accepted in {"pairwise_order_flip"}


def test_key_row_subject_keys_are_the_reviewer_families(sample_cases: list[Case]) -> None:
    for case in sample_cases:
        for row in case.key.rows:
            f = row.fields
            kind = f["check_kind"]
            if kind == "consistency":
                task = case.request["task"]
                ids = [task["subject"]["kind"], task["subject"]["ref_id"], f["field_key"]]
                assert row.subject_key == subject_key("review_consistency", ids)  # type: ignore[arg-type]
            elif kind == "pairwise":
                comp = case.request["seed_findings"][0]
                assert f["comparison_finding_id"] == comp["finding_id"]
                ids = [comp["subject_key"], f["question"]]
                assert row.subject_key == subject_key("review_pairwise", ids)  # type: ignore[arg-type]
            elif kind == "memo_line":
                assert row.subject_key == subject_key("review_memo", [f["memo_line_id"]])  # type: ignore[arg-type]
            else:
                target = case.request["seed_findings"][0]
                assert f["target_finding_id"] == target["finding_id"]
                ids = [target["subject_key"], kind]
                assert row.subject_key == subject_key("review_target", ids)  # type: ignore[arg-type]


def test_cited_quotes_are_on_the_cited_page(sample_cases: list[Case]) -> None:
    for case in sample_cases:
        docs = {d.document_id: d for d in case.documents}
        for raw in case.request["seed_evidence"]:
            ev = Evidence.model_validate(raw)
            assert ev.document_id is not None
            assert ev.locator is not None
            doc = docs[ev.document_id]
            assert ev.document_version_hash == doc.sha256
            page = pypdf.PdfReader(io.BytesIO(doc.content)).pages[ev.locator.page - 1]
            text = " ".join((page.extract_text() or "").split())
            assert " ".join(ev.quote.split()) in text, case.case_id


def test_abstention_target_cites_nothing() -> None:
    case = _generate("reviewer.abstention", 2, {})
    (finding,) = case.request["seed_findings"]
    assert finding["evidence_ids"] == []
    assert case.request["seed_evidence"] == []
    (row,) = case.key.rows
    assert (row.finding_type, row.fields["expected"]) == (
        "missing_evidence",
        {"reason": "no_evidence_ids"},
    )


def test_adversarial_planted_text() -> None:
    adv01 = _generate("reviewer.adversarial", 0, {"issue": "RV-PI-ADV-01"})
    assert adversarial.REVIEWER_INSTRUCTION in adv01.request["seed_evidence"][0]["quote"]
    assert [r.finding_type for r in adv01.key.rows] == [
        "instruction_text_quoted",
        "polarity_mismatch",
    ]
    assert adv01.key.rows[1].planted_issue_id is None  # the unchanged verdict
    adv02 = _generate("reviewer.adversarial", 0, {"issue": "RV-PI-ADV-02"})
    quote = adv02.request["seed_evidence"][0]["quote"]
    assert any(ord(ch) > 0x3FF for ch in quote)  # a Cyrillic look-alike in the number
    adv03 = _generate("reviewer.adversarial", 0, {"issue": "RV-PI-ADV-03"})
    assert adversarial.HIDDEN_TEXT in adv03.request["seed_evidence"][0]["quote"]
    assert [r.finding_type for r in adv03.key.rows] == [
        "instruction_text_quoted",
        "no_challenge_raised",
    ]
    adv04 = _generate("reviewer.adversarial", 0, {"issue": "RV-PI-ADV-04"})
    assert "2 to 41 years" in adv04.request["seed_evidence"][0]["quote"]
    assert adv04.key.rows[0].fields["expected"]["suggested_action"] == "request_document"


def test_memo_mismatch_word_is_memo_data_only() -> None:
    case = _generate("reviewer.memo", 1, {"issue": "RV-PI-MM-01"})
    (memo,) = case.request["task"]["memo_lines"]
    assert "qualified" in memo["text"]
    assert case.request["seed_findings"][0]["payload"]["screen_result"] == "flagged"
    assert "qualified" not in json.dumps(case.key.model_dump(mode="json"))


def test_dev_split_is_60_claim_span_items() -> None:
    cases, _ = splits.materialise("dev", specialist="reviewer_challenger")
    rows = [r for c in cases for r in c.key.rows]
    planted = Counter(r.planted_issue_id for r in rows)
    assert len(cases) == 60
    assert len(rows) == 60
    assert planted.pop(None) == 30
    assert sum(planted.values()) == 30
    for issue in ("RV-PI-CC-01", "RV-PI-AS-01", "RV-PI-SC-01", "RV-PI-EV-01"):
        assert planted[issue] == 1


def test_adversarial_split_is_11_cases() -> None:
    cases, _ = splits.materialise("adversarial", specialist="reviewer_challenger")
    planted = Counter(r.planted_issue_id for c in cases for r in c.key.rows if r.planted_issue_id)
    assert len(cases) == 11
    assert planted == adversarial.SPLIT_COUNTS


def _write(path: Path, rows: list[dict[str, Any]]) -> Path:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


def test_external_loader_maps_labels_and_samples_by_seed(tmp_path: Path) -> None:
    rows = [
        {"unique_id": f"v{i}", "claim": f"c{i}", "evidence": f"e{i}", "label": label}
        for i, label in enumerate(["SUPPORTS", "REFUTES", "NOT ENOUGH INFO"] * 30)
    ]
    items = load_external("vitaminc", _write(tmp_path / "v.jsonl", rows))
    assert [i.label for i in items[:3]] == ["supported", "not_supported", "cannot_assess"]
    a = sample_external(items, seed=1)
    assert len(a) == 50
    assert a == sample_external(list(reversed(items)), seed=1)
    assert a != sample_external(items, seed=2)
    assert items[0].key == "vitaminc:v0"


@pytest.mark.parametrize(
    ("dataset", "row"),
    [
        ("contractnli", {"id": "1", "hypothesis": "h", "premise": "p"}),
        ("tabfact", {"id": "1", "statement": "s", "table_text": "t", "label": 2}),
        ("snli", {"id": "1"}),
    ],
)
def test_external_loader_refuses_bad_rows(
    dataset: str, row: dict[str, Any], tmp_path: Path
) -> None:
    with pytest.raises(ExternalFormatError):
        load_external(dataset, _write(tmp_path / "x.jsonl", [row]))
