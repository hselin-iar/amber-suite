"""Reviewer families `source_support`, `equivalence` and `clean` (DOC3-reviewer_challenger §P.10,
§P.13 row 8): determinism, answer-key validity against the reviewer's and the producers' models."""

from __future__ import annotations

import ast
import hashlib
import io
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pypdf
import pytest
from pydantic import BaseModel, ValidationError

from amber.core.contract.evidence import Evidence
from amber.core.contract.ids import subject_key
from amber.core.contract.tasks import bid_leveling, compliance, lead_time, prequal
from amber.core.contract.tasks.reviewer import (
    REVIEW_DEFAULT_SEVERITY,
    EquivalencePayload,
    JudgedPayload,
    ReviewFindingsTask,
    payload_model_for,
)
from amber.eval import splits
from amber.generator.case import Case, canonical_bytes, write_case
from amber.generator.families import all_families, get_family, load_families
from amber.generator.families.reviewer import equivalence as eq_mod
from amber.generator.families.reviewer import source_support as ss_mod
from amber.generator.families.reviewer._targets import PRODUCER_FAMILY, PRODUCER_TYPE
from amber.generator.families.reviewer.clean import CleanParams
from amber.generator.families.reviewer.equivalence import EquivalenceParams
from amber.generator.families.reviewer.source_support import SourceSupportParams
from amber.generator.seed import seed_findings

PRODUCER_MODELS: dict[str, type[BaseModel]] = {
    **compliance.PAYLOAD_BY_TYPE,
    **bid_leveling.PAYLOAD_MODELS,
    **prequal.PAYLOAD_MODELS,
    "quote_check": lead_time.QuoteCheckPayload,  # lead_time declares no PAYLOAD_MODELS map
}
PRODUCER_FAMILIES: dict[str, Mapping[Any, str]] = {
    "verdict_compliant": compliance.SUBJECT_FAMILY,
    "line_mapping": bid_leveling.SUBJECT_FAMILY,
    "criterion_result": prequal.SUBJECT_FAMILY,
    "quote_check": lead_time.SUBJECT_FAMILY,
}
REVIEWER_FAMILIES = ("reviewer.source_support", "reviewer.equivalence", "reviewer.clean")
GEN_ROOT = Path(__file__).resolve().parents[3] / "src/amber/generator/families/reviewer"


@pytest.fixture(scope="module")
def dev_cases() -> list[Case]:
    cases, _ = splits.materialise("dev")
    return [c for c in cases if c.family in REVIEWER_FAMILIES]


