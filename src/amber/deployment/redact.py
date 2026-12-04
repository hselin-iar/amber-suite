"""PD-18 hybrid redaction (DOC3-private_deployment §P.3.2 step 9, §P.3.3).

`apply(payload, table, profile_kind=...)` runs in `hybrid` only: `private` sends nothing
outside and `cloud` has no redaction table, so both are refused; an unsigned placeholder table
is refused too, so nothing passes as redacted before the table is signed. A rule's `field_path`
matches the dotted path of a mapping key (list items share their parent's path), exactly or
under a `prefix.*` rule. `mask` replaces the value with `MASK_TOKEN`; `drop` removes the key.
The input is never mutated. `redaction_map_hash` hashes the sorted `{path, action}` pairs
applied, never a value.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from amber.core.contract.tasks.deployment import ProfileKind
from amber.deployment.config import (
    HybridRedactionTable,
    RedactionRule,
    config_hash,
    is_placeholder,
)

MASK_TOKEN = "[REDACTED]"


class RedactionRefused(ValueError):
    """Redaction asked for in a profile other than hybrid."""


@dataclass(frozen=True)
class RedactionResult:
    payload: Any
    redaction_map_hash: str
    fields_masked: int
    """Values masked plus keys dropped."""


def _rule_for(path: str, rules: Sequence[RedactionRule]) -> RedactionRule | None:
    exact = [r for r in rules if r.field_path == path]
    if exact:
        return exact[0]
    subtree = [
        r for r in rules if r.field_path.endswith(".*") and path.startswith(r.field_path[:-1])
    ]
    return max(subtree, key=lambda r: len(r.field_path)) if subtree else None


def apply(
    payload: Any, table: HybridRedactionTable, *, profile_kind: ProfileKind
) -> RedactionResult:
    if profile_kind != "hybrid":
        raise RedactionRefused(f"redaction runs in hybrid only, not {profile_kind}")
    if is_placeholder(table.basis):
        raise RedactionRefused("the hybrid redaction table is an unsigned placeholder")
    applied: set[tuple[str, str]] = set()
    count = 0

    def walk(obj: Any, prefix: str) -> Any:
        nonlocal count
        if isinstance(obj, Mapping):
            out: dict[Any, Any] = {}
            for key, value in cast("Mapping[Any, Any]", obj).items():
                path = f"{prefix}.{key}" if prefix else str(key)
                rule = _rule_for(path, table.rules)
                if rule is None:
                    out[key] = walk(value, path)
                    continue
                applied.add((path, rule.action))
                count += 1
                if rule.action == "mask":
                    out[key] = MASK_TOKEN
            return out
        if isinstance(obj, (list, tuple)):
            return [walk(item, prefix) for item in cast("Sequence[Any]", obj)]
        return obj

    redacted = walk(payload, "")
    pairs = [{"path": p, "action": a} for p, a in sorted(applied)]
    return RedactionResult(
        payload=redacted, redaction_map_hash=config_hash(pairs), fields_masked=count
    )
