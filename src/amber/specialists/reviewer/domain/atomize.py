"""`atomize_claim` (§P.3.2): typed values -> <= N short sentences for the checker (RC-20) — pure."""

from __future__ import annotations

import string
from collections.abc import Mapping
from typing import Any

from pydantic import ConfigDict, Field

from amber.core.contract.base import StrictModel
from amber.specialists.reviewer.domain.paths import type_matches
from amber.specialists.reviewer.models import TargetView

__all__ = ["AtomizeTemplates", "atomize_claim"]


class AtomizeTemplates(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: str
    basis: str = Field(min_length=1)
    templates: dict[str, dict[str, list[str]]]

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> AtomizeTemplates:
        return cls.model_validate(dict(data))

    def for_target(self, t: TargetView) -> list[str] | None:
        by_type = self.templates.get(t.specialist_id or "")
        if by_type is None:
            return None
        for pattern, rows in by_type.items():
            if type_matches(pattern, t.type):
                return rows
        return None


def _fields(template: str) -> list[str]:
    return [f for _, f, _, _ in string.Formatter().parse(template) if f]


def atomize_claim(t: TargetView, tmpl: AtomizeTemplates, *, max_sentences: int) -> list[str] | None:
    """None: no template, table-only evidence, or nothing renders (RC-20 skip)."""
    rows = tmpl.for_target(t)
    if not rows:
        return None
    if t.evidence and all(e.locator is not None and e.locator.table_id for e in t.evidence):
        return None
    values = {v.field: v.value for v in t.values if v.value is not None}
    out = [
        row.format(**{f: values[f] for f in _fields(row)})
        for row in rows
        if all(f in values for f in _fields(row))
    ]
    return out[:max_sentences] or None
