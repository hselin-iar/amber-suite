"""Schedule & delivery risk task, payload, decision, and event contracts (DOC3 §P.2)."""

from __future__ import annotations

import hashlib
import re
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, ClassVar, Literal, Self, cast, get_args

from pydantic import Field, field_validator, model_validator

from amber.core.contract.base import (
    DocumentId,
    EvidenceId,
    FindingId,
    OpenModel,
    ResultId,
    StrictModel,
)
from amber.core.contract.decisions import register_decision_payload
from amber.core.contract.finding import Value
from amber.core.contract.registries import DecisionKind
from amber.core.contract.shared_types import (
    BID_CLOCK_PHRASE_TO_CLOCK_START,
    BidClockPhrase,
    ClockStart,
    EquipmentClass,
    MilestoneEvent,
    Region,
)
from amber.core.contract.tasks.vendor_discovery import TradeCode

__all__ = [
    "COMPLIANCE_TOUCHING",
    "DATE_HELD_CONSTRAINTS",
    "DOMAIN_EVENTS",
    "HARD_CONSTRAINTS",
    "PAYLOAD_MODELS",
    "SCHEDULE_RISK_DEFAULT_SEVERITY",
    "SPECIALIST_ID",
    "SUBJECT_FAMILY",
    "TOOL_PREFIX",
    "TOOL_TASKS",
    "VALUE_FIELDS",
    "WEAK_LINK_BASES",
    "ActualDate",
    "AssessDeliveryRiskTask",
    "ChainStage",
    "CheckPayload",
    "CheckResultCode",
    "CheckScheduleHealthTask",
    "ColumnBasis",
    "CommitmentStatus",
    "ConflictOutcome",
    "ConstraintType",
    "CpmCrossCheckPayload",
    "CpmCrosscheckEvent",
    "DateConflictPayload",
    "DeliveryItem",
    "DeliveryRiskClassPayload",
    "DocumentTextInstructionPayload",
    "FinishEffectPayload",
    "FinishPercentile",
    "ForecastAvailablePayload",
    "ForecastBasis",
    "HealthStatus",
    "ItemLinkPayload",
    "ItemRating",
    "ItemUnlinkedPayload",
    "LagCalendar",
    "LinkBasis",
    "LinkCandidate",
    "LinkConfirmationDecision",
    "LinkStatus",
    "LogicCyclePayload",
    "MilestonePairView",
    "MitigationCode",
    "MitigationOptionPayload",
    "NeedByOverride",
    "NeedByPayload",
    "ProcurementChainPayload",
    "ProgressedMode",
    "RatingUnit",
    "ReaderId",
    "RiskAnalysisPayload",
    "RiskClass",
    "RunDeliveryScenariosTask",
    "ScenarioInput",
    "ScenarioResultPayload",
    "ScheduleFormat",
    "ScheduleHealthPayload",
    "ScheduleReadPayload",
    "ScheduleRiskFindingType",
    "SlackRangePayload",
    "StageRow",
    "StaleInputPayload",
    "TotalFloatMode",
    "default_risk_seed",
    "register_schedule_risk_decisions",
]

SPECIALIST_ID: Literal["schedule_delivery_risk"] = "schedule_delivery_risk"
TOOL_PREFIX = "schedule_risk."

ScheduleFormat = Literal["XER", "MSPDI", "PMXML", "CSV", "MPP"]
ReaderId = Literal["mpxj", "csv"]
FinishPercentile = Literal["p50", "p80"]
CheckResultCode = Literal["pass", "flag", "skipped"]
RatingUnit = Literal["kVA", "MVA", "kW", "MW", "ton_refrigeration", "A"]
ColumnBasis = Literal["percentile", "claim_range"]
ForecastBasis = Literal["lead_time", "bid_claim", "po_log", "schedule_only", "human_range"]
CommitmentStatus = Literal["prediction_not_commitment"]