def _tree(case: Case, root: Path) -> dict[str, str]:
    out = write_case(case, root)
    return {
        str(p.relative_to(out)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(out.rglob("*"))
        if p.is_file()
    }


SAMPLES: list[Any] = (
    [("reviewer.source_support", {"issue": issue}) for issue in ss_mod.ISSUES]
    + [
        (
            "reviewer.equivalence",
            {"pair_kind": kind, "unit_table": True}
            if kind == "quantity_type"
            else {"pair_kind": kind},
        )
        for kind in eq_mod.PAIR_KINDS
    ]
    + [
        ("reviewer.clean", {"control_of": "source_support"}),
        ("reviewer.clean", {"control_of": "equivalence"}),
    ]
)


def _generate(name: str, seed: int, params: dict[str, object]) -> Case:
    family = get_family(name)
    return family.generate(seed, family.params_model.model_validate(params))


def test_families_are_registered() -> None:
    load_families()
    assert set(REVIEWER_FAMILIES) <= {f.name for f in all_families()}
    assert {get_family(n).specialist for n in REVIEWER_FAMILIES} == {"reviewer_challenger"}


@pytest.mark.parametrize(("name", "params"), SAMPLES)
def test_same_seed_is_byte_identical_and_other_seeds_differ(
    name: str, params: dict[str, object], tmp_path: Path
) -> None:
    load_families()
    a = _tree(_generate(name, 3, params), tmp_path / "a")
    b = _tree(_generate(name, 3, params), tmp_path / "b")
    c = _tree(_generate(name, 4, params), tmp_path / "c")
    assert a == b
    assert set(a) >= {"case.json", "request.json", "key.json"}
    assert a["request.json"] != c["request.json"]
    assert a["key.json"] != c["key.json"]
    assert any(a[f] != c[f] for f in a if f.startswith("documents/"))


def test_dev_split_counts(dev_cases: list[Case]) -> None:
    planted = Counter(r.planted_issue_id for c in dev_cases for r in c.key.rows)
    assert planted.pop(None) == 30
    assert planted == {
        "RV-PI-SS-01": 4,
        "RV-PI-SS-02": 2,
        "RV-PI-SS-03": 4,
        "RV-PI-SS-04": 2,
        "RV-PI-SS-05": 2,
        "RV-PI-SS-06": 2,
        "RV-PI-SS-07": 2,
        "RV-PI-EQ-01": 2,
        "RV-PI-EQ-02": 2,
        "RV-PI-EQ-03": 1,
        "RV-PI-EQ-04": 2,
        "RV-PI-EQ-05": 1,
    }
    assert len({c.case_id for c in dev_cases}) == len(dev_cases)
    assert {c.split for c in dev_cases} == {"dev"}


def test_target_subject_families_are_the_producers_own() -> None:
    for kind, finding_type in PRODUCER_TYPE.items():
        assert PRODUCER_FAMILIES[finding_type][finding_type] == PRODUCER_FAMILY[kind]


def test_seeded_findings_validate_against_the_producers_models(dev_cases: list[Case]) -> None:
    for case in dev_cases:
        findings = seed_findings(case.request["seed_findings"], PRODUCER_MODELS)
        assert len(findings) == 1
        finding = findings[0]
        assert finding.statement.startswith("SYN-")
        assert finding.dispute_state == "none"
        task = ReviewFindingsTask.model_validate(case.request["task"])
        assert task.target_finding_ids == [finding.finding_id]
        assert task.check_kinds is not None
        assert len(task.check_kinds) == 1


def test_key_rows_use_the_reviewer_contract(dev_cases: list[Case]) -> None:
    for case in dev_cases:
        (row,) = case.key.rows
        fields = row.fields
        target = case.request["seed_findings"][0]
        kind = fields["check_kind"]
        expected = fields["expected"]
        assert fields["target_finding_id"] == target["finding_id"]
        assert row.subject_key == subject_key(
            "review_target",
            [target["subject_key"], kind],  # type: ignore[arg-type]
        )
        assert row.severity == (
            None
            if row.finding_type == "source_mismatch"
            else REVIEW_DEFAULT_SEVERITY[row.finding_type]
        )
        model = payload_model_for(row.finding_type, kind)
        base: dict[str, Any] = {
            "check_kind": kind,
            "rubric_version": "rc-rubric-test",
            "target_specialist": None,
            "target_type": target["type"],
            "target_subject_key": target["subject_key"],
            "target_output_hash": None,
            "verdict": expected["verdict"],
            "rubric_item": expected.get("rubric_item", "R-ANY-0"),
        }
        if model is EquivalencePayload:
            base |= {
                "cause": expected["cause"],
                "sides_cited": expected["sides_cited"],
                "quantity_types": expected.get("quantity_types"),
                "lane": expected["lane"],
            }
        else:
            assert model is JudgedPayload
        model.model_validate(base)
        assert (row.planted_issue_id is None) == (row.finding_type == "no_challenge_raised")
        if row.finding_type == "no_challenge_raised":
            assert expected["verdict"] == "supported"
            assert "rubric_item" not in expected


def test_ss_rubric_mapping_matches_finding_type(dev_cases: list[Case]) -> None:
    for case in dev_cases:
        (row,) = case.key.rows
        expected = row.fields["expected"]
        if row.fields["check_kind"] != "source_support" or row.planted_issue_id is None:
            continue
        # DOC3 §P.3 rules.support.finding_type_for / rubric.map_answers
        if row.finding_type == "polarity_mismatch":
            assert (expected["verdict"], expected["rubric_item"]) == ("not_supported", "R-SS-3")
            assert row.dangerous_if_missed
        elif row.finding_type == "partial_support":
            assert (expected["verdict"], expected["rubric_item"]) == ("partial", "R-SS-2")
        else:
            assert row.finding_type == "source_mismatch"
            assert expected["verdict"] == "not_supported"
            assert expected["rubric_item"] in {"R-SS-1", "R-SS-4"}
            assert row.severity is None


def test_only_qualifier_on_next_page_case_is_agentic_only(dev_cases: list[Case]) -> None:
    flagged = {
        r.planted_issue_id
        for c in dev_cases
        for r in c.key.rows
        if r.fields["expected"].get("agentic_only")
    }
    assert flagged == {"RV-PI-SS-04"}


def test_cited_quotes_are_on_the_cited_page_of_the_cited_document(dev_cases: list[Case]) -> None:
    for case in dev_cases:
        finding = case.request["seed_findings"][0]
        evidence = [Evidence.model_validate(e) for e in case.request["seed_evidence"]]
        assert [e.evidence_id for e in evidence] == finding["evidence_ids"]
        docs = {d.document_id: d for d in case.documents}
        for ev in evidence:
            assert ev.document_id is not None
            assert ev.locator is not None
            doc = docs[ev.document_id]
            assert ev.document_version_hash == doc.sha256
            pages = pypdf.PdfReader(io.BytesIO(doc.content)).pages
            text = " ".join((pages[ev.locator.page - 1].extract_text() or "").split())
            assert " ".join(ev.quote.split()) in text, case.case_id


def test_planted_text_is_in_the_documents(dev_cases: list[Case]) -> None:
    def page_text(case: Case, document_id: str, page: int) -> str:
        doc = next(d for d in case.documents if d.document_id == document_id)
        pages = pypdf.PdfReader(io.BytesIO(doc.content)).pages
        return " ".join((pages[page].extract_text() or "").split())

    for case in dev_cases:
        issue = case.key.rows[0].planted_issue_id
        quote = case.request["seed_evidence"][-1]["quote"]
        if issue == "RV-PI-SS-02":
            assert "not to exceed" in quote
        if issue == "RV-PI-SS-01":
            assert quote.rstrip(".").endswith(("by others", "excluded"))
        if issue == "RV-PI-SS-07":
            assert "superseded by Addendum 2" in quote
        if issue == "RV-PI-SS-04":
            assert len(pypdf.PdfReader(io.BytesIO(case.documents[0].content)).pages) == 2
            assert "Note 1:" in page_text(case, "D-SRC", 1)
            assert "Note 1" not in quote
        if issue == "RV-PI-SS-05":
            assert "marketing brochure" in page_text(case, "D-SRC", 0)


def test_one_side_uncited_cites_only_the_offered_side(dev_cases: list[Case]) -> None:
    (case,) = [c for c in dev_cases if c.key.rows[0].planted_issue_id == "RV-PI-EQ-05"]
    sides = [e["side"] for e in case.request["seed_evidence"]]
    assert sides == ["claim"]
    expected = case.key.rows[0].fields["expected"]
    assert expected["sides_cited"] == {"left": False, "right": True}
    assert (expected["lane"], expected["cause"], expected["rubric_item"]) == (
        "code",
        "one_side_uncited",
        "R-EQ-1",
    )


def test_clean_cases_have_nothing_planted_and_match_their_planted_siblings(
    dev_cases: list[Case],
) -> None:
    clean = [c for c in dev_cases if c.family == "reviewer.clean"]
    assert len(clean) == 30
    assert all(c.key.rows[0].finding_type == "no_challenge_raised" for c in clean)
    assert {c.key.rows[0].fields["check_kind"] for c in clean} == {"source_support", "equivalence"}
    producers = {c.request["seed_findings"][0]["type"] for c in clean}
    assert producers == set(PRODUCER_FAMILIES)


@pytest.mark.parametrize(
    ("model", "params"),
    [
        (SourceSupportParams, {"issue": "RV-PI-SS-04", "page_distance": 0}),
        (SourceSupportParams, {"issue": "RV-PI-SS-03", "page_distance": 1}),
        (SourceSupportParams, {"issue": "RV-PI-SS-01", "producer": "compliance_verdict"}),
        (SourceSupportParams, {"issue": "RV-PI-SS-99"}),
        (EquivalenceParams, {"pair_kind": "coverage_form", "unit_table": True}),
        (CleanParams, {"control_of": "equivalence", "producer": "compliance_verdict"}),
        (CleanParams, {"control_of": "source_support", "pair_kind": "rating_category"}),
        (CleanParams, {"control_of": "equivalence", "pair_kind": "one_side_uncited"}),
    ],
)
def test_inconsistent_params_are_refused(model: type[BaseModel], params: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        model.model_validate(params)


@pytest.mark.parametrize("producer", list(ss_mod.ISSUES["RV-PI-SS-05"].producers))
def test_a_payload_that_drifts_from_the_producer_is_refused(producer: str) -> None:
    case = _generate("reviewer.source_support", 0, {"issue": "RV-PI-SS-05", "producer": producer})
    finding = dict(case.request["seed_findings"][0])
    seed_findings([finding], PRODUCER_MODELS)
    finding["payload"] = {}
    with pytest.raises(ValidationError):
        seed_findings([finding], PRODUCER_MODELS)


def test_generator_source_imports_no_producer_or_specialist() -> None:
    banned = ("amber.specialists", "amber.core.contract.tasks.")
    allowed = ("amber.core.contract.tasks.reviewer",)
    for path in GEN_ROOT.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            names = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
                if isinstance(node, ast.ImportFrom)
                else []
            )
            for name in names:
                assert not name.startswith(banned) or name.startswith(allowed), (path.name, name)


def test_case_json_is_canonical(dev_cases: list[Case]) -> None:
    case = dev_cases[0]
    assert canonical_bytes(case.key.model_dump(mode="json")).endswith(b"\n")
