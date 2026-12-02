"""`read_fields.yaml` covers every registry path and check-kind predicate (DOC3-RC §P.5)."""

from __future__ import annotations

import re

from amber.specialists.reviewer.config import ReviewerConfig
from amber.specialists.reviewer.domain.paths import type_matches

CFG = ReviewerConfig.load()
_HEADER = {"confidence_kind", "finding_id"}


def _covered(specialist: str, type_pattern: str, path: str) -> bool:
    producer = CFG.read_fields.specialists.get(specialist)  # pyright: ignore[reportArgumentType, reportCallIssue]
    if producer is None:
        return False
    rows = [
        f for t, f in producer.types.items() if type_matches(t, type_pattern) or t == type_pattern
    ]
    if not rows:
        return False
    if path in _HEADER:
        return True
    m = re.fullmatch(r"values\[field=(\w+)\]\.value", path)
    if m:
        return all(m[1] in r.values for r in rows)
    if path.startswith("payload."):
        key = re.split(r"[.\[]", path.removeprefix("payload."))[0]
        return all(key in r.payload for r in rows)
    return False


def test_read_fields_cover_registry() -> None:
    missing: list[str] = []
    for row in CFG.registry.rows:
        for side in [row.side_a, *row.sides_b]:
            paths = [side.value_path, *side.align_paths, *side.basis.values()]
            paths += [side.ref_path] if side.ref_path else []
            paths += [side.filter.path] if side.filter else []
            paths += [side.each] if side.each else []
            for type_ in side.types:
                for p in paths:
                    if p.startswith("@."):
                        continue
                    if not _covered(side.specialist_id, type_, p):
                        missing.append(f"{row.key} {side.specialist_id}/{type_}: {p}")
        if row.skip_when is not None:
            for p in row.skip_when.align_paths:
                if not _covered(row.skip_when.specialist_id, row.skip_when.type, p):
                    missing.append(f"{row.key} skip_when: {p}")
    assert not missing, missing


def test_read_fields_cover_check_kind_predicates() -> None:
    missing = [
        f"{r.specialist_id}/{r.type}: {r.predicate.path}"
        for r in CFG.check_kind_defaults.rows
        if r.predicate is not None
        and r.specialist_id != "*"
        and not _covered(r.specialist_id, r.type, r.predicate.path)
    ]
    assert not missing, missing


def test_prefixes_and_bare_types_are_unambiguous() -> None:
    prefixes = [p.prefix for p in CFG.read_fields.specialists.values()]
    assert len(prefixes) == len(set(prefixes))
    seen: dict[str, str] = {}
    for spec, producer in CFG.read_fields.specialists.items():
        for t in producer.types:
            assert t not in seen, f"{t} listed by {seen.get(t)} and {spec}"
            seen[t] = spec