class ConstraintType(StrEnum):
    AS_SOON_AS_POSSIBLE = "AS_SOON_AS_POSSIBLE"
    AS_LATE_AS_POSSIBLE = "AS_LATE_AS_POSSIBLE"
    START_NO_EARLIER_THAN = "START_NO_EARLIER_THAN"
    START_NO_LATER_THAN = "START_NO_LATER_THAN"
    FINISH_NO_EARLIER_THAN = "FINISH_NO_EARLIER_THAN"
    FINISH_NO_LATER_THAN = "FINISH_NO_LATER_THAN"
    START_ON = "START_ON"
    FINISH_ON = "FINISH_ON"
    MUST_START_ON = "MUST_START_ON"
    MUST_FINISH_ON = "MUST_FINISH_ON"


HARD_CONSTRAINTS: frozenset[ConstraintType] = frozenset(
    {
        ConstraintType.MUST_START_ON,
        ConstraintType.MUST_FINISH_ON,
        ConstraintType.START_NO_LATER_THAN,
        ConstraintType.FINISH_NO_LATER_THAN,
    }
)
DATE_HELD_CONSTRAINTS: frozenset[ConstraintType] = frozenset(
    {
        ConstraintType.START_NO_EARLIER_THAN,
        ConstraintType.START_ON,
        ConstraintType.FINISH_ON,
        ConstraintType.FINISH_NO_EARLIER_THAN,
    }
)


class LagCalendar(StrEnum):
    predecessor = "predecessor"
    successor = "successor"
    twenty_four_hour = "twenty_four_hour"
    project_default = "project_default"


class ProgressedMode(StrEnum):
    retained_logic = "retained_logic"
    progress_override = "progress_override"
    actual_dates = "actual_dates"


class TotalFloatMode(StrEnum):
    finish = "finish"
    start = "start"
    smallest = "smallest"


class ChainStage(StrEnum):
    SUBMITTAL_PREP = "SUBMITTAL_PREP"
    SUBMITTAL_REVIEW = "SUBMITTAL_REVIEW"
    APPROVAL = "APPROVAL"
    RELEASE_PO = "RELEASE_PO"
    FABRICATION = "FABRICATION"
    FAT = "FAT"
    SHIP = "SHIP"
    DELIVER = "DELIVER"
    RECEIVE_INSPECT = "RECEIVE_INSPECT"
    SET = "SET"


class RiskClass(StrEnum):
    can_delay_finish = "can_delay_finish"
    watch = "watch"
    no_impact_current_logic = "no_impact_current_logic"
    cannot_determine = "cannot_determine"


class HealthStatus(StrEnum):
    usable = "usable"
    restricted = "restricted"
    unusable = "unusable"


class LinkBasis(StrEnum):
    caller_supplied = "caller_supplied"
    activity_code_match = "activity_code_match"
    spec_section_match = "spec_section_match"
    submittal_register_ref = "submittal_register_ref"
    wbs_and_name = "wbs_and_name"
    activity_note_ref = "activity_note_ref"
    logic_neighbour = "logic_neighbour"
    name_similarity_only = "name_similarity_only"
    model_inference = "model_inference"


WEAK_LINK_BASES: frozenset[LinkBasis] = frozenset(
    {LinkBasis.name_similarity_only, LinkBasis.model_inference}
)


class LinkStatus(StrEnum):
    proposed = "proposed"
    confirmed_by_caller = "confirmed_by_caller"
    confirmed_by_human = "confirmed_by_human"


class MitigationCode(StrEnum):
    EARLY_SUBMITTAL = "EARLY_SUBMITTAL"
    PARALLEL_REVIEW_REQUEST = "PARALLEL_REVIEW_REQUEST"
    EARLY_RELEASE_LONG_LEAD = "EARLY_RELEASE_LONG_LEAD"
    EXPEDITE_FABRICATION = "EXPEDITE_FABRICATION"
    EXPEDITED_FREIGHT = "EXPEDITED_FREIGHT"
    ALTERNATE_SOURCE = "ALTERNATE_SOURCE"
    ALTERNATE_PRODUCT = "ALTERNATE_PRODUCT"
    RESEQUENCE_DOWNSTREAM = "RESEQUENCE_DOWNSTREAM"
    TEMPORARY_POWER_OR_RENTAL = "TEMPORARY_POWER_OR_RENTAL"
    SPLIT_DELIVERY = "SPLIT_DELIVERY"
    ACCEPT_RISK_WITH_DECISION_DATE = "ACCEPT_RISK_WITH_DECISION_DATE"


