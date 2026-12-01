"""Internal frozen dataclasses and rule-effect types for bid_leveling (DOC3 §P.3.1)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from amber.core.contract import (
    BidClockPhrase,
    ClockStart,
    Severity,
)
from amber.core.contract.tasks.bid_leveling import (
    ArithVariant,
    BenchmarkKind,
    BidderState,
    BidLineKind,
    Bucket,
    ClockEnd,
    CommercialCode,
    DocIntake,
    ExposureBasis,
    HoldReason,
    IntakeProblem,
    MappingStatus,
    PlugBasis,
    Polarity,
    RequiredBy,
    ScreenId,
    TaxonomyCode,
    TaxonomyStatus,
    TermFields,
    ValidityDayBasis,
    YearMonth,
)

__all__ = [
    "AdjustmentRec",
    "ArithResult",
    "BaselineLineRec",
    "BidLineRec",
    "BidTermRec",
    "BidderBundle",
    "ClauseRec",
    "CommercialRiskRec",
    "CoreState",
    "DeliveryClaimRec",
    "ExposureBand",
    "HeldFlags",
    "LeveledRangeRec",
    "LineMappingRec",
    "MonthlyPoint",
    "MonthlySeries",
    "PairVerdict",
    "ParsedAmount",
    "PostCoreState",
    "PpiSnapshot",
    "PreCoreState",
    "RangeBuckets",
    "RuleCheck",
    "RuleEffect",
    "ScreenOut",
    "SeriesChoice",
    "ValidityRec",
]


@dataclass(frozen=True)
class ParsedAmount:
    amount: Decimal
    currency: str
    raw: str


@dataclass(frozen=True)
class ArithResult:
    ok: bool
    difference: Decimal | None
    tolerance: Decimal | None
    variant: ArithVariant | None


@dataclass(frozen=True)
class BaselineLineRec:
    line_id: str
    baseline_id: str
    text: str
    spec_ref: str
    taxonomy_family: TaxonomyCode | None = None
    quantity: Decimal | None = None
    unit: str | None = None
    required_by: RequiredBy = "spec"
    superseded_by: str | None = None
    item_ids: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class BidLineRec:
    bid_line_id: str
    bidder_id: str
    kind: BidLineKind
    amount: Decimal
    currency: str
    quantity: Decimal | None = None
    unit: str | None = None
    baseline_line_id: str | None = None
    evidence_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class ClauseRec:
    clause_id: str
    document_id: str
    locator: Mapping[str, Any]
    text_hash: str
    atomizer_version: str
    text: str = ""


@dataclass(frozen=True)
class BidTermRec:
    term_id: str
    bidder_id: str
    taxonomy_code: TaxonomyCode | None
    taxonomy_status: TaxonomyStatus
    clause_ids: tuple[str, ...]
    polarity: Polarity
    fields: TermFields
    agreement: Decimal
    evidence_ids: tuple[str, ...] = ()
    category_tag: str | None = None


@dataclass(frozen=True)
class DeliveryClaimRec:
    claim_id: str
    bidder_id: str
    item_id: str
    quantity: int
    weeks_low: Decimal
    weeks_high: Decimal
    clock_phrase: BidClockPhrase
    clock_start: ClockStart
    clock_end: ClockEnd
    firmness: Literal["firm", "estimate", "subject_to_confirmation"]
    quote_date: date | None
    valid_until: date | None
    delivery_evidence_id: str
    clock_phrase_evidence_id: str
    evidence_ids: tuple[str, ...] = ()
    company_id: str | None = None


@dataclass(frozen=True)
class LineMappingRec:
    baseline_line_id: str
    bidder_id: str
    status: MappingStatus
    bid_line_ids: tuple[str, ...] = ()
    term_ids: tuple[str, ...] = ()
    sweep_log_ref: str | None = None
    included_qty: Decimal | None = None
    required_qty: Decimal | None = None
    qty_unit: str | None = None
    agreement: Decimal = Decimal("1.0")


@dataclass(frozen=True)
class AdjustmentRec:
    adj_id: str
    bidder_id: str
    baseline_line_id: str
    bucket: Bucket
    low: Decimal | None
    high: Decimal | None
    plug_basis: PlugBasis | None
    basis_evidence_ids: tuple[str, ...]
    decision_ref: str | None = None
    adds_scope: bool = True
    plug_band_low_pct: Decimal | None = None
    plug_band_high_pct: Decimal | None = None
    computation_id: str = ""


@dataclass(frozen=True)
class RangeBuckets:
    stated: Decimal
    est_low: Decimal
    est_high: Decimal
    unpriced_count: int


@dataclass(frozen=True)
class LeveledRangeRec:
    bidder_id: str
    base: Decimal
    stated_sum: Decimal
    est_low: Decimal
    est_high: Decimal
    unpriced_count: int
    low: Decimal
    high: Decimal
    open: bool
    computation_id: str
    currency: str = "USD"


@dataclass(frozen=True)
class SeriesChoice:
    tier: Literal[1, 2, 3]
    series_ids: tuple[str, ...]
    weights: tuple[Decimal, ...]
    basis: ExposureBasis
    proxy: bool
    alias_ref: str | None
    suspect: bool
    reason: str | None = None


@dataclass(frozen=True)
class MonthlyPoint:
    month: YearMonth
    value: Decimal
    preliminary: bool = False


@dataclass(frozen=True)
class MonthlySeries:
    series_id: str
    points: tuple[MonthlyPoint, ...]
    title: str = ""
    base_period: str = ""
    seasonal: str = "NSA"
    successor_series_id: str | None = None


@dataclass(frozen=True)
class PpiSnapshot:
    snapshot_id: str
    as_of: date
    series: Mapping[str, MonthlySeries]
    content_hash: str


@dataclass(frozen=True)
class ExposureBand:
    low: Decimal | None
    trend: Decimal | None
    high: Decimal | None
    basis: ExposureBasis
    horizon_months: int | None
    preliminary: bool
    suspect: bool
    snapshot_id: str | None
    proxy: bool = False
    proxy_basket: tuple[dict[str, Any], ...] = ()
    missing_field: str | None = None


@dataclass(frozen=True)
class CommercialRiskRec:
    bidder_id: str
    c_code: CommercialCode
    severity: Severity
    severity_basis: str
    term_ids: tuple[str, ...]
    fields: TermFields
    exposure: ExposureBand | None = None
    computation_id: str | None = None


@dataclass(frozen=True)
class ValidityRec:
    bidder_id: str
    valid_until: date | None
    validity_days: int | None
    basis: ValidityDayBasis
    days_remaining_at_as_of: int | None
    days_remaining_at_award: int | None
    expired_at_award: bool
    warn: bool
    ambiguous_basis: bool = False
    as_of: date | None = None
    expected_award_date: date | None = None


@dataclass(frozen=True)
class ScreenOut:
    screen_id: ScreenId
    benchmark_kind: BenchmarkKind
    benchmark_n: int
    distance_pct: Decimal | None
    threshold: Decimal
    fired: bool
    skipped: bool = False
    skip_reason: str | None = None
    baseline_line_id: str | None = None


@dataclass(frozen=True)
class HeldFlags:
    held_intake: bool = False
    held_conflict: bool = False
    held_compliance: bool = False
    held_deviation: bool = False
    held_validity: bool = False
    held_injection: bool = False
    missing_fx: bool = False
    common_excluded_or_all_silent: bool = False

    def any_hold(self) -> bool:
        return any(
            (
                self.held_intake,
                self.held_conflict,
                self.held_compliance,
                self.held_deviation,
                self.held_validity,
                self.held_injection,
                self.missing_fx,
                self.common_excluded_or_all_silent,
            )
        )


@dataclass(frozen=True)
class PairVerdict:
    lower: str
    higher: str
    relation: Literal["rank_conditional", "too_close_to_call", "cannot_rank"]
    margin_amount: Decimal | None
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class RuleCheck:
    check_id: str
    result: Literal["pass", "fail", "skipped"]
    location: str | None
    message: str


@dataclass(frozen=True)
class RuleEffect:
    rule_id: str
    checks: tuple[RuleCheck, ...] = ()
    findings: tuple[tuple[str, dict[str, Any]], ...] = ()
    open_items: tuple[dict[str, Any], ...] = ()
    assumptions: tuple[dict[str, Any], ...] = ()
    status_floor: str | None = None
    hold_reason: HoldReason | None = None
    metadata: Mapping[str, Any] = field(default_factory=lambda: dict[str, Any]())


@dataclass(frozen=True)
class BidderBundle:
    bidder_id: str
    scope_id: str
    company_id: str | None
    bid_date: date
    currency: str
    docs: tuple[DocIntake, ...] = ()
    price_form_complete: bool | None = True
    intake_problems: tuple[IntakeProblem, ...] = ()
    acknowledged_addenda: tuple[int, ...] = ()
    base_price_amount: Decimal | None = None
    bid_lines: tuple[BidLineRec, ...] = ()
    clauses: tuple[ClauseRec, ...] = ()
    terms: tuple[BidTermRec, ...] = ()
    mappings: tuple[LineMappingRec, ...] = ()
    delivery_claim: DeliveryClaimRec | None = None
    adjustments: tuple[AdjustmentRec, ...] = ()
    leveled_range: LeveledRangeRec | None = None
    commercial_risks: tuple[CommercialRiskRec, ...] = ()
    validity: ValidityRec | None = None
    screens: tuple[ScreenOut, ...] = ()
    holds: HeldFlags = field(default_factory=HeldFlags)
    hold_reasons: tuple[HoldReason, ...] = ()
    bidder_state: BidderState = "levelable"
    injection_hits: tuple[dict[str, Any], ...] = ()
    arith_result: ArithResult | None = None
    arith_variant: ArithVariant | None = None
    two_version_refs: tuple[str, ...] = ()
    contradiction_evidence_ids: tuple[str, ...] = ()
    entity_unresolved: dict[str, Any] | None = None
    agreement_ok: bool = True
    confidence_ok: bool = True
    disputed: bool = False
    fx_rate_to_basis: Decimal | None = None


@dataclass(frozen=True)
class PreCoreState:
    package_id: str
    baseline_id: str | None
    currency_basis: str
    as_of: date
    addenda_issued: tuple[int, ...] = ()
    addenda_unlogged: tuple[int, ...] = ()
    stale_flags: frozenset[str] = frozenset()


@dataclass(frozen=True)
class CoreState:
    package_id: str
    baseline_id: str | None
    baseline_lines: tuple[BaselineLineRec, ...]
    bundles: Mapping[str, BidderBundle]
    currency_basis: str
    as_of: date
    expected_award_date: date | None = None
    addenda_open: bool = False
    currency_mixed: bool = False
    common_excluded_line_ids: frozenset[str] = frozenset()
    owner_estimate_by_line: Mapping[str, Decimal] = field(
        default_factory=lambda: dict[str, Decimal]()
    )
    owner_estimate_total: Decimal | None = None
    upstream_stale: bool = False
    budget_exhausted_bidders: tuple[str, ...] = ()
    has_price_view: bool = True


@dataclass(frozen=True)
class PostCoreState:
    core: CoreState
    effects: tuple[RuleEffect, ...] = ()
    pair_verdicts: tuple[PairVerdict, ...] = ()
    ordering: Literal["rank_conditional", "too_close_to_call", "cannot_rank", "not_ready"] = (
        "too_close_to_call"
    )
    rank_robust: bool | None = None
