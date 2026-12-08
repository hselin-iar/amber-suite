from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal, Self, cast, get_args

from pydantic import Field, field_validator, model_validator

# EvidenceId, FindingId, DocumentId are the L-1 aliases (str)
from amber.core.contract.base import DocumentId, EvidenceId, FindingId, OpenModel, StrictModel
from amber.core.contract.envelope import HandoffContext
from amber.core.contract.evidence import Locator
from amber.core.contract.finding import Value
from amber.core.contract.shared_types import (
    BID_CLOCK_PHRASE_TO_CLOCK_START,
    BidClockPhrase,  # L-2; CR-DOC3-lead_time-01 ACCEPTED
    ClockStart,
    EquipmentClass,
    MilestoneEvent,
    RatingUnit,
    Region,
    pair_is_ordered,
)

__all__ = [
    "CheckQuoteTask",
    "ContentQuarantinedPayload",
    "EstimateLeadTimeTask",
    "EvidenceConflictPayload",
    "EvidenceRowRecord",
    "EvidenceRowSetPayload",
    "LeadTimeEstimatePayload",
    "MarketEventDriverPayload",
    "NeedbyExceedancePayload",
    "QuoteCheckPayload",
    "QuoteConflictPayload",
    "QuoteOptimisticPayload",
    "QuoteStalePayload",
    "RefreshEvidenceTask",
]


LeadTimeFindingType = Literal[
    "lead_time_estimate",
    "quote_check",
    "quote_optimistic",
    "quote_conflict",
    "quote_stale",
    "evidence_conflict",
    "needby_exceedance",
    "market_event_driver",
    "evidence_row_set",
    "content_quarantined",
]

EquipmentSubclass = Literal[
    "power_transformer",
    "gsu_transformer",
    "substation_transformer",
    "padmount_transformer",
    "distribution_transformer",
    "dry_type_transformer",
    "mv_switchgear_metal_enclosed",
    "mv_switchgear_metal_clad",
    "lv_switchgear",
    "lv_switchboard",
    "generator_diesel",
    "generator_gas",
    "ups_static",
    "ups_modular",
    "ups_rotary",
    "ats",
    "busway",
    "chiller_air_cooled",
    "chiller_water_cooled",
    "crah",
    "other",
]

Construction = Literal["standard", "custom", "unknown"]
Origin = Literal["domestic", "import", "unknown"]
Testing = Literal["none", "factory_standard", "witness_fat", "unknown"]
Calendar = Literal["CALENDAR_DAYS", "WORKING_DAYS"]

LeadTimeTier = Literal[
    "T1_QUOTE",
    "T2_MAKER_ESTIMATE",
    "T3_HISTORY",
    "T4A_REFERENCE_ROW",
    "T4B_MARKET_EVENT",
    "T5_PREDICTION",
    "X_EXPERT",
]
Rank = Literal[
    "R1", "R2", "M", "R3", "R4", "D", "Q", "X"
]  # D: draft, never pooled (DOC2-LT §S.4; see §P.14 Q-4)
StageCode = Literal[
    "APPROVAL",
    "RELEASE",
    "FABRICATION",
    "FACTORY_TEST",
    "WITNESS_FAT",
    "SHIPPING",
    "CUSTOMS",
    "DELIVERY",
    "ACCEPTANCE",
]
DriverKind = Literal[
    "size_upper_half",
    "custom",
    "import_shipping",
    "witness_fat",
    "tariff_note",
    "market_event",
    "stale_evidence",
    "clock_assumed",
    "quantity_above_basis",
    "internal_inconsistency",
]
EstimateMethod = Literal[
    "QUOTE_OVERRIDE",
    "REFERENCE_POOL",
    "EXPERT_POOL",
    "QUOTE_ONLY",
    "B1_QUOTE_RATIO",
    "MODEL_M",
    "B0_FALLBACK",
]
PoolMethod = Literal["linear_pool", "quantile_average"]
IntervalMethod = Literal[
    "linear_pool",
    "quantile_average",
    "quote_override_class_spread",
    "quote_only_slip",
    "expert_two_piece",
    "cqr",
    "aci",
]
CommitmentStatus = Literal["prediction_not_commitment"]
RowRejectReason = Literal[
    "figure_not_on_page",
    "number_parse_mismatch",
    "attribution_conflict",
    "out_of_window",
    "duplicate_of_original",
    "draft_rank_not_pooled",
    "quarantined_source",
    "terms_denied",
    "class_mismatch",
    "uncited_figure",
]
QuoteDayType = Literal["calendar", "working", "unstated"]
QuoteUnit = Literal["days", "weeks", "months"]