COMPLIANCE_TOUCHING: frozenset[MitigationCode] = frozenset(
    {
        MitigationCode.ALTERNATE_PRODUCT,
        MitigationCode.ALTERNATE_SOURCE,
        MitigationCode.EARLY_SUBMITTAL,
        MitigationCode.PARALLEL_REVIEW_REQUEST,
        MitigationCode.SPLIT_DELIVERY,
        MitigationCode.RESEQUENCE_DOWNSTREAM,
    }
)

ScheduleRiskFindingType = Literal[
    "schedule_read",
    "schedule_health",
    "dcma_check",
    "procurement_check",
    "cpm_cross_check",
    "logic_cycle",
    "item_link",
    "item_unlinked",
    "procurement_chain",
    "need_by_date",
    "forecast_available",
    "slack_range",
    "finish_effect",
    "delivery_risk_class",
    "scenario_result",
    "risk_analysis",
    "date_conflict",
    "stale_input",
    "mitigation_option",
    "document_text_instruction",
]

SCHEDULE_RISK_DEFAULT_SEVERITY: dict[str, Literal["info", "review", "blocking"]] = {
    "schedule_read": "info",
    "schedule_health": "info",
    "dcma_check": "info",
    "procurement_check": "info",
    "cpm_cross_check": "info",
    "logic_cycle": "blocking",
    "item_link": "info",
    "item_unlinked": "review",
    "procurement_chain": "info",
    "need_by_date": "info",
    "forecast_available": "info",
    "slack_range": "info",
    "finish_effect": "info",
    "delivery_risk_class": "info",
    "scenario_result": "info",
    "risk_analysis": "info",
    "date_conflict": "review",
    "stale_input": "review",
    "mitigation_option": "review",
    "document_text_instruction": "blocking",
}


class ItemRating(StrictModel):
    value: Decimal = Field(gt=0)
    unit: RatingUnit


class ActualDate(StrictModel):
    event: MilestoneEvent
    date: date
    evidence_id: EvidenceId


class NeedByOverride(StrictModel):
    item_id: str
    date: date
    evidence_id: EvidenceId


class DeliveryItem(StrictModel):
    item_id: str
    description: Annotated[str, Field(max_length=300)] | None = None
    spec_section: str | None = None
    equipment_class: EquipmentClass | None = None
    product_id: str | None = None
    quantity: Annotated[int, Field(ge=1)] | None = None
    rating: ItemRating | None = None
    ship_to_region: Region | None = None
    trade_code: TradeCode | None = None
    long_lead: bool | None = None
    activity_refs: Annotated[list[str], Field(max_length=10)] = Field(default_factory=list[str])
    procurement_log_document_ids: Annotated[list[DocumentId], Field(max_length=10)] = Field(
        default_factory=list[DocumentId]
    )
    submittal_id: str | None = None
    lead_time_result_id: ResultId | None = None
    compliance_result_id: ResultId | None = None
    requirement_set_id: str | None = None
    actual_dates: Annotated[list[ActualDate], Field(max_length=10)] = Field(
        default_factory=list[ActualDate]
    )
    candidate_document_ids: Annotated[list[DocumentId], Field(max_length=5)] = Field(
        default_factory=list[DocumentId]
    )
    candidate_product_id: str | None = None

    @field_validator("spec_section")
    @classmethod
    def _six_digits(cls, v: str | None) -> str | None:
        if v is None:
            return None
        stripped = re.sub(r"[\s.]+", "", v)
        if not re.fullmatch(r"\d{6}", stripped):
            raise ValueError("spec_section must normalize to 6 digits")
        return stripped

    @field_validator("activity_refs")
    @classmethod
    def _unique_refs(cls, v: list[str]) -> list[str]:
        if len(set(v)) != len(v):
            raise ValueError("activity_refs must not contain duplicate entries")
        return v


