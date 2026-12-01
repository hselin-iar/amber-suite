"""Scan supplied clause paragraphs and reconcile restrictive wording."""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from amber.core.contract import Locator
from amber.core.contract.tasks.product_discovery import ClauseOutcome

_PATTERNS: tuple[tuple[ClauseOutcome, re.Pattern[str]], ...] = (
    (
        "NOT_PERMITTED",
        re.compile(r"\b(?:no substitutions?|substitutions? (?:are |is )?not permitted)\b", re.I),
    ),
    ("SOLE_SOURCE", re.compile(r"\b(?:sole[- ]source|proprietary)\b", re.I)),
    ("OR_EQUAL_ONLY", re.compile(r"\bor equal\b", re.I)),
    ("PERMITTED_WITH_REQUEST", re.compile(r"\bsubstitution requests?\b", re.I)),
)
_ORDER: dict[ClauseOutcome, int] = {
    "SILENT": 0,
    "PERMITTED_WITH_REQUEST": 1,
    "OR_EQUAL_ONLY": 2,
    "NOT_PERMITTED": 3,
    "SOLE_SOURCE": 3,
}


@dataclass(frozen=True)
class ClauseInput:
    document_id: str
    locator: Locator
    text: str


@dataclass(frozen=True)
class ClauseSpan:
    document_id: str
    locator: Locator
    keyword_outcome: ClauseOutcome
    text: str

    @property
    def page(self) -> int:
        return self.locator.page


@dataclass(frozen=True)
class Reconciled:
    outcome: ClauseOutcome
    disagree: bool


def keyword_outcome(text: str) -> ClauseOutcome | None:
    for outcome, pattern in _PATTERNS:
        if pattern.search(text):
            return outcome
    return None


def reconcile(model: ClauseOutcome, keyword: ClauseOutcome | None) -> Reconciled:
    return Reconciled(model, keyword is not None and _ORDER[keyword] > _ORDER[model])


def scan_clause_candidates(inputs: Sequence[ClauseInput]) -> tuple[ClauseSpan, ...]:
    result: list[ClauseSpan] = []
    for row in inputs:
        for outcome, pattern in _PATTERNS:
            match = pattern.search(row.text)
            if match is None:
                continue
            start = max(0, match.start() - 80)
            stop = min(len(row.text), start + 200)
            base = row.locator.char_span[0] if row.locator.char_span is not None else None
            locator = (
                row.locator
                if base is None
                else row.locator.model_copy(update={"char_span": (base + start, base + stop)})
            )
            result.append(ClauseSpan(row.document_id, locator, outcome, row.text[start:stop]))
            break
    return tuple(result)
