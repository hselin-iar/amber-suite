"""Approval-vocabulary scan of the reviewer contract (DOC3-reviewer_challenger §P.2.1, §P.11):
every Literal, finding type, REVIEW_DEFAULT_SEVERITY key, subject family and every enum/const in
the reviewer models' JSON Schemas. Whole-word match through the shared contract scanner."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, Literal, cast, get_args, get_origin

from pydantic import BaseModel

from amber.core.contract.tasks import reviewer
from tests.contract.test_vocabulary import forbidden_in, scan_literal


def _schema_strings(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        for key, value in cast(dict[str, Any], node).items():
            if key == "enum":
                yield from (v for v in cast(list[Any], value) if isinstance(v, str))
            elif key == "const" and isinstance(value, str):
                yield value
            else:
                yield from _schema_strings(value)
    elif isinstance(node, list):
        for item in cast(list[Any], node):
            yield from _schema_strings(item)


def reviewer_vocabulary_hits() -> list[str]:
    hits: list[str] = []
    for name in reviewer.__all__:
        obj = getattr(reviewer, name)
        if get_origin(obj) is Literal:
            hits += scan_literal(get_args(obj), f"reviewer.{name}")
        elif isinstance(obj, type) and issubclass(obj, BaseModel):
            strings = tuple(sorted(set(_schema_strings(obj.model_json_schema()))))
            hits += scan_literal(strings, f"reviewer.{name} schema")
    hits += scan_literal(tuple(reviewer.REVIEW_DEFAULT_SEVERITY), "REVIEW_DEFAULT_SEVERITY")
    hits += scan_literal(tuple(reviewer.SUBJECT_FAMILY.values()), "SUBJECT_FAMILY")
    return hits


def test_reviewer_contract_has_no_approval_vocabulary() -> None:
    hits = reviewer_vocabulary_hits()
    assert not hits, "\n".join(hits)


def test_scan_reaches_every_literal_and_model() -> None:
    literals = [n for n in reviewer.__all__ if get_origin(getattr(reviewer, n)) is Literal]
    assert {"Verdict", "ReviewFindingType", "CheckKind", "LinkState", "SuggestedAction"} <= set(
        literals
    )
    strings = set(_schema_strings(reviewer.JudgedPayload.model_json_schema()))
    assert {"supported", "not_supported", "source_support", "different_family"} <= strings


def test_equivalence_is_allowed() -> None:
    assert forbidden_in("equivalence") == set()
    assert forbidden_in("equivalence_unsupported") == set()
    assert "equivalence" in get_args(reviewer.CheckKind)
    assert "equivalence_unsupported" in get_args(reviewer.ReviewFindingType)


def test_forbidden_whole_words_fail() -> None:
    assert forbidden_in("equivalent") == {"equivalent"}
    assert forbidden_in("guaranteed") == {"guaranteed"}
    assert scan_literal(("supported", "approved"), "x") == ["x Literal 'approved': ['approved']"]


def test_reviewer_outcomes_never_say_verified_or_approved() -> None:
    for value in (*get_args(reviewer.Verdict), *get_args(reviewer.ReviewFindingType)):
        assert "verified" not in value
        assert not forbidden_in(value)