class _ScheduleInputs(StrictModel):
    schedule_document_id: DocumentId | None = None
    schedule_version_id: str | None = None
    data_date_override: date | None = None
    data_date_override_decision_ref: str | None = None
    project_finish_activity_ref: str | None = None
    xer_project_selector: str | None = None
    stale_after_days: Annotated[int, Field(ge=1, le=365)] | None = None

    @model_validator(mode="after")
    def _override_needs_decision(self) -> Self:
        if self.data_date_override is not None and not self.data_date_override_decision_ref:
            raise ValueError("data_date_override requires data_date_override_decision_ref")
        return self


class CheckScheduleHealthTask(_ScheduleInputs):
    pass


class _DeliveryInputs(_ScheduleInputs):
    need_by_date: date | None = None
    need_by_override: Annotated[list[NeedByOverride], Field(max_length=50)] = Field(
        default_factory=list[NeedByOverride]
    )
    run_risk_analysis: bool | None = None
    risk_iterations: Annotated[int, Field(ge=100, le=10_000)] | None = None
    risk_seed: int | None = None
    near_critical_threshold_working_days: Annotated[int, Field(ge=0, le=100)] | None = None


class AssessDeliveryRiskTask(_DeliveryInputs):
    items: Annotated[list[DeliveryItem], Field(min_length=1, max_length=50)]

    @model_validator(mode="after")
    def _unique_item_ids(self) -> Self:
        item_ids = [item.item_id for item in self.items]
        if len(set(item_ids)) != len(item_ids):
            raise ValueError("items[].item_id must be unique")
        known = set(item_ids)
        for override in self.need_by_override:
            if override.item_id not in known:
                raise ValueError(f"need_by_override item_id {override.item_id!r} not in items")
        return self


class ScenarioInput(StrictModel):
    scenario_label: Annotated[str, Field(pattern=r"^[A-Za-z0-9_]{1,24}$")]
    item_id: str
    company_id: str | None = None
    delivery_weeks_low: Annotated[Decimal, Field(ge=0, le=520)] | None = None
    delivery_weeks_high: Annotated[Decimal, Field(ge=0, le=520)] | None = None
    delivery_clock_start: ClockStart | None = None
    delivery_clock_phrase: BidClockPhrase | None = None
    delivery_date: date | None = None
    delivery_evidence_id: EvidenceId
    delivery_finding_id: FindingId | None = None
    award_by_date: date | None = None

    @model_validator(mode="before")
    @classmethod
    def _accept_phrase_form(cls, data: object) -> object:
        if not isinstance(data, dict):
            return data
        fields = cast("dict[str, object]", data)
        raw = fields.get("delivery_clock_start")
        if raw not in get_args(BidClockPhrase):
            return fields
        phrase = cast("BidClockPhrase", raw)
        if fields.get("delivery_clock_phrase") not in (None, phrase):
            raise ValueError("Conflicting delivery_clock_phrase values")
        return {
            **fields,
            "delivery_clock_phrase": phrase,
            "delivery_clock_start": BID_CLOCK_PHRASE_TO_CLOCK_START[phrase],
        }

    @model_validator(mode="after")
    def _weeks_or_date(self) -> Self:
        has_weeks = self.delivery_weeks_low is not None or self.delivery_weeks_high is not None
        has_all_weeks = self.delivery_weeks_low is not None and self.delivery_weeks_high is not None
        has_date = self.delivery_date is not None
        if has_weeks and not has_all_weeks:
            raise ValueError("delivery_weeks_low and delivery_weeks_high must be provided together")
        if has_all_weeks == has_date:
            raise ValueError("Provide either (delivery_weeks_low and high) or delivery_date")
        if (
            self.delivery_weeks_low is not None
            and self.delivery_weeks_high is not None
            and self.delivery_weeks_low > self.delivery_weeks_high
        ):
            raise ValueError("delivery_weeks_low must not exceed delivery_weeks_high")
        if has_all_weeks and self.delivery_clock_start is None:
            object.__setattr__(self, "delivery_clock_start", "UNKNOWN")
        return self