CLASS_KEY_PATTERN = (
    r"^[a-z_]+\|[A-Za-z0-9_.\-<>=+]+\|"
    r"(standard|custom|unknown)\|(domestic|import|unknown)\|"
    r"(none|factory_standard|witness_fat|unknown)$"
)
# ClassKey string = f"{subclass}|{size_band}|{construction}|{origin}|{testing}", e.g.


class Rating(StrictModel):
    value: Decimal = Field(gt=0)
    unit: RatingUnit


class RefById(StrictModel):
    """Exactly one of document_id / finding_id. Read by ID only."""

    document_id: DocumentId | None = None
    finding_id: FindingId | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> Self:
        if (self.document_id is None) == (self.finding_id is None):
            raise ValueError("Provide exactly one reference ID")
        return self


class MakerEvidenceRef(StrictModel):
    """product_discovery sends {finding_id} of a delivery_claim_flag; DOC2-LT says evidence_id.
    Both are accepted; both become T2 maker evidence (never T1). See CR-DOC3-lead_time-02."""

    evidence_id: EvidenceId | None = None
    finding_id: FindingId | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> Self:
        if (self.evidence_id is None) == (self.finding_id is None):
            raise ValueError("Provide exactly one reference ID")
        return self


class BidDeliveryClaim(StrictModel):
    delivery_weeks_low: Decimal = Field(ge=0)
    delivery_weeks_high: Decimal = Field(ge=0)
    delivery_clock_start: (
        ClockStart  # L-2 locked value (UNKNOWN allowed: this is evidence, not a request pair)
    )
    delivery_clock_phrase: BidClockPhrase | None = (
        None  # raw sender phrase, kept for the clock table and the console
    )
    evidence_id: EvidenceId  # bid_leveling delivery_evidence_id (verified upstream)
    company_id: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _accept_phrase_form(cls, data: object) -> object:
        """Transition rule (§P.14 M-1): if delivery_clock_start holds a BidClockPhrase value,
        Preserve the phrase and normalize the start with the shared clock map.
        Any other non-ClockStart value is rejected (SCHEMA_INVALID)."""
        if not isinstance(data, dict):
            return data
        fields = cast("dict[str, object]", data)
        raw = fields.get("delivery_clock_start")
        if raw not in get_args(BidClockPhrase):
            return fields
        phrase = cast("BidClockPhrase", raw)
        if fields.get("delivery_clock_phrase") not in (None, phrase):
            raise ValueError("Conflicting delivery clock phrases")
        return {
            **fields,
            "delivery_clock_phrase": phrase,
            "delivery_clock_start": BID_CLOCK_PHRASE_TO_CLOCK_START[phrase],
        }

    @model_validator(mode="after")
    def _low_le_high(self) -> Self:
        if self.delivery_weeks_low > self.delivery_weeks_high:
            raise ValueError("delivery_weeks_low must not exceed delivery_weeks_high")
        return self


class ApprovalLag(StrictModel):
    p50: int = Field(ge=0)  # days, in milestones.calendar
    p80: int = Field(ge=0)
    source_finding_id: FindingId | None = None

    @model_validator(mode="after")
    def _p50_le_p80(self) -> Self:
        if self.p50 > self.p80:
            raise ValueError("p50 must not exceed p80")
        return self


class Milestones(StrictModel):
    start_event: MilestoneEvent  # never UNKNOWN (L-2)
    end_event: MilestoneEvent
    calendar: Calendar
    calendar_id: str | None = (
        None  # holidays key, e.g. "US" or "US-GA"; required for WORKING_DAYS → else A2-H1
    )

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        """start_event must precede end_event in EVENT_ORDER (domain/events.py, chronological).
        Equal or reversed → SCHEMA_INVALID field '/task/milestones/end_event'."""
        if not pair_is_ordered(self.start_event, self.end_event):
            raise ValueError("start_event must precede end_event")
        return self


