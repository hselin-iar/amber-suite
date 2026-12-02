"""Side extractors and pairing for one registry row (§P.3.3): path expressions only, no producer
imports — pure. A missing value on either side is no pair (a `checks_run` skip), never a flag."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from amber.specialists.reviewer.consistency.registry import ConsistencyRow, Side
from amber.specialists.reviewer.domain.paths import resolve, resolve_in, type_matches
from amber.specialists.reviewer.models import Extracted, TargetView

__all__ = ["PairPlan", "SideRead", "pair_row", "read_side"]


@dataclass(frozen=True)
class SideRead:
    view: TargetView
    extracted: Extracted
    align_key: tuple[str, ...] | None
    refs: frozenset[str]


@dataclass
class PairPlan:
    pairs: list[tuple[SideRead, SideRead]] = field(default_factory=lambda: [])
    skips: list[str] = field(default_factory=lambda: [])


def _read(view: TargetView, element: Any, path: str) -> list[Any]:
    return resolve_in(element, path) if path.startswith("@.") else resolve(view, path)


def _key(view: TargetView, element: Any, paths: Sequence[str]) -> tuple[str, ...] | None:
    out: list[str] = []
    for p in paths:
        found = _read(view, element, p)
        if not found:
            return None
        out.append(str(found[0]))
    return tuple(out)


def read_side(
    row: ConsistencyRow, side: Side, view: TargetView, settings: Mapping[str, Any]
) -> list[SideRead]:
    """One SideRead per element (`each`) or per finding; [] when the value is absent."""
    if side.filter is not None:
        allowed = {str(v) for v in settings.get(side.filter.in_setting, [])}
        if not {str(v) for v in resolve(view, side.filter.path)} & allowed:
            return []
    elements: list[Any] = resolve(view, side.each) if side.each else [None]
    reads: list[SideRead] = []
    for element in elements:
        values = _read(view, element, side.value_path)
        if not values:
            continue
        basis = {name: _read(view, element, p) for name, p in side.basis.items()}
        refs = (
            frozenset(str(r) for r in _read(view, element, side.ref_path))
            if side.ref_path
            else frozenset[str]()
        )
        reads.append(
            SideRead(
                view=view,
                extracted=Extracted(
                    finding_id=view.finding_id,
                    field=row.field_key,
                    values=values,
                    unit=row.unit,
                    basis=basis,
                ),
                align_key=_key(view, element, side.align_paths) if side.align_paths else None,
                refs=refs,
            )
        )
    return reads


def _aligned(row: ConsistencyRow, a: SideRead, b: SideRead) -> bool:
    if row.align == "subject":
        return True
    if row.align == "same_key":
        return a.align_key is not None and a.align_key == b.align_key
    return a.extracted.finding_id in b.refs or b.extracted.finding_id in a.refs


def _skipped(row: ConsistencyRow, a: SideRead, views: Sequence[TargetView]) -> bool:
    rule = row.skip_when
    if rule is None or a.align_key is None:
        return False
    return any(
        v.specialist_id == rule.specialist_id
        and type_matches(rule.type, v.type)
        and _key(v, None, rule.align_paths) == a.align_key
        for v in views
    )


def pair_row(
    row: ConsistencyRow, views: Sequence[TargetView], settings: Mapping[str, Any]
) -> PairPlan:
    plan = PairPlan()
    a_reads = [
        r
        for v in views
        if row.side_a.matches(v.specialist_id, v.type)
        for r in read_side(row, row.side_a, v, settings)
    ]
    b_reads = [
        r
        for side in row.sides_b
        for v in views
        if side.matches(v.specialist_id, v.type)
        for r in read_side(row, side, v, settings)
    ]
    a_seen = any(row.side_a.matches(v.specialist_id, v.type) for v in views)
    b_seen = any(s.matches(v.specialist_id, v.type) for s in row.sides_b for v in views)
    if a_seen and b_seen and (not a_reads or not b_reads):
        plan.skips.append(f"{row.key}:missing_value")
    for a in a_reads:
        if _skipped(row, a, views):
            plan.skips.append(f"{row.key}:skip_when:{a.extracted.finding_id}")
            continue
        for b in b_reads:
            if a.extracted.finding_id != b.extracted.finding_id and _aligned(row, a, b):
                plan.pairs.append((a, b))
    if a_reads and b_reads and not plan.pairs:
        plan.skips.append(f"{row.key}:not_aligned")
    return plan