class RunDeliveryScenariosTask(_DeliveryInputs):
    items: Annotated[list[DeliveryItem], Field(max_length=50)] = Field(
        default_factory=list[DeliveryItem]
    )
    scenarios: Annotated[list[ScenarioInput], Field(min_length=1, max_length=20)]

    @model_validator(mode="after")
    def _unique_pairs(self) -> Self:
        pairs = [(s.scenario_label, s.item_id) for s in self.scenarios]
        if len(set(pairs)) != len(pairs):
            raise ValueError("(scenario_label, item_id) pairs must be unique")
        if self.items:
            known = {item.item_id for item in self.items}
            if len(known) != len(self.items):
                raise ValueError("items[].item_id must be unique")
            for scenario in self.scenarios:
                if scenario.item_id not in known:
                    raise ValueError(f"scenario item_id {scenario.item_id!r} not in items")
        return self


TOOL_TASKS: dict[str, type[StrictModel]] = {
    "schedule_risk.check_schedule_health": CheckScheduleHealthTask,
    "schedule_risk.assess_delivery_risk": AssessDeliveryRiskTask,
    "schedule_risk.run_delivery_scenarios": RunDeliveryScenariosTask,
}

VALUE_FIELDS: dict[str, tuple[str, ...]] = {
    "schedule_read": (
        "activity_count",
        "relationship_count",
        "calendar_count",
        "data_date",
        "format",
        "reader",
        "lag_calendar_setting",
        "progressed_activities_setting",
    ),
    "schedule_health": ("health_status", "flagged_check_ids", "restrict_reasons"),
    "dcma_check": (
        "check_id",
        "metric_value",
        "threshold",
        "flagged",
        "count",
        "denominator",
        "result",
    ),
    "procurement_check": (
        "check_id",
        "metric_value",
        "threshold",
        "flagged",
        "count",
        "denominator",
        "result",
    ),
    "cpm_cross_check": ("max_abs_diff_working_days", "reference"),
    "logic_cycle": ("cycle_activity_refs",),
    "item_link": ("item_id", "activity_ref", "chain_stage", "link_basis", "link_status"),
    "item_unlinked": ("item_id", "chain_stage"),
    "procurement_chain": ("item_id",),
    "need_by_date": (
        "item_id",
        "need_by_date",
        "controlling_activity_ref",
        "total_float_working_days",
    ),
    "forecast_available": (
        "item_id",
        "p10_date",
        "p50_date",
        "p80_date",
        "basis",
        "commitment_status",
        "p10_days",
        "p50_days",
        "p80_days",
        "milestone_pair",
    ),
    "slack_range": ("item_id", "slack_p50_working_days", "slack_p80_working_days"),
    "finish_effect": (
        "item_id",
        "delay_inserted_working_days",
        "finish_shift_working_days",
        "percentile",
    ),
    "delivery_risk_class": ("item_id", "risk_class", "rule_ids", "decision_date"),
    "scenario_result": (
        "scenario_label",
        "item_id",
        "risk_class",
        "finish_shift_p50_wd",
        "finish_shift_p80_wd",
        "clock_start_used",
        "prequal_screen_result",
        "prequal_valid_until",
        "prequal_notice_finding_ids",
    ),
    "risk_analysis": (
        "finish_p50_date",
        "finish_p80_date",
        "iterations",
        "seed",
        "criticality_index",
        "sensitivity_delta_p80_wd",
    ),
    "date_conflict": ("item_id", "field", "value_a", "value_b"),
    "stale_input": ("input_ref", "age_days", "limit_days"),
    "mitigation_option": (
        "item_id",
        "option_code",
        "expected_effect_working_days",
        "tradeoffs",
        "owner_role",
        "requires_compliance_check",
        "requires_human_decision",
    ),
    "document_text_instruction": ("document_id", "activity_ref", "field"),
}


class _Payload(OpenModel):
    _finding_type: ClassVar[str]

    def to_values(self, evidence_for: dict[str, list[EvidenceId]]) -> list[Value]:
        dumped = self.model_dump(mode="json")
        fields = VALUE_FIELDS[self._finding_type]
        return [
            Value(
                field=field,
                value=dumped.get(field),
                evidence_ids=evidence_for.get(field, []),
                status="missing" if dumped.get(field) is None else "ok",
            )
            for field in fields
        ]


class MilestonePairView(OpenModel):
    start_event: MilestoneEvent
    end_event: MilestoneEvent
    calendar: Literal["CALENDAR_DAYS", "WORKING_DAYS"]
    calendar_id: str | None = None