class LeadTimeItem(StrictModel):
    item_id: str
    product_id: str | None = None
    equipment_class: EquipmentClass | None = (
        None  # required unless product_id (then read from Product, J1)
    )
    equipment_subclass: EquipmentSubclass | None = None
    rating: Rating | None = None
    voltage_kv: Decimal | None = Field(default=None, gt=0)
    quantity: int = Field(ge=1)
    construction: Construction = "unknown"
    origin: Origin = "unknown"  # explicit domestic/import wins over the derived value (below)
    origin_country: str | None = Field(
        default=None, pattern=r"^[A-Z]{2}$"
    )  # ISO 3166-1 alpha-2; NOT a Region (R6, Q-2 resolved)
    origin_region: Region | None = None
    testing: Testing = "unknown"
    spec_section: str | None = (
        None  # normalised to six digits by field_validator; 6 digits after strip or SCHEMA_INVALID
    )
    quote_refs: list[RefById] = Field(default_factory=list[RefById], max_length=10)
    bid_delivery_claim: BidDeliveryClaim | None = None
    maker_evidence_refs: list[MakerEvidenceRef] = Field(
        default_factory=list[MakerEvidenceRef], max_length=10
    )

    @field_validator("spec_section")
    @classmethod
    def _section_digits(cls, section: str | None) -> str | None:
        if section is None:
            return None
        digits = re.sub(r"[\s.\-]", "", section)
        if not re.fullmatch(r"[0-9]{6}", digits):
            raise ValueError("spec_section must contain six digits")
        return digits

    @model_validator(mode="after")
    def _origin_consistent(self) -> Self:
        if self.origin_region is not None:
            if self.origin_country is None:
                object.__setattr__(self, "origin_country", self.origin_region.country)
            elif self.origin_region.country != self.origin_country:
                raise ValueError("origin_region country must match origin_country")
        return self

    @model_validator(mode="after")
    def _class_or_product(self) -> Self:
        if self.equipment_class is None and self.product_id is None:
            raise ValueError("Provide equipment_class or product_id")
        return self


class EstimateLeadTimeTask(StrictModel):
    items: list[LeadTimeItem] = Field(min_length=1, max_length=20)
    milestones: Milestones | None = None  # missing → A2-H1 unless accept_default_milestones
    accept_default_milestones: bool = (
        False  # True → PO_PLACED → DELIVERED_TO_SITE, CALENDAR_DAYS (+ assumption)
    )
    start_date_assumed: date | None = None
    needed_by_date: date | None = None
    ship_to_region: Region
    approval_lag_days: ApprovalLag | None = None

    @model_validator(mode="after")
    def _unique_item_ids(self) -> Self:
        if len({item.item_id for item in self.items}) != len(self.items):
            raise ValueError("Duplicate item ID")
        return self


class CheckQuoteTask(StrictModel):
    item: LeadTimeItem
    quote_ref: RefById
    handoff_context: HandoffContext | None = None
    milestones: Milestones | None = None
    accept_default_milestones: bool = False
    ship_to_region: Region | None = (
        None  # bid_leveling BL-HO-2 sends it; used only for the SHIPPING stage (§P.14 M-2)
    )


class RefreshEvidenceTask(StrictModel):
    class_key: Annotated[str, Field(pattern=CLASS_KEY_PATTERN)]
    force_refetch: bool = (
        False  # ignored + logged in OFFLINE_SNAPSHOT (checks_run "LT-FORCE-IGNORED")
    )


SUBCLASS_TO_COARSE: Mapping[EquipmentSubclass, EquipmentClass] = {
    "power_transformer": "other",
    "gsu_transformer": "other",
    "substation_transformer": "other",
    "padmount_transformer": "other",
    "distribution_transformer": "other",
    "dry_type_transformer": "transformer_dry",
    "mv_switchgear_metal_enclosed": "switchgear_mv",
    "mv_switchgear_metal_clad": "switchgear_mv",
    "lv_switchgear": "switchgear_lv",
    "lv_switchboard": "switchboard",
    "generator_diesel": "generator_diesel",
    "generator_gas": "other",
    "ups_static": "ups_static",
    "ups_modular": "ups_static",
    "ups_rotary": "other",
    "ats": "ats",
    "busway": "other",
    "chiller_air_cooled": "chiller",
    "chiller_water_cooled": "chiller",
    "crah": "crah",
    "other": "other",
}


