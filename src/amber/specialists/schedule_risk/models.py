"""Internal domain and rule models for schedule_risk (DOC3 §P.3.1)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Literal

from amber.core.contract import Interval, MilestoneEvent
from amber.core.contract.tasks.schedule_risk import (
    ChainStage,
    CommitmentStatus,
    ConstraintType,
    ForecastBasis,
    HealthStatus,
    LagCalendar,
    LinkBasis,
    LinkStatus,
    MilestonePairView,
    ProgressedMode,
    ReaderId,
    RiskClass,
    ScheduleFormat,
    StageRow,
    TotalFloatMode,
)

__all__ = [
    "Activity",
    "ActualInput",
    "AnchorDate",
    "CheckRecord",
    "ClassDecision",
    "ClassFacts",
    "ComplianceView",
    "CpmResult",
    "ExpiryNotice",
    "HealthResult",
    "ItemEvaluation",
    "ItemFacts",
    "LeadTimeStage",
    "LeadTimeView",
    "LinkCandidateRecord",
    "LinkRecord",
    "LinkRecordSet",
    "MetricResult",
    "Override",
    "PairPlan",
    "PrequalView",
    "ProcurementChain",
    "RegisterRow",
    "Relationship",
    "RiskSummary",
    "RowRef",
    "RrAssumption",
    "RuleOutcome",
    "ScenarioClaim",
    "ScheduleModel",
    "WorkCalendar",
]


@dataclass(frozen=True)
class RowRef:
    table: str
    row_key: str
    ordinal: int
    field_cols: Mapping[str, int]


@dataclass(frozen=True)
class WorkCalendar:
    calendar_id: str
    name: str
    work_weekdays: frozenset[int]
    hours_per_day: Decimal
    exceptions: Mapping[date, bool]
    is_default: bool

    def is_working(self, d: date) -> bool:
        if d in self.exceptions:
            return self.exceptions[d]
        return d.weekday() in self.work_weekdays

    def add_workdays(self, d: date, n: int) -> date:
        if not self.work_weekdays and not any(self.exceptions.values()):
            raise ValueError(f"calendar {self.calendar_id!r} has no working days")
        cur = d
        if n == 0:
            while not self.is_working(cur):
                cur += timedelta(days=1)
            return cur
        step = 1 if n > 0 else -1
        remaining = abs(n)
        while remaining > 0:
            cur += timedelta(days=step)
            if self.is_working(cur):
                remaining -= 1
        return cur


@dataclass(frozen=True)
class Activity:
    activity_ref: str
    uid: str
    code: str
    name: str
    wbs_path: str
    activity_type: Literal["task", "start_milestone", "finish_milestone", "loe", "wbs_summary"]
    calendar_id: str | None
    original_duration_wd: Decimal
    remaining_duration_wd: Decimal
    actual_start: date | None
    actual_finish: date | None
    constraint_type: ConstraintType
    constraint_date: date | None
    secondary_constraint_type: ConstraintType | None
    secondary_constraint_date: date | None
    file_es: date | None
    file_ef: date | None
    file_ls: date | None
    file_lf: date | None
    file_total_float_wd: Decimal | None
    baseline_start: date | None
    baseline_finish: date | None
    notes_text: str
    row: RowRef


@dataclass(frozen=True)
class Relationship:
    pred_ref: str
    succ_ref: str
    type: Literal["FS", "SS", "FF", "SF"]
    lag_raw: Decimal
    lag_raw_unit: str
    lag_wd: Decimal
    lag_is_elapsed: bool
    lag_is_percent: bool
    row: RowRef


@dataclass(frozen=True)
class ScheduleModel:
    schedule_version_id: str
    document_id: str
    document_version_hash: str
    format: ScheduleFormat
    reader: ReaderId
    mpxj_version: str | None
    project_short_name: str | None
    data_date: date
    project_finish_ref: str
    baseline_present: bool
    lag_calendar: LagCalendar
    progressed_mode: ProgressedMode
    total_float_mode: TotalFloatMode
    activities: Mapping[str, Activity]
    relationships: tuple[Relationship, ...]
    calendars: Mapping[str, WorkCalendar]
    default_calendar_id: str
    parse_warnings: tuple[str, ...]
    raw_row_counts: Mapping[str, int]
    reader_agreement: bool = True


@dataclass(frozen=True)
class Override:
    kind: Literal["duration_wd", "lag_wd", "finish_no_earlier_than", "remove_constraint"]
    activity_ref: str | None
    pred_ref: str | None
    succ_ref: str | None
    value: Decimal | date | None
    reason: str


@dataclass(frozen=True)
class CpmResult:
    computation_id: str
    engine: Literal["ours", "mpxj_primavera", "mpxj_microsoft"]
    es: Mapping[str, date]
    ef: Mapping[str, date]
    ls: Mapping[str, date]
    lf: Mapping[str, date]
    total_float_wd: Mapping[str, int]
    finish_date: date
    finish_ref: str
    driving_paths: Mapping[str, tuple[tuple[str, ...], ...]]
    options: Mapping[str, str]
    overrides: tuple[Override, ...]


@dataclass(frozen=True)
class LeadTimeStage:
    stage: ChainStage
    duration_days: Decimal
    calendar: Literal["CALENDAR_DAYS", "WORKING_DAYS"] = "CALENDAR_DAYS"


@dataclass(frozen=True)
class LeadTimeView:
    result_id: str
    finding_id: str
    item_id: str
    scenario_quote_id: str | None
    p10_days: int | None
    p50_days: int
    p80_days: int
    milestone_pair: MilestonePairView
    stages: tuple[LeadTimeStage, ...]
    method: str
    as_of: date
    valid_until: date
    evidence_confidence_band: Literal["low", "medium", "high"]
    interval: Interval | None
    commitment_status: CommitmentStatus
    needed_by_date: date | None
    spread_present: bool


@dataclass(frozen=True)
class ComplianceView:
    result_id: str
    submittal_id: str | None
    submittal_revision: str | None
    item_id: str | None
    open_blocking: int
    open_review: int
    by_verdict: Mapping[str, int]
    review_due_date: date | None
    long_lead: bool


@dataclass(frozen=True)
class ExpiryNotice:
    finding_id: str
    criterion_id: str
    expires_on: date
    milestone_label: str
    milestone_date: date
    hard: bool


@dataclass(frozen=True)
class PrequalView:
    company_id: str
    screen_result: str
    valid_until: date | None
    screen_finding_id: str
    expiry_notices: tuple[ExpiryNotice, ...]


@dataclass(frozen=True)
class RegisterRow:
    document_id: str
    submittal_id: str | None
    revision: str | None
    status: str | None
    submitted_on: date | None
    approved_on: date | None
    po_date: date | None
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class LinkCandidateRecord:
    activity_ref: str
    score: Decimal
    basis: LinkBasis


@dataclass(frozen=True)
class LinkRecord:
    item_id: str
    activity_ref: str
    chain_stage: ChainStage
    link_basis: LinkBasis
    link_status: LinkStatus
    alternate_activity_refs: tuple[str, ...] = ()
    agreement: Decimal | None = None
    decision_ref: str | None = None


@dataclass(frozen=True)
class LinkRecordSet:
    item_id: str
    links_by_stage: Mapping[ChainStage, LinkRecord]
    candidates: tuple[LinkCandidateRecord, ...] = ()
    unlinked_reason: (
        Literal[
            "no_match",
            "constraint_only",
            "loe_or_summary_only",
            "no_linking_text",
            "ambiguous_equal",
        ]
        | None
    ) = None


@dataclass(frozen=True)
class ProcurementChain:
    item_id: str
    stages: tuple[StageRow, ...]
    gaps: tuple[ChainStage, ...] = ()
    lead_time_result_id: str | None = None
    lead_time_finding_id: str | None = None
    milestone_pair: MilestonePairView | None = None
    single_bar: bool = False


@dataclass(frozen=True)
class ScenarioClaim:
    scenario_label: str
    item_id: str
    delivery_weeks_low: Decimal | None
    delivery_weeks_high: Decimal | None
    delivery_clock_start: str
    delivery_date: date | None
    delivery_evidence_id: str
    award_by_date: date | None = None
    company_id: str | None = None


@dataclass(frozen=True)
class ActualInput:
    event: MilestoneEvent
    date: date
    evidence_id: str


@dataclass(frozen=True)
class RrAssumption:
    probability: Decimal
    basis: Literal["no_compliance_result", "clean_review", "open_review", "blocking_or_missing"]
    extra_cycle_calendar_days: int | None
    extra_cycle_working_days: Decimal | None
    applied_at: frozenset[Literal["p50", "p80"]]
    config_keys: tuple[str, ...]


@dataclass(frozen=True)
class AnchorDate:
    date: date
    source: str
    actual: bool


@dataclass(frozen=True)
class PairPlan:
    ok: bool
    start_event: MilestoneEvent
    end_event: MilestoneEvent
    reason: str | None = None


@dataclass(frozen=True)
class ItemFacts:
    item_id: str
    scenario_label: str | None
    link: LinkRecordSet
    chain: ProcurementChain
    lead_time: LeadTimeView | None
    compliance: ComplianceView | None
    claim: ScenarioClaim | None
    actuals: Mapping[MilestoneEvent, ActualInput]
    need_by_override: date | None
    package_need_by: date | None
    health: HealthStatus
    near_critical_wd: int
    stale_flags: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ItemEvaluation:
    need_by: date | None
    controlling_activity_ref: str | None
    total_float_wd: int | None
    avail_p10: date | None
    avail_p50: date | None
    avail_p80: date | None
    slack_p50_wd: int | None
    slack_p80_wd: int | None
    delay_p50_wd: int | None
    delay_p80_wd: int | None
    shift_p50_wd: int | None
    shift_p80_wd: int | None
    rr: RrAssumption | None
    deterministic: bool
    basis: ForecastBasis
    computation_ids: tuple[str, ...]
    output_hash: str
    anchor_p50_date: date | None = None
    avail_p50_days: int | None = None
    avail_calendar: Literal["CALENDAR_DAYS", "WORKING_DAYS"] = "CALENDAR_DAYS"
    whatif_p50_finish: date | None = None
    whatif_p80_finish: date | None = None
    clock_start_used: str | None = None
    clock_variant: Literal["stated", "assumed_alternative"] = "stated"


@dataclass(frozen=True)
class ClassFacts:
    ev: ItemEvaluation
    health: HealthStatus
    link_status: LinkStatus | None
    link_basis: LinkBasis | None
    has_lead_time_basis: bool
    deterministic: bool
    near_critical_wd: int
    date_conflict: bool


@dataclass(frozen=True)
class ClassDecision:
    risk_class: RiskClass
    rule_ids: tuple[str, ...]
    held_class: RiskClass | None = None
    withheld_by: str | None = None


@dataclass(frozen=True)
class RiskSummary:
    finish_p50_date: date
    finish_p80_date: date
    iterations: int
    seed: int
    criticality_index: Mapping[str, Decimal]
    sensitivity_delta_p80_wd: int
    shape_sensitive: bool
    computation_id: str


@dataclass(frozen=True)
class MetricResult:
    check_id: str
    value: Decimal | None
    count: int | None
    denominator: int | None
    refs: tuple[str, ...] = ()
    skip_reason: str | None = None
    operands: tuple[Any, ...] = ()


@dataclass(frozen=True)
class HealthResult:
    health_status: HealthStatus
    flagged_check_ids: tuple[str, ...]
    restrict_reasons: tuple[str, ...]
    checks: tuple[MetricResult, ...]


@dataclass(frozen=True)
class CheckRecord:
    check_id: str
    result: Literal["pass", "fail", "skipped"]
    location: str | None
    message: str


@dataclass(frozen=True)
class RuleOutcome:
    rule_id: str
    checks: tuple[CheckRecord, ...] = ()
    findings: tuple[tuple[str, dict[str, Any]], ...] = ()
    open_items: tuple[dict[str, Any], ...] = ()
    assumptions: tuple[dict[str, Any], ...] = ()
    status_floor: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=lambda: dict[str, Any]())
