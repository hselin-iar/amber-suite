"""Rubric loader and `map_answers` (DOC3-reviewer_challenger §P.3.2; DOC2 §S.3) — pure.

Every statement is phrased so TRUE means "the claim holds". A FALSE answer maps to the item's
`maps_to` verdict. Precedence: a hard negative (`not_supported` / `inconsistent`) wins; else any
CANNOT_TELL or a FALSE on an item that maps to `cannot_assess` (R-ANY-0) gives `cannot_assess`;
else a FALSE that maps to `partial` gives `partial`; else `supported`. The rubric item returned is
the first item (in the kind's order) that decided the verdict; `supported` returns the first item.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

from pydantic import ConfigDict, Field, model_validator

from amber.core.contract.base import StrictModel
from amber.core.contract.tasks.reviewer import CheckKind, RubricItemId, StatementAnswer, Verdict

__all__ = ["Rubric", "RubricItem", "map_answers"]

_HARD: frozenset[Verdict] = frozenset({"not_supported", "inconsistent"})


class RubricItem(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    statement: str = Field(min_length=1)
    maps_to: Verdict


class Rubric(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: str
    owner: str
    status: str
    basis: str = Field(min_length=1)
    items: dict[RubricItemId, RubricItem]
    kinds: dict[CheckKind, list[RubricItemId]]
    worked_examples: list[dict[str, Any]] = Field(default_factory=lambda: list[dict[str, Any]]())
    sha256: str = ""

    @model_validator(mode="after")
    def _known_items(self) -> Rubric:
        for kind, ids in self.kinds.items():
            unknown = [i for i in ids if i not in self.items]
            if unknown or not ids:
                raise ValueError(f"rubric kind {kind}: unknown or no items {unknown}")
        return self

    @classmethod
    def from_bytes(cls, raw: bytes, data: Mapping[str, Any]) -> Rubric:
        return cls.model_validate({**data, "sha256": hashlib.sha256(raw).hexdigest()})

    def statements_for(self, kind: CheckKind) -> list[tuple[RubricItemId, str]]:
        return [(i, self.items[i].statement) for i in self.kinds[kind]]

    def map_answers(
        self,
        kind: CheckKind,
        answers: Mapping[str, StatementAnswer],
        *,
        unit_incompatible: bool = False,
    ) -> tuple[Verdict, RubricItemId]:
        return map_answers(self, kind, answers, unit_incompatible=unit_incompatible)


def map_answers(
    rubric: Rubric,
    kind: CheckKind,
    answers: Mapping[str, StatementAnswer],
    *,
    unit_incompatible: bool = False,
) -> tuple[Verdict, RubricItemId]:
    """The §S.3 table. Every statement of the kind must be answered; unknown items are refused."""
    order = rubric.kinds[kind]
    missing = [i for i in order if i not in answers]
    extra = [i for i in answers if i not in order]
    if missing or extra:
        raise ValueError(f"answers for {kind}: missing {missing}, not in the kind {extra}")
    if unit_incompatible and "R-EQ-3" in order:
        return "not_supported", "R-EQ-3"
    false_maps: list[tuple[RubricItemId, Verdict]] = [
        (i, rubric.items[i].maps_to) for i in order if answers[i] == "FALSE"
    ]
    hard: list[tuple[RubricItemId, Verdict]] = [(i, v) for i, v in false_maps if v in _HARD]
    if hard:
        return hard[0][1], hard[0][0]
    unclear = [
        i
        for i in order
        if answers[i] == "CANNOT_TELL"
        or (answers[i] == "FALSE" and rubric.items[i].maps_to == "cannot_assess")
    ]
    if unclear:
        return "cannot_assess", unclear[0]
    partial = [i for i, v in false_maps if v == "partial"]
    if partial:
        return "partial", partial[0]
    return "supported", order[0]
