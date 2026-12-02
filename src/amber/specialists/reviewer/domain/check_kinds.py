"""`derive_check_kinds` and `applicable` (§P.3.2) — pure."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, cast

from pydantic import ConfigDict, Field

from amber.core.contract.base import StrictModel
from amber.core.contract.tasks.reviewer import ReviewCheckKind
from amber.specialists.reviewer.domain.paths import resolve, type_matches
from amber.specialists.reviewer.models import TargetView

__all__ = ["CheckKindDefaults", "DefaultRow", "Predicate", "applicable", "derive_check_kinds"]


class Predicate(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    path: str
    op: Literal["eq", "ne", "in", "not_in"]
    value: Any

    def holds(self, t: TargetView) -> bool:
        found = resolve(t, self.path)
        if self.op == "eq":
            return any(v == self.value for v in found)
        if self.op == "ne":
            return bool(found) and all(v != self.value for v in found)
        raw: Any = self.value
        wanted: list[Any] = list(cast("list[Any]", raw)) if isinstance(raw, list) else [raw]
        hit = any(v in wanted for v in found)
        return hit if self.op == "in" else bool(found) and not hit


class DefaultRow(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    specialist_id: str
    type: str
    predicate: Predicate | None = None
    kinds: list[ReviewCheckKind]
    basis: str = Field(min_length=1)

    def matches(self, t: TargetView) -> bool:
        if self.specialist_id != "*" and t.specialist_id != self.specialist_id:
            return False
        if not type_matches(self.type, t.type):
            return False
        return self.predicate is None or self.predicate.holds(t)


class CheckKindDefaults(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: str
    basis: str = Field(min_length=1)
    rows: list[DefaultRow]

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> CheckKindDefaults:
        return cls.model_validate(dict(data))


def derive_check_kinds(t: TargetView, defaults: CheckKindDefaults) -> list[ReviewCheckKind]:
    """First matching row; [] when none matches (not triggered, §S.4)."""
    for row in defaults.rows:
        if row.matches(t):
            return list(row.kinds)
    return []


def applicable(
    kind: ReviewCheckKind,
    t: TargetView,
    *,
    memo_lines: bool,
    scope_owner_known: bool,
) -> tuple[bool, str]:
    """(False, reason) gives a `checks_run` skip entry (§P.3.2, E9)."""
    if kind == "memo_line" and not memo_lines:
        return False, "no_memo_lines"
    if kind == "scope_creep" and not scope_owner_known:
        return False, "owner_unknown"
    if (
        kind == "source_support"
        and t.evidence
        and all(e.side == "computed" or e.tier == "computed" for e in t.evidence)
    ):
        return False, "computed_evidence"
    return True, ""
