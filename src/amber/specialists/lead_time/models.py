"""Pure inputs and outputs used by the lead-time calculations."""

from dataclasses import dataclass
from typing import Literal

from amber.core.contract.tasks.lead_time import ConversionLine, PoolMethod, Quantiles, StageCode


@dataclass(frozen=True)
class ClockContext:
    approval_p50: int
    approval_p80: int
    approval_source: str
    release_days: int | None
    witness_fat_days: int | None
    shipping_p50: int
    shipping_p80: int
    shipping_source: str
    customs_included: bool
    acceptance_days: int | None


@dataclass(frozen=True)
class NormalizedRange:
    ref: str
    low_days: int
    high_days: int
    lines: tuple[ConversionLine, ...]
    assumed_rules: frozenset[str]
    bridge_impossible: StageCode | Literal["PRE_PO"] | None


@dataclass(frozen=True)
class PoolResult:
    linear_pool: Quantiles
    quantile_average: Quantiles
    released: PoolMethod
    n_components: int
    total_weight: float
