"""Pure inputs and outputs used by the lead-time calculations."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from amber.core.contract import ClockStart, DocumentId, EvidenceId
from amber.core.contract.tasks.lead_time import (
    Construction,
    ConversionLine,
    DriverLine,
    EquipmentSubclass,
    EstimateMethod,
    IntervalMethod,
    LeadTimeItem,
    MilestonePair,
    Origin,
    PoolMethod,
    Quantiles,
    QuoteDayType,
    QuoteUnit,
    RowRejectReason,
    RubricInputs,
    Stage,
    StageCode,
    Testing,
)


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


@dataclass(frozen=True)
class ClassKey:
    subclass: EquipmentSubclass
    size_band: str
    construction: Construction
    origin: Origin
    testing: Testing

    def __str__(self) -> str:
        return f"{self.subclass}|{self.size_band}|{self.construction}|{self.origin}|{self.testing}"


@dataclass(frozen=True)
class QuoteRecord:
    quote_id: str
    document_id: DocumentId
    scope_id: str
    company_id: str | None
    evidence_ids: Mapping[Literal["figure", "validity", "quantity", "clock", "terms"], EvidenceId]
    lead_time_value: Decimal
    lead_time_unit: QuoteUnit
    day_type: QuoteDayType
    clock_phrase_quote: str | None
    end_phrase_quote: str | None
    incoterm: str | None
    clock_start_event: ClockStart
    clock_end_event: ClockStart
    quote_date: date | None
    valid_until: date | None
    quantity: int | None
    terms_notes: tuple[str, ...]
    deposit_required: bool | None
    expedite_quoted: bool | None
    supersedes: str | None
    tier: Literal["T1_QUOTE", "T2_MAKER_ESTIMATE"]
    origin: Literal["document", "bid_claim", "maker_claim"]


@dataclass(frozen=True)
class ExpertEstimate:
    expert_id: str
    decided_by: str
    role: str
    recorded_at: datetime
    class_key: str
    milestone_pair: MilestonePair
    p10_weeks: Decimal
    p50_weeks: Decimal
    p90_weeks: Decimal
    rationale: str
    decision_ref: str


@dataclass(frozen=True)
class ItemContext:
    item: LeadTimeItem
    class_key: ClassKey
    pair: MilestonePair
    clock: ClockContext
    start_date_assumed: date | None
    needed_by_date: date | None
    above_top_band: bool
    today: date
    origin_effective: Origin
    origin_derived: bool
    ship_to_country: str


@dataclass(frozen=True)
class EstimateDraft:
    item_id: str
    scenario_quote_id: str | None
    quantiles: Quantiles
    method: EstimateMethod
    interval_method: IntervalMethod
    pool: PoolResult | None
    b0_days: int | None
    b0c_days: int | None
    stages: tuple[Stage, ...]
    drivers: tuple[DriverLine, ...]
    rubric: RubricInputs
    band: Literal["low", "medium", "high"]
    calibrated: bool
    calibration_reason: str
    n_comparable: int
    rows_used: tuple[str, ...]
    rows_excluded: tuple[tuple[str, RowRejectReason], ...]
    quotes_used: tuple[str, ...]
    experts_used: tuple[str, ...]
    as_of: date
    trace: Mapping[str, str]
