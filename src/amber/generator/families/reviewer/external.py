"""External sanity sets (DOC3-reviewer_challenger §P.10 `external.py`): a loader, no generation.

ContractNLI (100, CC BY 4.0), VitaminC (50, CC BY-SA) and TabFact (50, MIT) are reported once per
configuration and never used to tune. This module never downloads: the operator fetches each set
(its row in `config/sources.yaml` and `config/licences.yaml` belongs to sub-PR 10d) and passes the
local JSONL path. A seeded sample of the configured size is drawn per dataset.

Accepted JSONL rows (one object per line):
- contractnli: `{"id", "hypothesis", "premise", "label"}`, label Entailment / Contradiction /
  NotMentioned.
- vitaminc: `{"unique_id", "claim", "evidence", "label"}`, label SUPPORTS / REFUTES /
  NOT ENOUGH INFO.
- tabfact: `{"id", "statement", "table_text", "label"}`, label 1 (entailed) / 0 (refuted).
Labels map to the reviewer's verdicts `supported` / `not_supported` / `cannot_assess`.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal, cast, get_args

from amber.core.contract.base import StrictModel
from amber.generator.seed import rng

__all__ = [
    "SAMPLE_SIZES",
    "ExternalDataset",
    "ExternalFormatError",
    "ExternalItem",
    "load_external",
    "sample_external",
]

ExternalDataset = Literal["contractnli", "vitaminc", "tabfact"]
ExternalLabel = Literal["supported", "not_supported", "cannot_assess"]
SAMPLE_SIZES: dict[str, int] = {"contractnli": 100, "vitaminc": 50, "tabfact": 50}
"""Items sampled per dataset (§P.10 table: external sanity 200)."""

_FIELDS: dict[str, tuple[str, str, str]] = {
    "contractnli": ("id", "hypothesis", "premise"),
    "vitaminc": ("unique_id", "claim", "evidence"),
    "tabfact": ("id", "statement", "table_text"),
}
_LABELS: dict[str, dict[str, ExternalLabel]] = {
    "contractnli": {
        "Entailment": "supported",
        "Contradiction": "not_supported",
        "NotMentioned": "cannot_assess",
    },
    "vitaminc": {
        "SUPPORTS": "supported",
        "REFUTES": "not_supported",
        "NOT ENOUGH INFO": "cannot_assess",
    },
    "tabfact": {"1": "supported", "0": "not_supported"},
}


class ExternalFormatError(ValueError):
    pass


class ExternalItem(StrictModel):
    dataset: ExternalDataset
    item_id: str
    claim: str
    evidence: str
    label: ExternalLabel

    @property
    def key(self) -> str:
        """`<dataset>:<item_id>`, the id `score_external_sanity_accuracy` groups by."""
        return f"{self.dataset}:{self.item_id}"


def _item(dataset: str, raw: dict[str, Any], line_no: int) -> ExternalItem:
    id_f, claim_f, ev_f = _FIELDS[dataset]
    missing = [f for f in (id_f, claim_f, ev_f, "label") if f not in raw]
    if missing:
        raise ExternalFormatError(f"{dataset} line {line_no}: missing {missing}")
    label = _LABELS[dataset].get(str(raw["label"]))
    if label is None:
        raise ExternalFormatError(f"{dataset} line {line_no}: unknown label {raw['label']!r}")
    return ExternalItem(
        dataset=cast(ExternalDataset, dataset),
        item_id=str(raw[id_f]),
        claim=str(raw[claim_f]),
        evidence=str(raw[ev_f]),
        label=label,
    )


def load_external(dataset: str, path: Path) -> list[ExternalItem]:
    """Every row of a local JSONL file, in file order; refuses unknown datasets and bad rows."""
    if dataset not in get_args(ExternalDataset):
        raise ExternalFormatError(f"unknown external dataset {dataset!r}")
    items: list[ExternalItem] = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ExternalFormatError(f"{dataset} line {n}: not JSON ({exc.msg})") from None
        if not isinstance(raw, dict):
            raise ExternalFormatError(f"{dataset} line {n}: not an object")
        items.append(_item(dataset, cast("dict[str, Any]", raw), n))
    ids = [i.item_id for i in items]
    if len(ids) != len(set(ids)):
        raise ExternalFormatError(f"{dataset}: duplicate item ids")
    return items


def sample_external(
    items: Sequence[ExternalItem], seed: int, n: int | None = None
) -> list[ExternalItem]:
    """A seeded sample (default size per dataset); independent of the file's row order."""
    datasets = {i.dataset for i in items}
    if len(datasets) > 1:
        raise ExternalFormatError("sample one dataset at a time")
    if not items:
        return []
    dataset = next(iter(datasets))
    size = SAMPLE_SIZES[dataset] if n is None else n
    pool = sorted(items, key=lambda i: i.item_id)
    if size >= len(pool):
        return pool
    return sorted(
        rng(seed, "reviewer", "external", dataset).sample(pool, size), key=lambda i: i.item_id
    )
