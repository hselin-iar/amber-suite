"""`severity_for` (§P.3.2; §S.4 code map from `severity.map` in the rule pack) — pure.

The map is keyed by reviewer finding type; the column is the target's severity (multi-target kinds
pass the maximum target severity, `max_severity`). The verdict is already encoded in the type.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from amber.core.contract.base import Severity

__all__ = ["max_severity", "severity_for"]

_RANK: dict[Severity, int] = {"info": 0, "review": 1, "blocking": 2}


def max_severity(severities: Iterable[Severity]) -> Severity:
    worst: Severity = "info"
    for s in severities:
        if _RANK[s] > _RANK[worst]:
            worst = s
    return worst


def severity_for(
    type_: str, target_severity: Severity, smap: Mapping[str, Mapping[Severity, Severity]]
) -> Severity:
    row = smap.get(type_)
    if row is None:
        raise KeyError(f"severity.map has no row for {type_!r}")
    return row[target_severity]
