"""Compare only the conditions stated by the requirement."""

from dataclasses import dataclass
from typing import Literal

from amber.core.contract.tasks.product_discovery import PdCondition


@dataclass(frozen=True)
class ConditionMatch:
    verdict: Literal["MATCH", "CONFLICT", "UNSTATED"]
    keys: tuple[str, ...] = ()


def compare(required: PdCondition, offered: PdCondition) -> ConditionMatch:
    spec, observed = required.model_dump(exclude_none=True), offered.model_dump(exclude_none=True)
    conflicts = tuple(key for key in spec if key in observed and observed[key] != spec[key])
    if conflicts:
        return ConditionMatch("CONFLICT", conflicts)
    missing = tuple(key for key in spec if key not in observed)
    return ConditionMatch("UNSTATED", missing) if missing else ConditionMatch("MATCH")
