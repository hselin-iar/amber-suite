"""Rubric mapping (DOC3-RC §P.3.2 `map_answers`, E16; §P.11 rubric)."""

from __future__ import annotations

import itertools
from typing import Any, get_args

import pytest
from hypothesis import given
from hypothesis import strategies as st

from amber.core.contract.tasks.reviewer import CheckKind, StatementAnswer, Verdict
from amber.specialists.reviewer.config import ReviewerConfig

RUBRIC = ReviewerConfig.load().rubric
ANSWERS: tuple[StatementAnswer, ...] = ("TRUE", "FALSE", "CANNOT_TELL")
SS = ("R-SS-1", "R-SS-2", "R-SS-3", "R-SS-4")


def _expected(ans: dict[str, StatementAnswer]) -> tuple[str, str]:
    hard = [i for i in ("R-SS-1", "R-SS-3", "R-SS-4") if ans[i] == "FALSE"]
    if hard:
        return "not_supported", sorted(hard, key=SS.index)[0]
    unclear = [i for i in SS if ans[i] == "CANNOT_TELL"]
    if unclear:
        return "cannot_assess", unclear[0]
    if ans["R-SS-2"] == "FALSE":
        return "partial", "R-SS-2"
    return "supported", "R-SS-1"


@pytest.mark.parametrize("combo", list(itertools.product(ANSWERS, repeat=4)))
def test_precedence_truth_table(combo: tuple[StatementAnswer, ...]) -> None:
    ans: dict[str, StatementAnswer] = dict(zip(SS, combo, strict=True))
    got = RUBRIC.map_answers("source_support", {**ans, "R-ANY-0": "TRUE"})
    assert got == _expected(ans)


def test_e16_false_ss2_and_cannot_tell_ss1_is_cannot_assess() -> None:
    ans: dict[str, Any] = {
        "R-SS-1": "CANNOT_TELL",
        "R-SS-2": "FALSE",
        "R-SS-3": "TRUE",
        "R-SS-4": "TRUE",
        "R-ANY-0": "TRUE",
    }
    assert RUBRIC.map_answers("source_support", ans) == ("cannot_assess", "R-SS-1")


def test_any_0_false_is_cannot_assess() -> None:
    ans: dict[str, Any] = {i: "TRUE" for i in SS} | {"R-ANY-0": "FALSE"}
    assert RUBRIC.map_answers("source_support", ans) == ("cannot_assess", "R-ANY-0")


@given(st.sampled_from(sorted(RUBRIC.kinds)), st.data())
def test_supported_iff_every_answer_true(kind: CheckKind, data: st.DataObject) -> None:
    items = RUBRIC.kinds[kind]
    ans: dict[str, StatementAnswer] = {i: data.draw(st.sampled_from(ANSWERS)) for i in items}
    verdict, item = RUBRIC.map_answers(kind, ans)
    assert (verdict == "supported") == all(a == "TRUE" for a in ans.values())
    assert item in items


@pytest.mark.parametrize(
    ("kind", "item", "verdict"),
    [
        ("equivalence", "R-EQ-2", "not_supported"),
        ("consistency", "R-CC-1", "inconsistent"),
        ("memo_line", "R-CC-2", "inconsistent"),
        ("assumption", "R-AS-1", "not_supported"),
        ("scope_creep", "R-SC-1", "not_supported"),
    ],
)
def test_false_maps_per_kind(kind: CheckKind, item: str, verdict: str) -> None:
    ans: dict[str, StatementAnswer] = {i: "TRUE" for i in RUBRIC.kinds[kind]}
    ans[item] = "FALSE"
    assert RUBRIC.map_answers(kind, ans) == (verdict, item)


def test_unit_incompatible_is_not_supported_on_r_eq_3() -> None:
    ans: dict[str, StatementAnswer] = {i: "TRUE" for i in RUBRIC.kinds["equivalence"]}
    assert RUBRIC.map_answers("equivalence", ans, unit_incompatible=True) == (
        "not_supported",
        "R-EQ-3",
    )


def test_missing_or_foreign_answers_are_refused() -> None:
    with pytest.raises(ValueError, match="missing"):
        RUBRIC.map_answers("source_support", {"R-SS-1": "TRUE"})
    full: dict[str, StatementAnswer] = {i: "TRUE" for i in RUBRIC.kinds["source_support"]}
    with pytest.raises(ValueError, match="not in the kind"):
        RUBRIC.map_answers("source_support", {**full, "R-EQ-2": "TRUE"})


def test_rubric_file_is_well_formed() -> None:
    verdicts = set(get_args(Verdict))
    assert all(item.maps_to in verdicts for item in RUBRIC.items.values())
    assert set(RUBRIC.kinds) == set(get_args(CheckKind))
    assert all(ids[-1] == "R-ANY-0" for ids in RUBRIC.kinds.values())
    assert RUBRIC.statements_for("source_support")[0][0] == "R-SS-1"