class MilestonePair(OpenModel):
    start_event: MilestoneEvent
    end_event: MilestoneEvent
    calendar: Calendar
    calendar_id: str | None = None


class Stage(OpenModel):
    stage: StageCode
    p50_days: int
    p80_days: int | None = None
    source: str  # an evidence_id, "config:<key>", or a finding_id; never free text


class DriverLine(OpenModel):
    driver_id: str  # "DRV-<KIND>-<n>", deterministic per item
    kind: DriverKind
    effect: str  # e.g. "+7 d stage" or "unquantified"
    effect_days: int | None = None
    reason: str  # template text from rules; no model wording
    evidence_ids: list[EvidenceId] = Field(default_factory=list[EvidenceId])
    config_key: str | None = None


class Quantiles(OpenModel):
    p10: int
    p50: int
    p80: int
    p90: int | None = None


class PoolCandidates(OpenModel):
    linear_pool: Quantiles | None = None
    quantile_average: Quantiles | None = None


class RubricInputs(OpenModel):
    quote_complete: bool
    independent_sources: int  # after LT-11
    agreeing_in_window_rows: int  # R1-R3/M or X rows agreeing with the quote
    newest_evidence_age_days: int | None
    clock_stated: bool  # False when LT-03 fired for any used source
    r4_only: bool
    expert_only: bool
    extended_window_used: bool  # LT-02 W2
    point_value_only: bool  # LT-06
    caps_applied: list[str] = Field(default_factory=list[str])


class EvidenceConfidence(OpenModel):
    band: Literal["low", "medium", "high"]
    rubric_inputs: RubricInputs


class EvidenceRowView(OpenModel):
    """Console-facing copy of an EvidenceRow, carried in the estimate payload so the panel renders
    from the envelope only (DOC3-overall §3.11 UI rule). Capped at 50 per finding."""

    row_id: str
    evidence_id: EvidenceId | None
    rank: Rank
    tier: LeadTimeTier
    low_weeks: Decimal
    high_weeks: Decimal
    point_value: bool
    open_ended: bool
    as_of_end: date
    publisher: str
    original_source_key: str
    clock_start_event: ClockStart
    clock_end_event: ClockStart
    included: bool
    excluded_reason: RowRejectReason | None = None
    normalized_low_days: int | None = None
    normalized_high_days: int | None = None
    flags: list[str] = Field(default_factory=list[str])


class ConversionLine(OpenModel):
    source_ref: str  # quote_id or row_id
    phrase_quote: str | None  # the raw ClockPhrase text as quoted
    from_start: ClockStart
    from_end: ClockStart
    to_start: MilestoneEvent
    to_end: MilestoneEvent
    days_added: int  # may be 0; never negative without a sourced stage
    stage_codes: list[StageCode]
    assumed_rule: Literal["LT-03", "LT-16", "LT-19"] | None = None


