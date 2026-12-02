"""Path language of the consistency registry and the check-kind predicates (§P.3.2 `paths.resolve`).

`payload.a.b` walks keys; `[*]` fans out over a list; `[k=v]` keeps the list elements whose key `k`
equals `v` (`values[field=company_id].value`); a top-level name reads a view field
(`confidence_kind`, `finding_id`). `@.x` is relative to an element (`resolve_in`). Absent -> [],
never raises. A list reached at the end of a path is flattened one level.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, cast

from pydantic import BaseModel

__all__ = ["resolve", "resolve_in", "type_matches"]

_SEGMENT = re.compile(r"^(?P<key>[A-Za-z_][A-Za-z0-9_]*)?(?:\[(?P<sel>[^\]]*)\])?$")


def _as_data(node: Any) -> Any:
    if isinstance(node, BaseModel):
        return node.model_dump(mode="json")
    return node


def _step(nodes: list[Any], segment: str) -> list[Any]:
    match = _SEGMENT.match(segment)
    if match is None:
        return []
    key, sel = match["key"], match["sel"]
    out: list[Any] = []
    for raw in nodes:
        node = _as_data(raw)
        if key is not None:
            if not isinstance(node, Mapping):
                continue
            mapping = cast("Mapping[str, Any]", node)
            if key not in mapping:
                continue
            node = _as_data(mapping[key])
        if sel is None:
            out.append(node)
            continue
        if not isinstance(node, list):
            continue
        items = [_as_data(i) for i in cast("list[Any]", node)]
        if sel == "*":
            out.extend(items)
            continue
        name, _, wanted = sel.partition("=")
        for i in items:
            if isinstance(i, Mapping) and str(cast("Mapping[str, Any]", i).get(name)) == wanted:
                out.append(i)
    return out


def _flatten(nodes: Sequence[Any]) -> list[Any]:
    out: list[Any] = []
    for n in nodes:
        if isinstance(n, list):
            out.extend(cast("list[Any]", n))
        elif n is not None:
            out.append(n)
    return out


def resolve_in(root: Any, path: str) -> list[Any]:
    """Resolve `path` from `root` (a model, a mapping or an element)."""
    segments = path.removeprefix("@.").split(".") if path else []
    nodes: list[Any] = [root]
    for segment in segments:
        nodes = _step(nodes, segment)
        if not nodes:
            return []
    return _flatten(nodes)


def resolve(view: Any, path: str) -> list[Any]:
    """`paths.resolve(view, path)` over a TargetView (or any model or mapping)."""
    return resolve_in(view, path)


def type_matches(pattern: str, type_: str) -> bool:
    """`*` matches every type; `verdict_*` is a prefix; anything else is exact."""
    if pattern == "*":
        return True
    if pattern.endswith("*"):
        return type_.startswith(pattern[:-1])
    return pattern == type_