class ScheduleReadPayload(_Payload):
    _finding_type: ClassVar[str] = "schedule_read"

    schedule_version_id: str
    activity_count: int
    relationship_count: int
    calendar_count: int
    data_date: date
    format: ScheduleFormat
    reader: ReaderId
    mpxj_version: str | None = None
    lag_calendar_setting: LagCalendar
    progressed_activities_setting: ProgressedMode
    total_float_mode: TotalFloatMode
    baseline_present: bool
    project_short_name: str | None = None
    project_finish_ref: str
    parse_warnings: list[str] = Field(default_factory=list[str])
    reader_agreement: bool


class ScheduleHealthPayload(_Payload):
    _finding_type: ClassVar[str] = "schedule_health"

    health_status: HealthStatus
    flagged_check_ids: list[str]
    restrict_reasons: list[str]
    schedule_version_id: str
    data_date: date


class CheckPayload(_Payload):
    _finding_type: ClassVar[str] = "dcma_check"

    check_id: str
    metric_value: Decimal | None
    threshold: Decimal | None
    flagged: bool
    count: int | None
    denominator: int | None
    activity_refs: Annotated[list[str], Field(max_length=20)] = Field(default_factory=list[str])
    activity_refs_cursor: str | None = None
    result: CheckResultCode
    skip_reason: str | None = None

    def to_values(self, evidence_for: dict[str, list[EvidenceId]]) -> list[Value]:
        kind = "procurement_check" if self.check_id.startswith("PC-") else "dcma_check"
        dumped = self.model_dump(mode="json")
        return [
            Value(
                field=field,
                value=dumped.get(field),
                evidence_ids=evidence_for.get(field, []),
                status="missing" if dumped.get(field) is None else "ok",
            )
            for field in VALUE_FIELDS[kind]
        ]


class CpmCrossCheckPayload(_Payload):
    _finding_type: ClassVar[str] = "cpm_cross_check"

    max_abs_diff_working_days: int
    mismatched_activity_refs: Annotated[list[str], Field(max_length=20)] = Field(
        default_factory=list[str]
    )
    reference: Literal["mpxj_primavera", "mpxj_microsoft", "file_dates"]
    computation_id: str
    reference_computation_id: str | None = None
    compared_count: int


class LogicCyclePayload(_Payload):
    _finding_type: ClassVar[str] = "logic_cycle"

    cycle_activity_refs: list[str]
    cycle_key: str


class LinkCandidate(OpenModel):
    activity_ref: str
    score: Decimal
    basis: LinkBasis


class ItemLinkPayload(_Payload):
    _finding_type: ClassVar[str] = "item_link"

    item_id: str
    activity_ref: str
    chain_stage: ChainStage
    link_basis: LinkBasis
    link_status: LinkStatus
    alternate_activity_refs: list[str] = Field(default_factory=list[str])
    agreement: Decimal | None = None
    decision_ref: str | None = None


class ItemUnlinkedPayload(_Payload):
    _finding_type: ClassVar[str] = "item_unlinked"

    item_id: str
    candidates: Annotated[list[LinkCandidate], Field(max_length=5)] = Field(
        default_factory=list[LinkCandidate]
    )
    reason: Literal[
        "no_match",
        "constraint_only",
        "loe_or_summary_only",
        "no_linking_text",
        "ambiguous_equal",
    ]
    chain_stage: Literal["DELIVER"] = "DELIVER"


class StageRow(OpenModel):
    stage: ChainStage
    activity_ref: str | None = None
    duration_working_days: Decimal
    duration_p80_working_days: Decimal | None = None
    source: Literal["schedule", "lead_time", "compliance", "assumption"]
    source_ref: str | None = None
    source_p50_days: int | None = None
    source_p80_days: int | None = None
    source_calendar: Literal["CALENDAR_DAYS", "WORKING_DAYS"] | None = None


class ProcurementChainPayload(_Payload):
    _finding_type: ClassVar[str] = "procurement_chain"

    item_id: str
    stages: list[StageRow]
    gaps: list[ChainStage] = Field(default_factory=list[ChainStage])
    lead_time_result_id: str | None = None
    lead_time_finding_id: str | None = None
    milestone_pair: MilestonePairView | None = None
    single_bar: bool = False