class LeadTimeEstimatePayload(OpenModel):
    item_id: str
    scenario_quote_id: str | None = None
    p10_days: int
    p50_days: int
    p80_days: int
    milestone_pair: MilestonePair
    lead_time_p50_weeks: Decimal
    lead_time_p80_weeks: Decimal  # days/7, 1 dp, ROUND_HALF_UP
    clock_start_event: MilestoneEvent
    clock_end_event: MilestoneEvent
    calendar: Calendar
    calendar_id: str | None = None
    baseline_b0_days: int | None
    method: EstimateMethod
    pool_method: PoolMethod  # frozen value from pool_method.yaml
    pool_candidates: PoolCandidates
    class_key: str
    equipment_class: EquipmentClass  # coarse, for peers
    equipment_subclass: EquipmentSubclass
    origin: Origin
    origin_country: str | None = None
    as_of: date
    valid_until: date
    evidence_count_used: int
    evidence_count_excluded: int
    stages: list[Stage]
    drivers: list[DriverLine]
    date_p50_if_start: date | None = None
    date_p80_if_start: date | None = None
    needed_by_date: date | None = None  # echoed for schedule_risk (context only)
    commitment_status: CommitmentStatus = "prediction_not_commitment"
    evidence_confidence: EvidenceConfidence
    evidence_rows: list[EvidenceRowView] = Field(
        default_factory=list[EvidenceRowView], max_length=50
    )
    conversions: list[ConversionLine] = Field(default_factory=list[ConversionLine])

    def to_values(self) -> list[Value]:
        fields = (
            "p10_days",
            "p50_days",
            "p80_days",
            "milestone_pair",
            "lead_time_p50_weeks",
            "lead_time_p80_weeks",
            "clock_start_event",
            "clock_end_event",
            "calendar",
            "calendar_id",
            "baseline_b0_days",
            "method",
            "pool_method",
            "pool_candidates",
            "class_key",
            "equipment_class",
            "equipment_subclass",
            "as_of",
            "evidence_count_used",
            "evidence_count_excluded",
            "stages",
            "drivers",
            "date_p50_if_start",
            "date_p80_if_start",
            "commitment_status",
            "evidence_confidence",
        )
        payload = self.model_dump(mode="json")
        payload["lead_time_p50_weeks"] = float(self.lead_time_p50_weeks)
        payload["lead_time_p80_weeks"] = float(self.lead_time_p80_weeks)
        return [
            Value(
                field=field,
                value=payload[field],
                unit=(
                    "days"
                    if field.endswith("_days")
                    else "weeks"
                    if field.endswith("_weeks")
                    else None
                ),
                status="missing" if payload[field] is None else "ok",
            )
            for field in fields
        ]


class QuoteCheckPayload(OpenModel):
    item_id: str
    quote_id: str
    quote_ref: RefById
    treated_as_tier: Literal["T1_QUOTE", "T2_MAKER_ESTIMATE"]
    lead_time_value: Decimal
    lead_time_unit: QuoteUnit
    day_type: QuoteDayType
    clock_phrase_quote: str | None
    end_phrase_quote: str | None
    incoterm: str | None
    clock_start_event: ClockStart
    clock_end_event: ClockStart
    normalized_days: int | None  # on the requested pair; None if A2-H1 paused
    milestone_pair: MilestonePair | None
    missing_fields: list[Literal["validity", "quantity", "terms", "clock_start"]] = Field(
        default_factory=list[Literal["validity", "quantity", "terms", "clock_start"]]
    )
    quote_date: date | None
    valid_until: date | None
    quote_age_days: int | None
    stale: bool
    class_p10_days: int | None = None
    class_p50_days: int | None = None
    class_p90_days: int | None = None
    band_check: Literal["below_p10", "in_band", "far_above", "no_class_pool"]
    conversions: list[ConversionLine] = Field(default_factory=list[ConversionLine])


class QuoteOptimisticPayload(OpenModel):
    item_id: str
    quote_id: str
    normalized_days: int
    class_p10_days: int
    open_item_id: str  # "confirm slot reservation and clock start"


class QuoteScenario(OpenModel):
    quote_id: str
    normalized_days: int
    company_id: str | None = None
    estimate_finding_id: FindingId


class QuoteConflictPayload(OpenModel):
    item_id: str
    scenarios: list[QuoteScenario] = Field(min_length=2)
    ratio: Decimal
    threshold: Decimal  # max/min after normalisation; Config a2_c1_ratio


class QuoteStalePayload(OpenModel):
    item_id: str
    quote_id: str
    quote_date: date | None
    valid_until: date | None
    age_days: int | None
    threshold_days: int
    reason: Literal["age", "validity_passed", "both"]


class EvidenceConflictPayload(OpenModel):
    class_key: str
    row_ids: list[str] = Field(min_length=2)
    ranges_weeks: list[tuple[Decimal, Decimal]]
    ranks: list[Rank]
    draft_involved: bool


class NeedbyExceedancePayload(OpenModel):
    item_id: str
    scenario_quote_id: str | None = None
    needed_by_date: date
    start_date_assumed: date
    date_p50_if_start: date
    date_p80_if_start: date
    exceeded: Literal["p80_only", "p50_and_p80"]
    estimate_finding_id: FindingId


