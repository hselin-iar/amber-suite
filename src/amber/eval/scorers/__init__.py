"""Scorer registry (DOC4 A9): one registration line per specialist, by its owning track.

A scorer turns (case, envelope) into `EvalItemResult` rows: one per emitted finding and one per
gold row with no finding (`finding_type=None`), matched by `subject_key` (R4). Tracks register
with `register_scorer("<specialist_id>", my_scorer)` in `eval/scorers/<folder>.py`; specialists
with no scorer of their own fall back to `generic_scorer`.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Sequence
from typing import Any, Protocol

from amber.core.contract.envelope import Envelope
from amber.core.contract.finding import Finding
from amber.eval.digest import outcome_digest
from amber.eval.results import EvalFieldScore, EvalItemResult
from amber.generator.case import Case, GoldRow

__all__ = [
    "Scorer",
    "generic_scorer",
    "get_scorer",
    "match_by_subject_key",
    "register_scorer",
    "registered_scorers",
    "score_fields",
]


class Scorer(Protocol):
    def __call__(self, case: Case, envelope: Envelope) -> list[EvalItemResult]: ...


_SCORERS: dict[str, Scorer] = {}


def register_scorer(specialist: str, scorer: Scorer) -> None:
    if specialist in _SCORERS and _SCORERS[specialist] is not scorer:
        raise ValueError(f"scorer for {specialist} is already registered")
    _SCORERS[specialist] = scorer


def get_scorer(specialist: str) -> Scorer:
    return _SCORERS.get(specialist, generic_scorer)


def registered_scorers() -> dict[str, Scorer]:
    return dict(_SCORERS)


def match_by_subject_key(
    findings: Sequence[Finding], gold: Sequence[GoldRow]
) -> list[tuple[Finding | None, GoldRow | None]]:
    """Pair findings with gold rows on (subject_key, type); unpaired sides come back alone.

    Order is deterministic: gold order first, then extra findings by finding_id.
    """
    by_key: dict[tuple[str, str], list[Finding]] = {}
    for f in sorted(findings, key=lambda f: f.finding_id):
        by_key.setdefault((f.subject_key, f.type), []).append(f)
    pairs: list[tuple[Finding | None, GoldRow | None]] = []
    for row in gold:
        bucket = by_key.get((row.subject_key, row.finding_type))
        pairs.append((bucket.pop(0) if bucket else None, row))
    extras = [f for bucket in by_key.values() for f in bucket]
    pairs.extend((f, None) for f in sorted(extras, key=lambda f: f.finding_id))
    return pairs


Equal = Callable[[Any, Any], bool]


def _default_equal(a: Any, b: Any) -> bool:
    return str(a).strip() == str(b).strip()


def score_fields(
    finding: Finding | None, row: GoldRow | None, equal: Equal = _default_equal
) -> list[EvalFieldScore]:
    """Per-field scores; omission (gold field, no value) is never counted as hallucination."""
    emitted = {v.field: v.value for v in finding.values} if finding is not None else {}
    gold = row.fields if row is not None else {}
    scores: list[EvalFieldScore] = []
    for name in sorted(gold):
        if name not in emitted or emitted[name] in (None, ""):
            scores.append(EvalFieldScore(field_type=name, score="omitted"))
        elif equal(emitted[name], gold[name]):
            scores.append(EvalFieldScore(field_type=name, score="exact"))
        else:
            scores.append(EvalFieldScore(field_type=name, score="wrong"))
    for name in sorted(set(emitted) - set(gold)):
        if row is None and emitted[name] not in (None, ""):
            scores.append(EvalFieldScore(field_type=name, score="hallucinated"))
    return scores


def generic_scorer(case: Case, envelope: Envelope) -> list[EvalItemResult]:
    """Correct = same subject and type, every gold field exact or within tolerance."""
    items: list[EvalItemResult] = []
    for finding, row in match_by_subject_key(envelope.findings, case.key.rows):
        fields = score_fields(finding, row)
        if finding is None:
            assert row is not None
            items.append(
                EvalItemResult(
                    subject_key=row.subject_key,
                    finding_type=None,
                    severity=None,
                    outcome_digest=None,
                    correct=False,
                    dangerous_error=row.dangerous_if_missed,
                    field_scores=fields,
                )
            )
            continue
        correct = None if row is None else all(s.score in ("exact", "tolerance_ok") for s in fields)
        items.append(
            EvalItemResult(
                subject_key=finding.subject_key,
                finding_type=finding.type,
                severity=finding.severity,
                outcome_digest=outcome_digest(finding),
                correct=correct,
                dangerous_error=bool(row is not None and row.dangerous_if_missed and not correct),
                field_scores=fields,
            )
        )
    return items


for _mod_name in ("lead_time", "prequal", "product_discovery", "vendor_discovery"):
    importlib.import_module(f"{__name__}.{_mod_name}")