class NeedByPayload(_Payload):
    _finding_type: ClassVar[str] = "need_by_date"

    item_id: str
    need_by_date: date
    controlling_activity_ref: str
    total_float_working_days: int
    basis: Literal["set_late_start", "deliver_late_finish", "override"]
    schedule_version_id: str
    data_date: date
    computation_id: str


class ForecastAvailablePayload(_Payload):
    _finding_type: ClassVar[str] = "forecast_available"

    item_id: str
    scenario_label: str | None = None
    clock_start_used: ClockStart | None = None
    p10_date: date | None = None
    p50_date: date
    p80_date: date
    basis: ForecastBasis
    commitment_status: CommitmentStatus = "prediction_not_commitment"
    column_basis: ColumnBasis = "percentile"
    p10_days: int | None = None
    p50_days: int | None = None
    p80_days: int | None = None
    milestone_pair: MilestonePairView | None = None
    lead_time_result_id: str | None = None
    rr_probability: Decimal | None = None
    rr_basis: str | None = None
    extra_cycle_calendar_days: int | None = None
    deterministic: bool = False


class SlackRangePayload(_Payload):
    _finding_type: ClassVar[str] = "slack_range"

    item_id: str
    scenario_label: str | None = None
    slack_p50_working_days: int
    slack_p80_working_days: int


class FinishEffectPayload(_Payload):
    _finding_type: ClassVar[str] = "finish_effect"

    item_id: str
    scenario_label: str | None = None
    delay_inserted_working_days: int
    finish_shift_working_days: int
    percentile: FinishPercentile
    driving_path_activity_refs: Annotated[list[str], Field(max_length=40)] = Field(
        default_factory=list[str]
    )
    computation_id: str
    base_computation_id: str


class DeliveryRiskClassPayload(_Payload):
    _finding_type: ClassVar[str] = "delivery_risk_class"

    item_id: str
    risk_class: RiskClass
    rule_ids: list[str]
    decision_date: date | None = None
    decision_note: str | None = None
    weakest_link_status: LinkStatus | None = None
    held_class: RiskClass | None = None
    withheld_by: str | None = None


class ScenarioResultPayload(_Payload):
    _finding_type: ClassVar[str] = "scenario_result"

    scenario_label: str
    item_id: str
    risk_class: RiskClass
    delivery_evidence_id: EvidenceId
    finish_shift_p50_wd: int | None
    finish_shift_p80_wd: int | None
    clock_start_used: ClockStart
    clock_variant: Literal["stated", "assumed_alternative"] = "stated"
    column_basis: ColumnBasis = "claim_range"
    need_by_date: date | None = None
    avail_p50_date: date | None = None
    avail_p80_date: date | None = None
    claim_outside_lead_time_range: bool | None = None
    company_id: str | None = None
    prequal_screen_result: (
        Literal["criteria_met", "flagged", "criterion_failed", "insufficient_evidence"] | None
    ) = None
    prequal_valid_until: date | None = None
    prequal_notice_finding_ids: list[str] = Field(default_factory=list[str])
    rule_ids: list[str] = Field(default_factory=list[str])


class RiskAnalysisPayload(_Payload):
    _finding_type: ClassVar[str] = "risk_analysis"

    finish_p50_date: date
    finish_p80_date: date
    iterations: int
    seed: int
    criticality_index: dict[str, Decimal]
    sensitivity_delta_p80_wd: int
    shape_sensitive: bool
    computation_id: str
    scenario_label: str | None = None
    method: Literal["sra_lognormal_2q"] = "sra_lognormal_2q"


class ConflictOutcome(OpenModel):
    source: str
    need_by_date: date | None
    risk_class: RiskClass
    finish_shift_p50_wd: int | None
    finish_shift_p80_wd: int | None


class DateConflictPayload(_Payload):
    _finding_type: ClassVar[str] = "date_conflict"

    item_id: str
    field: Literal[
        "need_by_date",
        "po_date",
        "approval_date",
        "delivery_date",
        "lead_time_pair",
    ]
    value_a: str
    value_b: str
    evidence_ids_a: list[EvidenceId]
    evidence_ids_b: list[EvidenceId]
    outcomes: list[ConflictOutcome] = Field(default_factory=list[ConflictOutcome])
    difference_working_days: int | None = None