class MarketEventDriverPayload(OpenModel):
    class_key: str
    row_id: str
    event_quote: str  # ≤ 15 words
    as_of: date | None
    note: Literal["interval may be optimistic"] = "interval may be optimistic"


class RowDrop(OpenModel):
    ref: str  # row_id, or proposal_id for rows never stored
    reason: RowRejectReason
    detail: str | None = None  # code-generated, no page text


class EvidenceRowSetPayload(OpenModel):
    class_key: str
    mode: Literal["ONLINE", "OFFLINE_SNAPSHOT"]
    snapshot_id: str | None
    rows_kept: list[str]
    rows_dropped: list[RowDrop]
    sources_attempted: list[str]  # source_ids
    force_refetch_ignored: bool = False
    snapshot_age_days: int | None = None


class ContentQuarantinedPayload(OpenModel):
    source_kind: Literal["quote_document", "web_page", "snapshot_page"]
    document_id: DocumentId | None
    page_no: int | None
    locator: Locator | None
    detector: Literal["instruction_like", "hidden_text"]
    detector_score: Decimal | None = None
    rule_id: Literal["A2-H7"] = "A2-H7"


# src/amber/core/contract/tasks/lead_time.py
SUBJECT_FAMILY: dict[LeadTimeFindingType, str] = {
    "lead_time_estimate": "item_lead_time",
    "needby_exceedance": "item_lead_time",
    "quote_check": "item_quote",
    "quote_optimistic": "item_quote",
    "quote_stale": "item_quote",
    "quote_conflict": "item_quotes",
    "evidence_conflict": "class_row_set",
    "market_event_driver": "class_row",
    "evidence_row_set": "class_snapshot",
    "content_quarantined": "document_page",
}


def subject_ids_for(
    type_: LeadTimeFindingType,
    payload: Mapping[str, object],
    pair: MilestonePair | None,
) -> list[str]:
    pair_ids = [pair.start_event, pair.end_event, pair.calendar] if pair else ["-", "-", "-"]
    match type_:
        case "lead_time_estimate" | "needby_exceedance":
            return [
                str(payload["item_id"]),
                *pair_ids,
                str(payload.get("scenario_quote_id") or "-"),
            ]
        case "quote_check" | "quote_optimistic" | "quote_stale":
            return [str(payload["item_id"]), str(payload["quote_id"]), *pair_ids]
        case "quote_conflict":
            return [str(payload["item_id"]), *pair_ids]
        case "evidence_conflict":
            row_ids = cast("list[str]", payload["row_ids"])
            return [str(payload["class_key"]), ",".join(sorted(row_ids))]
        case "market_event_driver":
            return [str(payload["class_key"]), str(payload["row_id"])]
        case "evidence_row_set":
            return [str(payload["class_key"]), str(payload.get("snapshot_id") or "ONLINE")]
        case "content_quarantined":
            return [str(payload.get("document_id") or "-"), str(payload.get("page_no") or "-")]


class EvidenceRowRecord(OpenModel):
    row_id: str
    source_id: str
    url: str | None
    publisher: str
    original_source_key: str
    original_source_name: str
    publish_date: date | None
    as_of_start: date
    as_of_end: date
    retrieved_at: datetime
    content_hash: str
    page_quote: Annotated[str, Field(max_length=200)]  # ≤ 15 words, checked by validator
    equipment_class: EquipmentSubclass
    size_band: str
    construction: Construction
    low_weeks: Decimal
    high_weeks: Decimal
    point_value: bool
    open_ended: bool
    clock_start_event: ClockStart
    clock_end_event: ClockStart  # UNKNOWN allowed
    clock_phrase_quote: str | None  # raw ClockPhrase text (L-2: raw text stays here only)
    rank: Rank
    tier: LeadTimeTier
    verified: bool
    verifier_log: dict[str, object]
    snapshot_id: str | None = None

    @field_validator("page_quote")
    @classmethod
    def _limit_quote_words(cls, quote: str) -> str:
        if len(quote.split()) > 15:
            raise ValueError("page_quote must contain at most 15 words")
        return quote
