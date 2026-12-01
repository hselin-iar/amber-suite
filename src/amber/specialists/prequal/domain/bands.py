"""Compare numeric policy values with a configured absolute or relative margin."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from amber.core.contract.tasks.prequal import Operator


@dataclass(frozen=True)
class BandCfg:
    kind: Literal["absolute", "relative"]
    width: Decimal


def band_for(
    observed: Decimal,
    threshold: Decimal,
    operator: Operator,
    band: BandCfg,
) -> Literal["in", "borderline", "out"]:
    if band.width < 0:
        raise ValueError("Policy band width cannot be negative")
    if operator == "<=":
        difference = observed - threshold
    elif operator == ">=":
        difference = threshold - observed
    elif operator == "==":
        difference = abs(observed - threshold)
    else:
        raise ValueError(f"Operator {operator} does not support numeric bands")
    if difference <= 0:
        return "in"
    margin = abs(threshold) * band.width if band.kind == "relative" else band.width
    return "borderline" if difference <= margin else "out"