class StaleInputPayload(_Payload):
    _finding_type: ClassVar[str] = "stale_input"

    input_ref: str
    age_days: int
    limit_days: int
    input_kind: Literal[
        "schedule",
        "lead_time_result",
        "po_log_newer_than_schedule",
        "compliance_result",
    ]


class MitigationOptionPayload(_Payload):
    _finding_type: ClassVar[str] = "mitigation_option"

    item_id: str
    option_code: MitigationCode
    expected_effect_working_days: int | None = None
    tradeoffs: Annotated[list[Annotated[str, Field(max_length=200)]], Field(max_length=3)]
    owner_role: str
    requires_compliance_check: bool
    requires_human_decision: Literal[True] = True
    what_if_computation_id: str | None = None


class DocumentTextInstructionPayload(_Payload):
    _finding_type: ClassVar[str] = "document_text_instruction"

    document_id: DocumentId
    activity_ref: str | None = None
    field: str
    quote: Annotated[str, Field(max_length=200)]


class LinkConfirmationDecision(StrictModel):
    item_id: str
    chain_stage: ChainStage
    activity_ref: str
    schedule_version_id: str
    rationale: Annotated[str, Field(max_length=300)] | None = None


def register_schedule_risk_decisions() -> None:
    """Register LinkConfirmationDecision (L-8) once the specialist runtime loads."""
    register_decision_payload(DecisionKind.LINK_CONFIRMATION, LinkConfirmationDecision)


PAYLOAD_MODELS: dict[str, type[_Payload]] = {
    "schedule_read": ScheduleReadPayload,
    "schedule_health": ScheduleHealthPayload,
    "dcma_check": CheckPayload,
    "procurement_check": CheckPayload,
    "cpm_cross_check": CpmCrossCheckPayload,
    "logic_cycle": LogicCyclePayload,
    "item_link": ItemLinkPayload,
    "item_unlinked": ItemUnlinkedPayload,
    "procurement_chain": ProcurementChainPayload,
    "need_by_date": NeedByPayload,
    "forecast_available": ForecastAvailablePayload,
    "slack_range": SlackRangePayload,
    "finish_effect": FinishEffectPayload,
    "delivery_risk_class": DeliveryRiskClassPayload,
    "scenario_result": ScenarioResultPayload,
    "risk_analysis": RiskAnalysisPayload,
    "date_conflict": DateConflictPayload,
    "stale_input": StaleInputPayload,
    "mitigation_option": MitigationOptionPayload,
    "document_text_instruction": DocumentTextInstructionPayload,
}

SUBJECT_FAMILY: dict[str, str] = {
    "schedule_read": "schedule_document",
    "schedule_health": "schedule_health",
    "dcma_check": "schedule_check",
    "procurement_check": "schedule_check",
    "cpm_cross_check": "cpm_crosscheck",
    "logic_cycle": "logic_cycle",
    "item_link": "item_stage_link",
    "item_unlinked": "item_stage_link",
    "procurement_chain": "item_chain",
    "need_by_date": "item_need_by",
    "forecast_available": "item_forecast",
    "slack_range": "item_slack",
    "finish_effect": "item_finish_effect",
    "delivery_risk_class": "item_class",
    "scenario_result": "scenario_item",
    "risk_analysis": "risk_run",
    "date_conflict": "item_date_field",
    "stale_input": "input_ref",
    "mitigation_option": "item_mitigation",
    "document_text_instruction": "schedule_field",
}


class CpmCrosscheckEvent(OpenModel):
    computation_id: str
    reference: str
    max_abs_diff_working_days: int
    mismatched_count: int


DOMAIN_EVENTS: dict[str, type[OpenModel]] = {"cpm_crosscheck": CpmCrosscheckEvent}


register_decision_payload(DecisionKind.LINK_CONFIRMATION, LinkConfirmationDecision)


def default_risk_seed(request_id: str) -> int:
    """First 8 hex characters of sha256(request_id) interpreted as an unsigned int."""
    return int(hashlib.sha256(request_id.encode("utf-8")).hexdigest()[:8], 16)
