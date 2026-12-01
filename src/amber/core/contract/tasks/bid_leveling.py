"""Bid leveling task, taxonomy, payload, price-field, and event contracts (DOC3 §P.2)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal, get_args

from pydantic import Field, model_validator

from amber.core.contract.base import (
    OpenModel,
    PriceFieldSpec,
    StrictModel,
    register_price_fields,
)
from amber.core.contract.events import register_domain_events
from amber.core.contract.evidence import Locator
from amber.core.contract.shared_types import (
    BidClockPhrase,
    ClockStart,
    EquipmentClass,
    Region,
)

__all__ = [
    "BL_DEFAULT_SEVERITY",
    "CODE_TO_FINDING_TYPE",
    "DOMAIN_EVENTS",
    "PAYLOAD_MODELS",
    "PRICE_FIELD_SPECS",
    "SPECIALIST_ID",
    "SUBJECT_FAMILY",
    "TERM_FIELD_MODELS",
    "TOOL_PREFIX",
    "TOOL_TASKS",
    "AddFields",
    "AdjustmentPayload",
    "AltFields",
    "ArithVariant",
    "ArithmeticConflictPayload",
    "BaselineAddendum",
    "BaselineConflictPayload",
    "BaselineLinePayload",
    "BenchmarkKind",
    "BidDocKind",
    "BidEntry",
    "BidIdentifier",
    "BidIntakePayload",
    "BidLineKind",
    "BidderState",
    "BlFindingType",
    "BlInjectionTextPayload",
    "Bucket",
    "BuildScopeBaselineTask",
    "ClarificationDraftPayload",
    "ClockEnd",
    "CommercialCode",
    "CommercialRiskPayload",
    "CurrencyAddenda",
    "CurrencyCode",
    "CurrentMonthRule",
    "DeliveryClaimPayload",
    "DeliveryFirmness",
    "DocIntake",
    "DocumentCurrencyPayload",
    "DraftClarificationPackTask",
    "EntityUnresolvedPayload",
    "EscFields",
    "ExposureBasis",
    "HoldReason",
    "IntakeProblem",
    "IsolationCheckPayload",
    "ItemSpec",
    "LdFields",
    "LevelBidsTask",
    "LeveledRangePayload",
    "LineMappingPayload",
    "MappingStatus",
    "NeedBy",
    "Ordering",
    "OrderingStatementPayload",
    "OwnerEstimateClass",
    "PairOrder",
    "PayFields",
    "PlugBasis",
    "Polarity",
    "PossibleMaterialDeviationPayload",
    "PriceScreenPayload",
    "ProcurementMode",
    "QtyFields",
    "RatingSpec",
    "RatingUnit",
    "RequestedOutput",
    "RequiredBy",
    "ScenarioLabel",
    "ScreenId",
    "TaxonomyCode",
    "TaxonomyFamily",
    "TaxonomyStatus",
    "TermFields",
    "TermPayload",
    "Treatment",
    "UpstreamResultRef",
    "ValidityCountdownPayload",
    "ValidityDayBasis",
    "YearMonth",
]

SPECIALIST_ID: Literal["bid_leveling"] = "bid_leveling"
TOOL_PREFIX = "bid_leveling."

BlFindingType = Literal[
    "baseline_line",
    "baseline_conflict",
    "document_currency",
    "bid_intake",
    "line_mapping",
    "exclusion",
    "condition",
    "qualification",
    "delivery_claim",
    "entity_unresolved",
    "arithmetic_conflict",
    "adjustment",
    "leveled_range",
    "commercial_risk",
    "validity_countdown",
    "price_screen",
    "possible_material_deviation",
    "ordering_statement",
    "injection_text",
    "clarification_draft",
]

MappingStatus = Literal[
    "included",
    "excluded",
    "silent",
    "conditional",
    "alternate",
    "priced_differently",
]
Treatment = Literal["adjust", "risk", "block", "route"]
Ordering = Literal["rank_conditional", "too_close_to_call", "cannot_rank", "not_ready"]
PlugBasis = Literal["P1_stated", "P2_owner_estimate", "P3_peer_priced", "P4_human"]
Bucket = Literal["stated", "estimated", "unpriced"]
BidderState = Literal[
    "levelable",
    "provisional",
    "held_intake",
    "held_conflict",
    "held_compliance",
    "held_deviation",
    "held_validity",
    "held_injection",
]
HoldReason = Literal[
    "BL-1",
    "BL-2",
    "BL-3",
    "BL-4",
    "BL-10",
    "BL-12",
    "BL-13",
    "BL-14",
    "BL-16",
    "BL-18",
]
TaxonomyStatus = Literal["classified", "unclassified"]
ExposureBasis = Literal[
    "computed",
    "capped",
    "class_default",
    "proxy_series_human",
    "unquantified",
]
CurrencyCode = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
YearMonth = Annotated[str, Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]
OwnerEstimateClass = Literal["class_1", "class_2", "class_3", "class_4", "class_5", "unknown"]
RatingUnit = Literal["kVA", "MVA", "kW", "MW", "ton_refrigeration", "A"]
BenchmarkKind = Literal["estimate", "peer_mean", "peer_median", "peer_geomean"]
ScreenId = Literal["PS-WB-ABS", "PS-WB-REL", "PS-LINE-LOW", "PS-LINE-HIGH", "PS-UNBAL"]
ValidityDayBasis = Literal["calendar", "business", "unstated"]
CurrentMonthRule = Literal["shipment_month", "n_days_before_shipment", "invoice_month", "unstated"]
DeliveryFirmness = Literal["firm", "estimate", "subject_to_confirmation"]
ClockEnd = Literal["SHIPPED", "DELIVERED_TO_SITE", "UNKNOWN"]
BidDocKind = Literal[
    "price_form",
    "quote_letter",
    "qualification_letter",
    "terms_and_conditions",
    "datasheet",
    "certificate",
    "vendor_credential",
    "cover_letter",
    "other",
]
BidLineKind = Literal[
    "price_line",
    "lump_sum",
    "alternate",
    "allowance",
    "unit_rate",
    "adder",
    "deduct",
]
RequiredBy = Literal["spec", "rfq", "drawing", "addendum"]
Polarity = Literal["excluded", "included", "conditional", "by_others", "at_additional_cost"]
ArithVariant = Literal["total_vs_lines", "two_versions", "scope_contradiction"]
CurrencyAddenda = Literal[
    "current",
    "acknowledged_fewer",
    "cites_unlogged",
    "baseline_older",
    "revision_unknown",
]
IntakeProblem = Literal[
    "missing",
    "unreadable",
    "blank_price_form",
    "unsigned",
    "tcs_referenced_not_supplied",
    "misleading_filename",
]
RequestedOutput = Literal["matrix", "commercial_risk", "screens", "ordering", "handoffs"]
ProcurementMode = Literal["private", "federal_sealed", "federal_negotiated", "mdb"]

TaxonomyCode = Literal[
    "X-FRT",
    "X-OFL",
    "X-STO",
    "X-SU",
    "X-FAT",
    "X-FLD",
    "X-FUEL",
    "X-CX",
    "X-TRN",
    "X-SPR",
    "X-ACC",
    "X-WAR",
    "X-TAX",
    "C-ESC",
    "C-VAL",
    "C-PAY",
    "C-DEL",
    "C-LD",
    "C-LIA",
    "C-FM",
    "C-TTL",
    "C-TERMS",
    "Q-SUB",
    "Q-DEV",
    "Q-ADD",
    "Q-ALW",
]
TaxonomyFamily = Literal["X", "C", "Q"]
CommercialCode = Literal[
    "C-ESC",
    "C-PAY",
    "C-LD",
    "C-LIA",
    "C-FM",
    "C-TTL",
    "C-TERMS",
    "X-WAR",
    "X-STO",
    "X-TAX",
]

CODE_TO_FINDING_TYPE: dict[str, BlFindingType] = {
    **{c: "exclusion" for c in get_args(TaxonomyCode) if c.startswith("X-")},
    "C-ESC": "condition",
    "C-PAY": "condition",
    "C-LD": "condition",
    "C-LIA": "condition",
    "C-FM": "condition",
    "C-TTL": "condition",
    "C-TERMS": "condition",
    "C-VAL": "validity_countdown",
    "C-DEL": "delivery_claim",
    "Q-SUB": "qualification",
    "Q-DEV": "qualification",
    "Q-ADD": "qualification",
    "Q-ALW": "qualification",
}

BL_DEFAULT_SEVERITY: dict[str, Literal["info", "review", "blocking"]] = {
    "baseline_line": "info",
    "baseline_conflict": "review",
    "document_currency": "info",
    "bid_intake": "info",
    "line_mapping": "info",
    "exclusion": "review",
    "condition": "review",
    "qualification": "review",
    "delivery_claim": "info",
    "entity_unresolved": "review",
    "arithmetic_conflict": "blocking",
    "adjustment": "info",
    "leveled_range": "review",
    "commercial_risk": "review",
    "validity_countdown": "info",
    "price_screen": "info",
    "possible_material_deviation": "blocking",
    "ordering_statement": "review",
    "injection_text": "blocking",
    "clarification_draft": "info",
}


class BaselineAddendum(StrictModel):
    addendum_no: Annotated[int, Field(ge=1)]
    document_id: str
    issued_date: date


class BuildScopeBaselineTask(StrictModel):
    """Task input for `bid_leveling.build_scope_baseline`."""

    package_id: str
    scope_document_ids: Annotated[list[str], Field(min_length=1, max_length=60)]
    addenda_log: list[BaselineAddendum] = Field(
        default_factory=list[BaselineAddendum], max_length=40
    )
    owner_estimate_document_id: str | None = None
    existing_baseline_id: str | None = None
    item_ids: list[str] = Field(default_factory=list[str], max_length=50)

    @model_validator(mode="after")
    def _unique_addenda(self) -> BaselineTaskSelf:  # type: ignore[name-defined]
        nos = [a.addendum_no for a in self.addenda_log]
        if len(nos) != len(set(nos)):
            raise ValueError("addenda_log[].addendum_no must be unique")
        return self


BaselineTaskSelf = BuildScopeBaselineTask


class BidEntry(StrictModel):
    bidder_id: str
    scope_id: str
    company_id: str | None = None
    document_ids: Annotated[list[str], Field(min_length=1, max_length=60)]
    bid_date: date
    currency: CurrencyCode


class RatingSpec(StrictModel):
    value: Annotated[Decimal, Field(gt=0)]
    unit: RatingUnit


class ItemSpec(StrictModel):
    item_id: str
    equipment_class: EquipmentClass
    rating: RatingSpec
    quantity: Annotated[int, Field(ge=1)]
    spec_section: Annotated[str, Field(pattern=r"^\d{2} \d{2} \d{2}(\.\d{2})?$")]


class NeedBy(StrictModel):
    date: date
    evidence_id: str


class ScenarioLabel(StrictModel):
    bidder_id: str
    scenario_label: Annotated[str, Field(pattern=r"^[A-Za-z0-9_]{1,24}$")]


class UpstreamResultRef(StrictModel):
    """Coordinator-completed reference to an upstream handoff result for recompute."""

    reason_code: Literal["BL-HO-1", "BL-HO-2", "BL-HO-3", "BL-HO-4", "BL-HO-5"]
    result_id: str
    bidder_id: str | None = None
    caller_finding_ids: list[str] = Field(default_factory=list[str], max_length=20)


class LevelBidsTask(StrictModel):
    """Task input for `bid_leveling.level_bids`."""

    package_id: str
    baseline_id: str | None = None
    bids: Annotated[list[BidEntry], Field(min_length=1, max_length=8)]
    item: ItemSpec
    ship_to_region: Region
    owner_estimate_document_id: str | None = None
    owner_estimate_class: OwnerEstimateClass = "unknown"
    need_by_date: NeedBy | None = None
    as_of: date | None = None
    expected_award_date: date | None = None
    expected_shipment_month: YearMonth | None = None
    index_snapshot_id: str | None = None
    scenario_labels: list[ScenarioLabel] = Field(default_factory=list[ScenarioLabel], max_length=8)
    requirement_set_id: str | None = None
    schedule_document_id: str | None = None
    prequal_criteria_set_id: str | None = None
    requested_outputs: list[RequestedOutput] = Field(
        default_factory=lambda: ["matrix", "commercial_risk", "screens", "ordering", "handoffs"]
    )
    currency_basis: CurrencyCode
    fx_basis_document_id: str | None = None
    upstream_results: list[UpstreamResultRef] = Field(
        default_factory=list[UpstreamResultRef], max_length=40
    )

    @model_validator(mode="after")
    def _consistent(self) -> LevelBidsTask:
        ids = [b.bidder_id for b in self.bids]
        scopes = [b.scope_id for b in self.bids]
        cos = [b.company_id for b in self.bids if b.company_id]
        if (
            len(ids) != len(set(ids))
            or len(scopes) != len(set(scopes))
            or len(cos) != len(set(cos))
        ):
            raise ValueError("bids[].bidder_id, scope_id and company_id must be unique")
        labels = [s.scenario_label for s in self.scenario_labels]
        if len(labels) != len(set(labels)) or {s.bidder_id for s in self.scenario_labels} - set(
            ids
        ):
            raise ValueError("scenario_labels must be unique and refer to bids[].bidder_id")
        return self


class DraftClarificationPackTask(StrictModel):
    """Task input for `bid_leveling.draft_clarification_pack`."""

    leveling_result_id: str
    bidder_ids: Annotated[list[str], Field(min_length=1, max_length=8)]
    issue_finding_ids: list[str] | None = None
    language: Literal["en"] = "en"
    template_set_version: str


TOOL_TASKS: dict[str, type[StrictModel]] = {
    "bid_leveling.build_scope_baseline": BuildScopeBaselineTask,
    "bid_leveling.level_bids": LevelBidsTask,
    "bid_leveling.draft_clarification_pack": DraftClarificationPackTask,
}


class _Payload(OpenModel):
    package_id: str


class BaselineLinePayload(_Payload):
    baseline_id: str
    baseline_line_id: str
    text: Annotated[str, Field(max_length=500)]
    spec_ref: str
    taxonomy_family: TaxonomyCode | None = None
    quantity: Decimal | None = None
    unit: str | None = None
    required_by: RequiredBy
    superseded_by: str | None = None
    item_ids: list[str] = Field(default_factory=list[str])


class BaselineConflictPayload(_Payload):
    baseline_id: str
    baseline_line_ids: Annotated[list[str], Field(min_length=1)]
    variant: Literal["spec_vs_drawing", "spec_vs_rfq", "addendum_vs_base", "internal"]
    source_evidence_ids: Annotated[list[str], Field(min_length=2)]


class DocumentCurrencyPayload(_Payload):
    baseline_id: str
    bidder_id: str | None
    addenda_issued: list[int]
    addenda_acknowledged: list[int]
    addenda_unlogged: list[int] = Field(default_factory=list[int])
    status: CurrencyAddenda


class DocIntake(OpenModel):
    document_id: str
    doc_kind: BidDocKind
    pages: int
    readable: bool
    signed: bool | None = None
    has_price_evidence: bool


class BidIntakePayload(_Payload):
    bidder_id: str
    documents: list[DocIntake]
    price_form_complete: bool | None
    intake_ok: bool
    problems: list[IntakeProblem] = Field(default_factory=list[IntakeProblem])
    acknowledged_addenda: list[int] = Field(default_factory=list[int])


class LineMappingPayload(_Payload):
    bidder_id: str
    baseline_line_id: str
    mapping_status: MappingStatus
    bid_line_ids: list[str] = Field(default_factory=list[str])
    term_ids: list[str] = Field(default_factory=list[str])
    sweep_log_ref: str | None = None
    included_qty: Decimal | None = None
    required_qty: Decimal | None = None
    qty_unit: str | None = None
    agreement: str


class TermFields(OpenModel):
    pass


class QtyFields(TermFields):
    included_qty: Decimal | None = None
    required_qty: Decimal | None = None
    qty_unit: str | None = None
    incoterm: str | None = None
    named_place: str | None = None


class EscFields(TermFields):
    index_named_text_ref: str | None = None
    series_id: str | None = None
    base_month: YearMonth | None = None
    current_month_rule: CurrentMonthRule = "unstated"
    fixed_share: Decimal | None = None
    cap_pct: Decimal | None = None
    floor_pct: Decimal | None = None
    trigger: str | None = None
    cites_lme: bool = False


class PayFields(TermFields):
    schedule: list[dict[str, Any]] = Field(default_factory=lambda: list[dict[str, Any]]())


class LdFields(TermFields):
    present: bool
    cap_pct: Decimal | None = None


class AltFields(TermFields):
    offered_model_ref: dict[str, Any] | None = None


class AddFields(TermFields):
    addenda: list[int] = Field(default_factory=list[int])


TERM_FIELD_MODELS: dict[str, type[TermFields]] = {
    "X-SU": QtyFields,
    "X-FRT": QtyFields,
    "C-ESC": EscFields,
    "C-PAY": PayFields,
    "C-LD": LdFields,
    "Q-SUB": AltFields,
    "Q-DEV": AltFields,
    "Q-ADD": AddFields,
}


class TermPayload(_Payload):
    bidder_id: str
    term_id: str
    clause_id: str
    taxonomy_code: TaxonomyCode | None
    taxonomy_status: TaxonomyStatus
    treatment: Treatment
    polarity: Polarity
    fields: TermFields = Field(default_factory=TermFields)
    agreement: str
    severity_basis: str
    material: bool = False


class DeliveryClaimPayload(_Payload):
    bidder_id: str
    item_id: str
    quantity: int
    delivery_weeks_low: Decimal
    delivery_weeks_high: Decimal
    delivery_clock_phrase: BidClockPhrase
    delivery_clock_start: ClockStart
    delivery_clock_end: ClockEnd
    delivery_evidence_id: str
    clock_phrase_evidence_id: str
    valid_until_date: date | None = None
    quote_date: date | None = None
    delivery_firmness: DeliveryFirmness
    company_id: str | None = None


class BidIdentifier(OpenModel):
    scheme: Literal["SOS", "UEI", "LEI", "LICENCE", "SEC_CIK"]
    jurisdiction: str | None = None
    value: str


class EntityUnresolvedPayload(_Payload):
    bidder_id: str
    surface_name: str
    address_text: str | None = None
    postal_code: str | None = None
    country: Annotated[str, Field(pattern=r"^[A-Z]{2}$")] | None = None
    domain: str | None = None
    phone_business: str | None = None
    identifiers: list[BidIdentifier] = Field(default_factory=list[BidIdentifier])
    source_document_id: str
    source_locator: Locator
    resolve_state: Literal["requested", "candidates", "no_registry_record", "conflict"] = (
        "requested"
    )


class ArithmeticConflictPayload(_Payload):
    bidder_id: str
    variant: ArithVariant
    currency: str
    stated_total_amount: Decimal | None = None
    lines_sum_amount: Decimal | None = None
    difference_amount: Decimal | None = None
    tolerance_amount: Decimal | None = None
    version_refs: list[str] = Field(default_factory=list[str])
    contradiction_evidence_ids: list[str] = Field(default_factory=list[str])


class AdjustmentPayload(_Payload):
    bidder_id: str
    baseline_line_id: str
    bucket: Bucket
    currency: str
    plug_basis: PlugBasis | None = None
    low_amount: Decimal | None = None
    high_amount: Decimal | None = None
    plug_band_low_pct: Decimal | None = None
    plug_band_high_pct: Decimal | None = None
    basis_evidence_ids: list[str] = Field(default_factory=list[str])
    decision_ref: str | None = None
    adds_scope: bool = True
    computation_id: str


class LeveledRangePayload(_Payload):
    bidder_id: str
    currency: str
    bidder_state: BidderState
    holds: list[HoldReason] = Field(default_factory=list[HoldReason])
    base_price_amount: Decimal
    stated_adjustment_amount: Decimal
    estimated_adjustment_low_amount: Decimal
    estimated_adjustment_high_amount: Decimal
    unpriced_line_count: int
    leveled_low_amount: Decimal
    leveled_high_amount: Decimal
    range_open: bool
    adjustment_finding_ids: list[str] = Field(default_factory=list[str])
    computation_id: str


class CommercialRiskPayload(_Payload):
    bidder_id: str
    c_code: CommercialCode
    severity_basis: str
    term_ids: list[str] = Field(default_factory=list[str])
    fields: TermFields = Field(default_factory=TermFields)
    exposure_basis: ExposureBasis | None = None
    escalation_index_series_id: str | None = None
    proxy: bool = False
    proxy_basket: list[dict[str, Any]] | None = None
    exposure_horizon_months: int | None = None
    index_values_preliminary: bool = False
    index_value_suspect: bool = False
    exposure_low_amount: Decimal | None = None
    exposure_trend_amount: Decimal | None = None
    exposure_high_amount: Decimal | None = None
    snapshot_id: str | None = None
    computation_id: str | None = None


class ValidityCountdownPayload(_Payload):
    bidder_id: str
    valid_until_date: date | None
    validity_days: int | None
    validity_day_basis: ValidityDayBasis
    days_remaining_at_as_of: int | None
    days_remaining_at_award: int | None
    expired_at_award: bool
    warn: bool
    as_of: date
    expected_award_date: date | None


class PriceScreenPayload(_Payload):
    bidder_id: str
    screen_id: ScreenId
    baseline_line_id: str | None = None
    benchmark_kind: BenchmarkKind
    benchmark_n: int
    distance_pct: Decimal
    threshold: Decimal
    fired: bool
    computation_id: str


class PossibleMaterialDeviationPayload(_Payload):
    bidder_id: str
    source_rule: Literal["BL-4", "BL-14"]
    category: str
    term_ids: list[str]
    procurement_mode: ProcurementMode


class PairOrder(OpenModel):
    lower_bidder_id: str
    higher_bidder_id: str
    relation: Literal["rank_conditional", "too_close_to_call", "cannot_rank"]
    separation_margin_amount: Decimal | None = None
    reasons: list[str] = Field(default_factory=list[str])


class OrderingStatementPayload(_Payload):
    ordering: Ordering
    pairs: list[PairOrder] = Field(default_factory=list[PairOrder])
    rank_robust_to_commercial: bool | None = None
    conditions: list[dict[str, Any]] = Field(default_factory=lambda: list[dict[str, Any]]())
    blocking_finding_ids: list[str] = Field(default_factory=list[str])
    driving_finding_ids: list[str] = Field(default_factory=list[str])
    statement_priced: str | None = None


class BlInjectionTextPayload(_Payload):
    """Named BlInjectionTextPayload to avoid export collision with compliance."""

    bidder_id: str
    document_id: str
    locator: Locator
    quote: Annotated[str, Field(max_length=200)]
    pattern_id: str


class ClarificationDraftPayload(_Payload):
    bidder_id: str
    issue_finding_id: str
    template_id: str
    template_set_version: str
    question_text: Annotated[str, Field(max_length=500)]
    cg2_pass: bool
    cg3_flag: bool
    rewrites_used: int
    status: Literal["draft", "dropped_after_rewrite"] = "draft"


class IsolationCheckPayload(OpenModel):
    step_id: str
    bidder_id: str
    scope_ids_read: list[str]
    violation: bool


PAYLOAD_MODELS: dict[str, type[_Payload]] = {
    "baseline_line": BaselineLinePayload,
    "baseline_conflict": BaselineConflictPayload,
    "document_currency": DocumentCurrencyPayload,
    "bid_intake": BidIntakePayload,
    "line_mapping": LineMappingPayload,
    "exclusion": TermPayload,
    "condition": TermPayload,
    "qualification": TermPayload,
    "delivery_claim": DeliveryClaimPayload,
    "entity_unresolved": EntityUnresolvedPayload,
    "arithmetic_conflict": ArithmeticConflictPayload,
    "adjustment": AdjustmentPayload,
    "leveled_range": LeveledRangePayload,
    "commercial_risk": CommercialRiskPayload,
    "validity_countdown": ValidityCountdownPayload,
    "price_screen": PriceScreenPayload,
    "possible_material_deviation": PossibleMaterialDeviationPayload,
    "ordering_statement": OrderingStatementPayload,
    "injection_text": BlInjectionTextPayload,
    "clarification_draft": ClarificationDraftPayload,
}

SUBJECT_FAMILY: dict[str, str] = {
    "baseline_line": "baseline_line",
    "baseline_conflict": "baseline_conflict",
    "document_currency": "bidder_addenda",
    "bid_intake": "bidder_intake",
    "line_mapping": "bidder_line",
    "exclusion": "bidder_clause",
    "condition": "bidder_clause",
    "qualification": "bidder_clause",
    "delivery_claim": "bidder_item_delivery",
    "entity_unresolved": "bidder_entity",
    "arithmetic_conflict": "bidder_arithmetic",
    "adjustment": "bidder_adjustment",
    "leveled_range": "bidder_range",
    "commercial_risk": "bidder_commercial",
    "validity_countdown": "bidder_validity",
    "price_screen": "bidder_screen",
    "possible_material_deviation": "bidder_deviation",
    "ordering_statement": "package_ordering",
    "injection_text": "bidder_document",
    "clarification_draft": "bidder_question",
}

PRICE_FIELD_SPECS: dict[str, PriceFieldSpec] = {
    "leveled_range": PriceFieldSpec(
        finding_type="leveled_range",
        value_fields=(
            "base_price_amount",
            "stated_adjustment_amount",
            "estimated_adjustment_low_amount",
            "estimated_adjustment_high_amount",
            "leveled_low_amount",
            "leveled_high_amount",
        ),
        payload_fields=(
            "base_price_amount",
            "stated_adjustment_amount",
            "estimated_adjustment_low_amount",
            "estimated_adjustment_high_amount",
            "leveled_low_amount",
            "leveled_high_amount",
        ),
        evidence_quotes=True,
    ),
    "adjustment": PriceFieldSpec(
        finding_type="adjustment",
        value_fields=(
            "base_price_amount",
            "stated_adjustment_amount",
            "estimated_adjustment_low_amount",
            "estimated_adjustment_high_amount",
            "adjustment_low_amount",
            "adjustment_high_amount",
        ),
        payload_fields=("low_amount", "high_amount"),
        evidence_quotes=True,
    ),
    "commercial_risk": PriceFieldSpec(
        finding_type="commercial_risk",
        value_fields=("exposure_low_amount", "exposure_trend_amount", "exposure_high_amount"),
        payload_fields=("exposure_low_amount", "exposure_trend_amount", "exposure_high_amount"),
        evidence_quotes=False,
    ),
    "price_screen": PriceFieldSpec(
        finding_type="price_screen",
        value_fields=("distance_pct",),
        payload_fields=("distance_pct",),
        evidence_quotes=False,
    ),
    "arithmetic_conflict": PriceFieldSpec(
        finding_type="arithmetic_conflict",
        value_fields=("stated_total_amount", "lines_sum_amount", "difference_amount"),
        payload_fields=(
            "stated_total_amount",
            "lines_sum_amount",
            "difference_amount",
            "tolerance_amount",
        ),
        evidence_quotes=True,
    ),
    "ordering_statement": PriceFieldSpec(
        finding_type="ordering_statement",
        value_fields=("separation_margin_amount",),
        payload_fields=("statement_priced", "pairs"),
        evidence_quotes=False,
    ),
}

for _ftype in get_args(BlFindingType):
    _spec = PRICE_FIELD_SPECS.get(_ftype) or PriceFieldSpec(finding_type=_ftype)
    PRICE_FIELD_SPECS.setdefault(_ftype, _spec)
    register_price_fields(_spec)

DOMAIN_EVENTS: dict[str, type[OpenModel]] = {
    "isolation_check": IsolationCheckPayload,
}
register_domain_events(SPECIALIST_ID, DOMAIN_EVENTS)
