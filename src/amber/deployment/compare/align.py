"""Alignment on `subject_key` (DOC3-private_deployment §P.3.8, ruling R4) and `outcome_digest`.

`AlignKey = (case_id, specialist, subject_key)`. Every specialist's `SUBJECT_FAMILY` is
outcome-free, so a verdict that differs between the runs lands on the same key and is scored as a
disagreement. A key with findings on one side only is an omission (the candidate lacks it) or an
extra (the candidate adds it); gold keys with no finding arrive as `finding_type=None` items
written by the harness, so the answer key is never opened here. Repeats of one case are grouped
per run (`CaseAgg`).
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from amber.core.contract.finding import Finding
from amber.core.contract.tasks.deployment import EvalCaseResult, EvalItemResult

__all__ = [
    "AlignKey",
    "AlignedItem",
    "CaseAgg",
    "ItemRightRule",
    "align_by_subject_key",
    "case_aggs",
    "item_right",
    "outcome_digest",
    "side_digest",
]

AlignKey = tuple[str, str, str]
"""(case_id, specialist, subject_key)."""
ItemRightRule = Literal["majority", "all"]
Repeats = tuple[EvalItemResult | None, ...]
"""One entry per repeat (index = repeat - 1); None when that repeat has no item for the key."""


def outcome_digest(f: Finding) -> str:
    """sha256 over canonical JSON of (type, severity, sorted (field, value, unit, status)).
    Evidence ids, finding_id, statement, payload and confidence never enter, so two runs with the
    same outcome match. Same algorithm as the harness's `amber.eval.digest` (seam test)."""
    body: dict[str, Any] = {
        "type": f.type,
        "severity": f.severity,
        "values": sorted(
            (
                {"field": v.field, "value": v.value, "unit": v.unit, "status": v.status}
                for v in f.values
            ),
            key=lambda d: (d["field"], json.dumps(d["value"], sort_keys=True, default=str)),
        ),
    }
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
    return "sha256:" + hashlib.sha256(raw.encode()).hexdigest()


def item_right(repeats: Sequence[EvalItemResult | None], rule: ItemRightRule) -> bool:
    """`majority`: right in more than half the repeats; `all`: right in every repeat. A repeat
    without the item, or with `correct` None, is not right."""
    if not repeats:
        return False
    right = sum(1 for r in repeats if r is not None and r.correct is True)
    return right == len(repeats) if rule == "all" else right * 2 > len(repeats)


def emitted(item: EvalItemResult | None) -> bool:
    return item is not None and item.finding_type is not None


def side_digest(repeats: Sequence[EvalItemResult | None]) -> str | None:
    """The digest a majority of repeats emitted; None when no digest holds a majority."""
    counts = Counter(r.outcome_digest for r in repeats if emitted(r) and r and r.outcome_digest)
    for digest, n in counts.most_common(1):
        if n * 2 > len(repeats):
            return digest
    return None


@dataclass(frozen=True)
class CaseAgg:
    """One case's repeats in one run, collapsed (`items`: subject_key -> per-repeat item)."""

    case_id: str
    specialist: str
    answerable: bool
    runs: tuple[EvalCaseResult, ...]
    items: Mapping[str, Repeats]


@dataclass(frozen=True)
class AlignedItem:
    key: AlignKey
    answerable: bool
    base: Repeats
    cand: Repeats

    @property
    def kind(self) -> Literal["both", "omission", "extra", "neither"]:
        b, c = any(emitted(i) for i in self.base), any(emitted(i) for i in self.cand)
        if b and c:
            return "both"
        if b:
            return "omission"
        return "extra" if c else "neither"


def case_aggs(cases: Sequence[EvalCaseResult]) -> dict[tuple[str, str], CaseAgg]:
    """Group one run's results per (case_id, specialist), repeats in order. Two items with the
    same subject_key in one result are refused (the key would be ambiguous)."""
    groups: dict[tuple[str, str], list[EvalCaseResult]] = {}
    for c in cases:
        groups.setdefault((c.case_id, c.specialist), []).append(c)
    out: dict[tuple[str, str], CaseAgg] = {}
    for key in sorted(groups):
        runs = tuple(sorted(groups[key], key=lambda c: c.repeat))
        per_key: dict[str, list[EvalItemResult | None]] = {}
        for idx, run in enumerate(runs):
            seen: set[str] = set()
            for item in run.items:
                if item.subject_key in seen:
                    raise ValueError(
                        f"case {run.case_id} repeat {run.repeat} has two items for one subject_key"
                    )
                seen.add(item.subject_key)
                per_key.setdefault(item.subject_key, [None] * len(runs))[idx] = item
        out[key] = CaseAgg(
            case_id=key[0],
            specialist=key[1],
            answerable=runs[0].case_answerable,
            runs=runs,
            items={sk: tuple(v) for sk, v in sorted(per_key.items())},
        )
    return out


def align_by_subject_key(
    base: Sequence[EvalCaseResult], cand: Sequence[EvalCaseResult]
) -> dict[AlignKey, AlignedItem]:
    """Every (case, specialist, subject_key) seen in either run, with both sides' repeats."""
    b_aggs, c_aggs = case_aggs(base), case_aggs(cand)
    out: dict[AlignKey, AlignedItem] = {}
    for ck in sorted(set(b_aggs) | set(c_aggs)):
        b, c = b_aggs.get(ck), c_aggs.get(ck)
        b_items: Mapping[str, Repeats] = b.items if b else {}
        c_items: Mapping[str, Repeats] = c.items if c else {}
        b_len = len(b.runs) if b else 0
        c_len = len(c.runs) if c else 0
        either = b if b is not None else c
        assert either is not None
        for sk in sorted(set(b_items) | set(c_items)):
            out[(ck[0], ck[1], sk)] = AlignedItem(
                key=(ck[0], ck[1], sk),
                answerable=either.answerable,
                base=b_items.get(sk, (None,) * b_len),
                cand=c_items.get(sk, (None,) * c_len),
            )
    return out
