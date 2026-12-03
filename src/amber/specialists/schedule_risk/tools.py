"""All 16 read-only, scope-locked tools for schedule delivery risk (DOC3 §P.3.3)."""

from __future__ import annotations

from dataclasses import replace as dc_replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, cast, get_args

from pydantic import Field

from amber.core.contract import MilestoneEvent
from amber.core.contract.base import OpenModel, StrictModel
from amber.core.contract.envelope import DependsOn
from amber.core.contract.tasks.schedule_risk import (
    ChainStage,
    HealthStatus,
    LinkBasis,
    LinkStatus,
    RiskClass,
)
from amber.core.specialist import RunContext
from amber.core.store import ScopeGuard, ScopeViolation
from amber.core.tools import Tool, ToolSet, shared_toolset
from amber.specialists.schedule_risk.adapters.mpxj_scheduler import (
    SchedulerFn,
    cross_check_schedule,
)
from amber.specialists.schedule_risk.config import rulepack_value
from amber.specialists.schedule_risk.domain.chain import build_chain as domain_build_chain
from amber.specialists.schedule_risk.domain.chain import normalise_to_pair
from amber.specialists.schedule_risk.domain.cpm import run_cpm as domain_run_cpm
from amber.specialists.schedule_risk.domain.decision_date import latest_start_for
from amber.specialists.schedule_risk.domain.evaluate import evaluate_item as domain_evaluate_item
from amber.specialists.schedule_risk.domain.sra import run_sra as domain_run_sra
from amber.specialists.schedule_risk.domain.whatif import finish_effect as domain_finish_effect
from amber.specialists.schedule_risk.ids import computation_id
from amber.specialists.schedule_risk.models import (
    Activity,
    ClassDecision,
    ClassFacts,
    ItemEvaluation,
    ItemFacts,
    LinkRecord,
    LinkRecordSet,
    Override,
    RegisterRow,
    ScenarioClaim,
    ScheduleModel,
)
from amber.specialists.schedule_risk.repo import ScheduleRiskRepo
from amber.specialists.schedule_risk.rules.classification import check_sr_7, classify
from amber.specialists.schedule_risk.rules.gates import (
    check_sr_1,
    check_sr_3,
    check_sr_16,
    check_sr_18,
    check_sr_20,
)
from amber.specialists.schedule_risk.rules.health import check_sr_11, evaluate_schedule_health
from amber.specialists.schedule_risk.rules.procurement import (
    check_sr_5,
    check_sr_6,
    check_sr_13,
    check_sr_17,
)
from amber.specialists.schedule_risk.rules.rr_rules import check_sr_14
from amber.specialists.schedule_risk.session import ScheduleSession
from amber.specialists.schedule_risk.views import (
    extract_register_row,
    parse_compliance_view,
    parse_lead_time_views,
)

__all__ = [
    "ALL_TOOL_NAMES",
    "PHASE_TOOL_MAP",
    "build_toolset",
]

ALL_TOOL_NAMES: tuple[str, ...] = (
    "load_schedule",
    "query_activities",
    "get_activity",
    "trace_path",
    "run_health_checks",
    "run_cpm",
    "cross_check_cpm",
    "propose_link",
    "build_chain",
    "get_lead_time",
    "get_compliance_view",
    "get_prequal_notices",
    "get_register_row",
    "evaluate_item",
    "what_if",
    "run_risk_analysis",
)

PHASE_TOOL_MAP: dict[str, tuple[str, ...]] = {
    "schedule": ("load_schedule", "run_health_checks", "run_cpm", "cross_check_cpm"),
    "link": (
        "query_activities",
        "get_activity",
        "trace_path",
        "propose_link",
        "get_register_row",
        "get_lead_time",
    ),
    "evaluate": (
        "build_chain",
        "get_lead_time",
        "get_compliance_view",
        "get_prequal_notices",
        "evaluate_item",
        "run_cpm",
        "what_if",
        "run_risk_analysis",
    ),
    "mitigate": ("what_if", "get_activity", "trace_path", "get_compliance_view"),
}


# --- Tool Args & Results ------------------------------------------------------------------------


class LoadScheduleArgs(StrictModel):
    schedule_document_id: str | None = None
    project_selector: str | None = None


class ScheduleSummaryResult(OpenModel):
    schedule_id: str
    schedule_version_id: str
    activity_count: int
    relationship_count: int
    calendar_count: int
    data_date: date
    project_finish_ref: str
    format: str
    reader: str
    lag_calendar: str
    progressed_mode: str
    total_float_mode: str
    parse_warnings: list[str]
    reader_agreement: bool


class ActivityFilter(StrictModel):
    text: str | None = None
    wbs: str | None = None
    code: str | None = None
    spec_section: str | None = None
    has_constraint: bool | None = None
    float_lt_wd: int | None = None
    activity_type: (
        Literal["task", "start_milestone", "finish_milestone", "loe", "wbs_summary"] | None
    ) = None


class QueryActivitiesArgs(StrictModel):
    schedule_id: str | None = None
    filter: ActivityFilter = Field(default_factory=ActivityFilter)
    cursor: str | None = None


class ActivityRowResult(OpenModel):
    activity_ref: str
    code: str
    name: str
    wbs_path: str
    activity_type: str
    remaining_duration_wd: Decimal
    total_float_wd: Decimal | None
    constraint_type: str | None
    constraint_date: date | None
    calendar_id: str | None
    row_table: str
    row_ordinal: int


class ActivityPageResult(OpenModel):
    schedule_id: str
    rows: list[ActivityRowResult]
    next_cursor: str | None = None


class GetActivityArgs(StrictModel):
    schedule_id: str | None = None
    activity_ref: str


class RelSummaryResult(OpenModel):
    pred_ref: str
    succ_ref: str
    type: str
    lag_wd: Decimal
    lag_raw: Decimal
    lag_raw_unit: str
    lag_is_elapsed: bool
    lag_is_percent: bool


class ActivityDetailResult(OpenModel):
    activity: ActivityRowResult
    preds: list[RelSummaryResult]
    succs: list[RelSummaryResult]


class TracePathArgs(StrictModel):
    schedule_id: str | None = None
    from_ref: str
    to_ref: str = "finish"


class PathSetResult(OpenModel):
    paths: list[list[str]]
    total_float_wd: int | None = None


class RunHealthChecksArgs(StrictModel):
    schedule_id: str | None = None


class CheckEntryResult(OpenModel):
    check_id: str
    metric_value: Decimal | None
    threshold: Decimal | None
    flagged: bool
    result: str
    skip_reason: str | None = None


class RunHealthChecksResult(OpenModel):
    health_status: HealthStatus
    flagged_check_ids: list[str]
    restrict_reasons: list[str]
    checks: list[CheckEntryResult]


class OverrideSpec(StrictModel):
    kind: Literal["duration_wd", "lag_wd", "finish_no_earlier_than", "remove_constraint"]
    activity_ref: str | None = None
    pred_ref: str | None = None
    succ_ref: str | None = None
    value: Decimal | date | None = None
    reason: str = "what_if"


class RunCpmArgs(StrictModel):
    schedule_id: str | None = None
    overrides: list[OverrideSpec] = Field(default_factory=list[OverrideSpec], max_length=25)


class CpmRunRefResult(OpenModel):
    cpm_run_ref: str
    computation_id: str
    finish_date: date
    finish_ref: str


class CrossCheckCpmArgs(StrictModel):
    cpm_run_ref: str | None = None


class CrossCheckResult(OpenModel):
    reference: str
    max_abs_diff_working_days: int
    mismatched_refs: list[str]
    flagged: bool
    computation_id: str


class ProposeLinkArgs(StrictModel):
    item_id: str
    activity_ref: str
    stage: ChainStage = ChainStage.DELIVER
    link_basis: LinkBasis
    evidence_ids: list[str] = Field(default_factory=list[str], max_length=20)
    alternate: bool = False
    schedule_id: str | None = None


class LinkRecordResult(OpenModel):
    link_id: str
    item_id: str
    activity_ref: str
    chain_stage: ChainStage
    status: LinkStatus
    reject_reason: str | None = None


class BuildChainArgs(StrictModel):
    item_id: str
    schedule_id: str | None = None


class ProcurementChainViewResult(OpenModel):
    item_id: str
    stages: list[dict[str, Any]]
    gaps: list[str]
    single_bar: bool


class GetLeadTimeArgs(StrictModel):
    result_id: str
    item_id: str


class LeadTimeViewResult(OpenModel):
    found: bool
    item_id: str
    result_id: str
    estimates: list[dict[str, Any]]


class GetComplianceViewArgs(StrictModel):
    result_id: str
    item_id: str


class ComplianceViewResult(OpenModel):
    found: bool
    item_id: str
    result_id: str
    submittal_id: str | None = None
    submittal_revision: str | None = None
    open_blocking: int = 0
    open_review: int = 0
    long_lead: bool = False


class GetPrequalNoticesArgs(StrictModel):
    company_id: str


class PrequalViewResult(OpenModel):
    found: bool
    company_id: str
    screen_result: str | None = None
    valid_until: date | None = None
    expiry_count: int = 0


class GetRegisterRowArgs(StrictModel):
    document_id: str
    submittal_id: str
    item_id: str | None = None


class RegisterRowResult(OpenModel):
    found: bool
    document_id: str
    submittal_id: str | None = None
    revision: str | None = None
    status: str | None = None
    submitted_on: date | None = None
    approved_on: date | None = None
    po_date: date | None = None


class EvaluateItemArgs(StrictModel):
    item_id: str
    scenario_label: str | None = None
    schedule_id: str | None = None


class ItemEvaluationViewResult(OpenModel):
    item_id: str
    scenario_label: str | None = None
    need_by_date: date | None = None
    controlling_activity_ref: str | None = None
    total_float_wd: int | None = None
    avail_p50_date: date | None = None
    avail_p80_date: date | None = None
    slack_p50_wd: int | None = None
    slack_p80_wd: int | None = None
    finish_shift_p50_wd: int | None = None
    finish_shift_p80_wd: int | None = None
    risk_class: RiskClass
    rule_ids: list[str]
    decision_date: date | None = None
    computation_ids: list[str]


class WhatIfArgs(StrictModel):
    schedule_id: str | None = None
    changes: list[OverrideSpec] = Field(min_length=1, max_length=25)


class FinishEffectViewResult(OpenModel):
    finish_shift_working_days: int
    computation_id: str
    what_if_finish_date: date
    base_finish_date: date


class RunRiskAnalysisArgs(StrictModel):
    schedule_id: str | None = None
    item_ids: list[str] = Field(default_factory=list[str])
    iterations: int | None = Field(default=None, ge=100, le=10_000)
    seed: int = 0


class RiskSummaryViewResult(OpenModel):
    computation_id: str
    finish_p50_date: date
    finish_p80_date: date
    iterations: int
    seed: int
    sensitivity_delta_p80_wd: int
    shape_sensitive: bool
    criticality_index: dict[str, Decimal]


# --- Helpers ------------------------------------------------------------------------------------


def _resolve_model(session: ScheduleSession, handle: str | None) -> ScheduleModel:
    target = handle or session.primary_schedule_handle
    if not target:
        raise LookupError("no schedule loaded in session; call load_schedule first")
    return session.get_schedule(target)


def _act_row(act: Activity) -> ActivityRowResult:
    return ActivityRowResult(
        activity_ref=act.activity_ref,
        code=act.code,
        name=act.name,
        wbs_path=act.wbs_path,
        activity_type=act.activity_type,
        remaining_duration_wd=act.remaining_duration_wd,
        total_float_wd=act.file_total_float_wd,
        constraint_type=act.constraint_type.value if act.constraint_type else None,
        constraint_date=act.constraint_date,
        calendar_id=act.calendar_id,
        row_table=act.row.table,
        row_ordinal=act.row.ordinal,
    )


def _to_override(spec: OverrideSpec) -> Override:
    return Override(
        kind=spec.kind,
        activity_ref=spec.activity_ref,
        pred_ref=spec.pred_ref,
        succ_ref=spec.succ_ref,
        value=spec.value,
        reason=spec.reason,
    )


def _check_doc_scope(ctx: RunContext, doc_id: str) -> None:
    try:
        rec = ctx.docs.document(doc_id)
    except Exception:
        return
    if rec.scope_id not in ctx.scope_ids:
        raise ScopeViolation(f"document {doc_id} outside readable scopes")


# --- 16 Read-only Tools -------------------------------------------------------------------------


class LoadScheduleTool(Tool[LoadScheduleArgs, ScheduleSummaryResult]):
    name = "load_schedule"
    description = (
        "Parse and register the project schedule into an opaque SCH-* handle. "
        "When to use: first step of schedule phase. When not: already loaded with the same handle."
    )
    args_model = LoadScheduleArgs
    result_model = ScheduleSummaryResult

    def __init__(self, session: ScheduleSession) -> None:
        self._session = session

    async def run(self, args: LoadScheduleArgs, ctx: RunContext) -> ScheduleSummaryResult:
        s = self._session
        doc_id = args.schedule_document_id or s.schedule_document_id
        if doc_id:
            _check_doc_scope(ctx, doc_id)
        if s.primary_schedule_handle is not None and (
            args.schedule_document_id is None or args.schedule_document_id == s.schedule_document_id
        ):
            model = _resolve_model(s, s.primary_schedule_handle)
            handle = s.primary_schedule_handle
        else:
            path = s.schedule_source_path
            if path is None:
                if not doc_id:
                    raise ValueError("No schedule document resolved (SR-1)")
                path = ctx.docs.open_original(doc_id)
            doc_hash = s.document_version_hash or "hash-unknown"
            cached_model: ScheduleModel | None = None
            if doc_id:
                try:
                    guard = ScopeGuard.for_run(ctx.scope_ids, ctx.access)
                    repo = ctx.store.repo(ScheduleRiskRepo).bind(guard, clock=ctx.clock)
                    doc_rec = ctx.docs.document(doc_id)
                    existing = repo.find_schedule_by_hash(doc_hash, scope_id=doc_rec.scope_id)
                    if existing is not None:
                        cached_model = repo.load_schedule(
                            str(existing["schedule_version_id"]), scope_id=doc_rec.scope_id
                        )
                except (AttributeError, TypeError, NotImplementedError, ScopeViolation):
                    cached_model = None
                except Exception:
                    cached_model = None
            if cached_model is not None and cached_model.document_id == (doc_id or "DOC-SCHED"):
                model = cached_model
            else:
                model = s.readers.read(
                    Path(path),
                    document_id=doc_id or "DOC-SCHED",
                    document_version_hash=doc_hash,
                    prefer_mpxj=True,
                )
            handle = s.register_schedule(model)
            sr1 = check_sr_1(model, None)
            sr18 = check_sr_18(model, s.cfg)
            s.rule_outcomes.extend([sr1, sr18])
        return ScheduleSummaryResult(
            schedule_id=handle,
            schedule_version_id=model.schedule_version_id,
            activity_count=len(model.activities),
            relationship_count=len(model.relationships),
            calendar_count=len(model.calendars),
            data_date=model.data_date,
            project_finish_ref=model.project_finish_ref,
            format=model.format,
            reader=model.reader,
            lag_calendar=model.lag_calendar.value,
            progressed_mode=model.progressed_mode.value,
            total_float_mode=model.total_float_mode.value,
            parse_warnings=list(model.parse_warnings),
            reader_agreement=model.reader_agreement,
        )


class QueryActivitiesTool(Tool[QueryActivitiesArgs, ActivityPageResult]):
    name = "query_activities"
    description = (
        "Search schedule activities with structured filters and bounded pagination "
        "(max 25 local, 50 cloud). When to use: locating candidates. When not: known ref."
    )
    args_model = QueryActivitiesArgs
    result_model = ActivityPageResult

    def __init__(self, session: ScheduleSession) -> None:
        self._session = session

    async def run(self, args: QueryActivitiesArgs, ctx: RunContext) -> ActivityPageResult:
        model = _resolve_model(self._session, args.schedule_id)
        handle = args.schedule_id or (self._session.primary_schedule_handle or "")
        base_cpm = self._session.base_cpm()
        flt = args.filter
        page_size = 25 if ctx.profile.location_policy == "LOCAL_ONLY" else 50
        start = int(args.cursor) if args.cursor is not None else 0

        matched: list[ActivityRowResult] = []
        for ref in sorted(model.activities):
            act = model.activities[ref]
            if flt.activity_type and act.activity_type != flt.activity_type:
                continue
            if flt.wbs and flt.wbs.casefold() not in act.wbs_path.casefold():
                continue
            if flt.code and flt.code.casefold() not in act.code.casefold():
                continue
            if flt.spec_section:
                hay = f"{act.code} {act.name} {act.wbs_path} {act.notes_text}"
                if flt.spec_section not in hay:
                    continue
            if flt.has_constraint is not None:
                has_c = act.constraint_type.value not in (
                    "AS_SOON_AS_POSSIBLE",
                    "AS_LATE_AS_POSSIBLE",
                )
                if has_c != flt.has_constraint:
                    continue
            tf_val = (
                Decimal(base_cpm.total_float_wd[ref])
                if base_cpm and ref in base_cpm.total_float_wd
                else act.file_total_float_wd
            )
            if flt.float_lt_wd is not None and (
                tf_val is None or tf_val >= Decimal(flt.float_lt_wd)
            ):
                continue
            if flt.text:
                needle = flt.text.casefold()
                hay = f"{act.code} {act.name} {act.wbs_path}".casefold()
                if needle not in hay:
                    continue
            row = _act_row(act)
            if tf_val is not None:
                row = row.model_copy(update={"total_float_wd": tf_val})
            matched.append(row)

        chunk = matched[start : start + page_size]
        next_cur = str(start + page_size) if (start + page_size) < len(matched) else None
        return ActivityPageResult(schedule_id=handle, rows=chunk, next_cursor=next_cur)


class GetActivityTool(Tool[GetActivityArgs, ActivityDetailResult]):
    name = "get_activity"
    description = (
        "Read one activity by activity_ref with all predecessor and successor relationships. "
        "When to use: inspecting logic, lag, calendar, or notes of a known activity ref."
    )
    args_model = GetActivityArgs
    result_model = ActivityDetailResult

    def __init__(self, session: ScheduleSession) -> None:
        self._session = session

    async def run(self, args: GetActivityArgs, ctx: RunContext) -> ActivityDetailResult:
        del ctx
        model = _resolve_model(self._session, args.schedule_id)
        if args.activity_ref not in model.activities:
            raise KeyError(f"unknown activity_ref: {args.activity_ref!r}")
        act = model.activities[args.activity_ref]
        preds = [
            RelSummaryResult(
                pred_ref=r.pred_ref,
                succ_ref=r.succ_ref,
                type=r.type,
                lag_wd=r.lag_wd,
                lag_raw=r.lag_raw,
                lag_raw_unit=r.lag_raw_unit,
                lag_is_elapsed=r.lag_is_elapsed,
                lag_is_percent=r.lag_is_percent,
            )
            for r in model.relationships
            if r.succ_ref == args.activity_ref
        ]
        succs = [
            RelSummaryResult(
                pred_ref=r.pred_ref,
                succ_ref=r.succ_ref,
                type=r.type,
                lag_wd=r.lag_wd,
                lag_raw=r.lag_raw,
                lag_raw_unit=r.lag_raw_unit,
                lag_is_elapsed=r.lag_is_elapsed,
                lag_is_percent=r.lag_is_percent,
            )
            for r in model.relationships
            if r.pred_ref == args.activity_ref
        ]
        return ActivityDetailResult(activity=_act_row(act), preds=preds, succs=succs)


class TracePathTool(Tool[TracePathArgs, PathSetResult]):
    name = "trace_path"
    description = (
        "Trace up to 3 logic paths from an activity to finish (or target ref) plus total float. "
        "When to use: inspecting driving path connectivity."
    )
    args_model = TracePathArgs
    result_model = PathSetResult

    def __init__(self, session: ScheduleSession) -> None:
        self._session = session

    async def run(self, args: TracePathArgs, ctx: RunContext) -> PathSetResult:
        del ctx
        model = _resolve_model(self._session, args.schedule_id)
        target = model.project_finish_ref if args.to_ref == "finish" else args.to_ref
        if args.from_ref not in model.activities:
            raise KeyError(f"unknown from_ref: {args.from_ref!r}")
        base = self._session.base_cpm()
        tf = base.total_float_wd.get(args.from_ref) if base else None
        if base and args.from_ref in base.driving_paths and target == model.project_finish_ref:
            return PathSetResult(
                paths=[list(p) for p in base.driving_paths[args.from_ref][:3]],
                total_float_wd=tf,
            )
        succs: dict[str, list[str]] = {}
        for rel in model.relationships:
            succs.setdefault(rel.pred_ref, []).append(rel.succ_ref)
        found: list[list[str]] = []

        def _dfs(cur: str, path: list[str]) -> None:
            if len(found) >= 3:
                return
            if cur == target:
                found.append(list(path))
                return
            for nxt in sorted(succs.get(cur, ())):
                if nxt not in path:
                    _dfs(nxt, [*path, nxt])

        _dfs(args.from_ref, [args.from_ref])
        return PathSetResult(paths=found, total_float_wd=tf)


class RunHealthChecksTool(Tool[RunHealthChecksArgs, RunHealthChecksResult]):
    name = "run_health_checks"
    description = (
        "Run deterministic SR-12, DCMA-01..14, and SR-4 schedule health checks on the schedule."
    )
    args_model = RunHealthChecksArgs
    result_model = RunHealthChecksResult

    def __init__(self, session: ScheduleSession) -> None:
        self._session = session

    async def run(self, args: RunHealthChecksArgs, ctx: RunContext) -> RunHealthChecksResult:
        del ctx
        s = self._session
        model = _resolve_model(s, args.schedule_id)
        base = s.base_cpm()
        if base is None:
            try:
                base = domain_run_cpm(model)
                s.register_cpm(base, is_base=True)
            except ValueError:
                base = None
        linked_refs = {
            lnk.activity_ref for links in s.links_by_item.values() for lnk in links.values()
        }
        health, outcomes = evaluate_schedule_health(
            model,
            base,
            mismatched_ref=None,
            linked_refs=linked_refs,
            rulepack=s.cfg,
            dcma_cfg=s.dcma_cfg,
        )
        s.health_result = health
        s.health_outcomes = outcomes
        s.rule_outcomes.extend(outcomes)

        entries: list[CheckEntryResult] = []
        flagged_set = set(health.flagged_check_ids)
        for mr in health.checks:
            thresh_entry = s.dcma_cfg.dcma.get(mr.check_id)
            thresh = thresh_entry.threshold if thresh_entry else None
            entries.append(
                CheckEntryResult(
                    check_id=mr.check_id,
                    metric_value=mr.value,
                    threshold=thresh,
                    flagged=(mr.check_id in flagged_set),
                    result="skipped"
                    if mr.skip_reason
                    else ("flag" if mr.check_id in flagged_set else "pass"),
                    skip_reason=mr.skip_reason,
                )
            )
        return RunHealthChecksResult(
            health_status=health.health_status,
            flagged_check_ids=list(health.flagged_check_ids),
            restrict_reasons=list(health.restrict_reasons),
            checks=entries,
        )


class RunCpmTool(Tool[RunCpmArgs, CpmRunRefResult]):
    name = "run_cpm"
    description = (
        "Run pure-Python CPM pass on the schedule (or on an immutable copy with allowed overrides)."
    )
    args_model = RunCpmArgs
    result_model = CpmRunRefResult

    def __init__(self, session: ScheduleSession) -> None:
        self._session = session

    async def run(self, args: RunCpmArgs, ctx: RunContext) -> CpmRunRefResult:
        s = self._session
        model = _resolve_model(s, args.schedule_id)
        if len(model.activities) >= 500:
            ctx.events.emit(
                "tool.progress", {"tool": "run_cpm", "activities": len(model.activities)}
            )
        overrides = [_to_override(o) for o in args.overrides]
        cpm = domain_run_cpm(model, overrides=overrides)
        handle = s.register_cpm(cpm, is_base=(not overrides))
        return CpmRunRefResult(
            cpm_run_ref=handle,
            computation_id=cpm.computation_id,
            finish_date=cpm.finish_date,
            finish_ref=cpm.finish_ref,
        )


class CrossCheckCpmTool(Tool[CrossCheckCpmArgs, CrossCheckResult]):
    name = "cross_check_cpm"
    description = (
        "Cross-check our CPM dates against MPXJ scheduler (default options) "
        "or file_dates fallback (E-6)."
    )
    args_model = CrossCheckCpmArgs
    result_model = CrossCheckResult

    def __init__(
        self, session: ScheduleSession, *, scheduler_fn: SchedulerFn | None = None
    ) -> None:
        self._session = session
        self._scheduler_fn = scheduler_fn

    async def run(self, args: CrossCheckCpmArgs, ctx: RunContext) -> CrossCheckResult:
        s = self._session
        model = _resolve_model(s, None)
        cpm = (
            s.get_cpm(args.cpm_run_ref)
            if args.cpm_run_ref
            else (s.base_cpm() or domain_run_cpm(model))
        )
        cc = cross_check_schedule(
            model, source_path=s.schedule_source_path, scheduler_fn=self._scheduler_fn
        )
        s.crosscheck_reference = cc.reference
        if cc.cpm is None:
            s.crosscheck_outcome = None
            if not s.crosscheck_emitted:
                ctx.events.emit(
                    "domain.schedule_delivery_risk.cpm_crosscheck",
                    {
                        "computation_id": cpm.computation_id,
                        "reference": cc.reference,
                        "max_abs_diff_working_days": 0,
                        "mismatched_count": 0,
                    },
                )
                s.crosscheck_emitted = True
            return CrossCheckResult(
                reference=cc.reference,
                max_abs_diff_working_days=0,
                mismatched_refs=[],
                flagged=False,
                computation_id=cpm.computation_id,
            )

        linked_refs = {
            lnk.activity_ref for links in s.links_by_item.values() for lnk in links.values()
        }
        sr11 = check_sr_11(model, cpm, cc.cpm, linked_refs, s.cfg, reference_name=cc.reference)
        s.crosscheck_outcome = sr11
        s.rule_outcomes.append(sr11)
        payload = sr11.findings[0][1] if sr11.findings else {}
        max_diff = int(payload.get("max_abs_diff_working_days", 0))
        mismatched = list(payload.get("mismatched_activity_refs", ()))

        if not s.crosscheck_emitted:
            ctx.events.emit(
                "domain.schedule_delivery_risk.cpm_crosscheck",
                {
                    "computation_id": cpm.computation_id,
                    "reference": cc.reference,
                    "max_abs_diff_working_days": max_diff,
                    "mismatched_count": len(mismatched),
                },
            )
            s.crosscheck_emitted = True

        return CrossCheckResult(
            reference=cc.reference,
            max_abs_diff_working_days=max_diff,
            mismatched_refs=mismatched,
            flagged=bool(sr11.metadata.get("flagged", False)),
            computation_id=cpm.computation_id,
        )


class ProposeLinkTool(Tool[ProposeLinkArgs, LinkRecordResult]):
    name = "propose_link"
    description = (
        "Assign a procurement chain stage link from an item_id to an activity_ref, citing "
        "verified evidence_ids. Rejects LOE/summary or overwriting without alternate=true."
    )
    args_model = ProposeLinkArgs
    result_model = LinkRecordResult

    def __init__(self, session: ScheduleSession) -> None:
        self._session = session

    async def run(self, args: ProposeLinkArgs, ctx: RunContext) -> LinkRecordResult:
        del ctx
        s = self._session
        model = _resolve_model(s, args.schedule_id)
        link_id = (
            "LNK-" + computation_id("L", args.item_id, args.stage.value, args.activity_ref)[2:12]
        )

        if args.activity_ref not in model.activities:
            return LinkRecordResult(
                link_id=link_id,
                item_id=args.item_id,
                activity_ref=args.activity_ref,
                chain_stage=args.stage,
                status=LinkStatus.proposed,
                reject_reason="unknown_activity_ref",
            )
        act = model.activities[args.activity_ref]
        if act.activity_type in ("loe", "wbs_summary"):
            return LinkRecordResult(
                link_id=link_id,
                item_id=args.item_id,
                activity_ref=args.activity_ref,
                chain_stage=args.stage,
                status=LinkStatus.proposed,
                reject_reason="loe_or_summary_rejected",
            )
        if args.link_basis != LinkBasis.caller_supplied and not args.evidence_ids:
            return LinkRecordResult(
                link_id=link_id,
                item_id=args.item_id,
                activity_ref=args.activity_ref,
                chain_stage=args.stage,
                status=LinkStatus.proposed,
                reject_reason="missing_evidence_ids",
            )
        item_links = s.links_by_item.setdefault(args.item_id, {})
        existing = item_links.get(args.stage)
        if existing is not None and existing.activity_ref != args.activity_ref:
            if not args.alternate:
                return LinkRecordResult(
                    link_id=link_id,
                    item_id=args.item_id,
                    activity_ref=args.activity_ref,
                    chain_stage=args.stage,
                    status=existing.link_status,
                    reject_reason="stage_already_linked_without_alternate",
                )
            alts = tuple(dict.fromkeys([*existing.alternate_activity_refs, args.activity_ref]))
            updated = LinkRecord(
                item_id=args.item_id,
                activity_ref=existing.activity_ref,
                chain_stage=args.stage,
                link_basis=existing.link_basis,
                link_status=existing.link_status,
                alternate_activity_refs=alts,
                agreement=existing.agreement,
                decision_ref=existing.decision_ref,
            )
            item_links[args.stage] = updated
            s.link_sets[args.item_id] = LinkRecordSet(
                item_id=args.item_id,
                links_by_stage=dict(item_links),
            )
            return LinkRecordResult(
                link_id=link_id,
                item_id=args.item_id,
                activity_ref=existing.activity_ref,
                chain_stage=args.stage,
                status=updated.link_status,
            )

        status = (
            LinkStatus.confirmed_by_caller
            if args.link_basis == LinkBasis.caller_supplied
            else LinkStatus.proposed
        )
        rec = LinkRecord(
            item_id=args.item_id,
            activity_ref=args.activity_ref,
            chain_stage=args.stage,
            link_basis=args.link_basis,
            link_status=status,
        )
        item_links[args.stage] = rec
        s.link_sets[args.item_id] = LinkRecordSet(
            item_id=args.item_id, links_by_stage=dict(item_links)
        )
        return LinkRecordResult(
            link_id=link_id,
            item_id=args.item_id,
            activity_ref=args.activity_ref,
            chain_stage=args.stage,
            status=status,
        )


class BuildChainTool(Tool[BuildChainArgs, ProcurementChainViewResult]):
    name = "build_chain"
    description = "Build the normalized procurement stage chain for one item_id."
    args_model = BuildChainArgs
    result_model = ProcurementChainViewResult

    def __init__(self, session: ScheduleSession) -> None:
        self._session = session

    async def run(self, args: BuildChainArgs, ctx: RunContext) -> ProcurementChainViewResult:
        del ctx
        s = self._session
        model = _resolve_model(s, args.schedule_id)
        link_set = s.link_sets.get(args.item_id) or LinkRecordSet(
            item_id=args.item_id, links_by_stage={}
        )
        lt = s.choose_lead_time(args.item_id)
        comp = s.compliance_views.get(args.item_id)
        chain = domain_build_chain(model, link_set, lt, comp)
        s.chains[args.item_id] = chain
        return ProcurementChainViewResult(
            item_id=args.item_id,
            stages=[row.model_dump(mode="json") for row in chain.stages],
            gaps=[g.value for g in chain.gaps],
            single_bar=chain.single_bar,
        )


class GetLeadTimeTool(Tool[GetLeadTimeArgs, LeadTimeViewResult]):
    name = "get_lead_time"
    description = (
        "Read allowlisted lead_time_estimate views for (result_id, item_id); never exposes prices."
    )
    args_model = GetLeadTimeArgs
    result_model = LeadTimeViewResult

    def __init__(self, session: ScheduleSession) -> None:
        self._session = session

    async def run(self, args: GetLeadTimeArgs, ctx: RunContext) -> LeadTimeViewResult:
        s = self._session
        if args.item_id in s.lead_times:
            views = s.lead_times[args.item_id]
        else:
            findings = ctx.findings.for_result(args.result_id)
            views = parse_lead_time_views(args.result_id, findings, args.item_id)
            if views:
                s.lead_times[args.item_id] = views
                s.record_dependency(
                    DependsOn(
                        ref_id=args.result_id,
                        kind="result",
                        version=None,
                        content_hash=args.result_id,
                    )
                )
        return LeadTimeViewResult(
            found=bool(views),
            item_id=args.item_id,
            result_id=args.result_id,
            estimates=[
                {
                    "scenario_quote_id": v.scenario_quote_id,
                    "p10_days": v.p10_days,
                    "p50_days": v.p50_days,
                    "p80_days": v.p80_days,
                    "as_of": v.as_of.isoformat(),
                    "valid_until": v.valid_until.isoformat(),
                }
                for v in views
            ],
        )


class GetComplianceViewTool(Tool[GetComplianceViewArgs, ComplianceViewResult]):
    name = "get_compliance_view"
    description = "Read allowlisted compliance submittal_summary view for (result_id, item_id)."
    args_model = GetComplianceViewArgs
    result_model = ComplianceViewResult

    def __init__(self, session: ScheduleSession) -> None:
        self._session = session

    async def run(self, args: GetComplianceViewArgs, ctx: RunContext) -> ComplianceViewResult:
        s = self._session
        comp = s.compliance_views.get(args.item_id)
        if comp is None:
            findings = ctx.findings.for_result(args.result_id)
            comp = parse_compliance_view(args.result_id, findings, args.item_id)
            if comp is not None:
                s.compliance_views[args.item_id] = comp
                s.record_dependency(
                    DependsOn(
                        ref_id=args.result_id,
                        kind="result",
                        version=None,
                        content_hash=args.result_id,
                    )
                )
        if comp is None:
            return ComplianceViewResult(found=False, item_id=args.item_id, result_id=args.result_id)
        return ComplianceViewResult(
            found=True,
            item_id=args.item_id,
            result_id=comp.result_id,
            submittal_id=comp.submittal_id,
            submittal_revision=comp.submittal_revision,
            open_blocking=comp.open_blocking,
            open_review=comp.open_review,
            long_lead=comp.long_lead,
        )


class GetPrequalNoticesTool(Tool[GetPrequalNoticesArgs, PrequalViewResult]):
    name = "get_prequal_notices"
    description = (
        "Read allowlisted prequal summary & expiry notices for company_id (SR-20 informational)."
    )
    args_model = GetPrequalNoticesArgs
    result_model = PrequalViewResult

    def __init__(self, session: ScheduleSession) -> None:
        self._session = session

    async def run(self, args: GetPrequalNoticesArgs, ctx: RunContext) -> PrequalViewResult:
        del ctx
        pq = self._session.prequal_views.get(args.company_id)
        if pq is None:
            return PrequalViewResult(found=False, company_id=args.company_id)
        return PrequalViewResult(
            found=True,
            company_id=args.company_id,
            screen_result=pq.screen_result,
            valid_until=pq.valid_until,
            expiry_count=len(pq.expiry_notices),
        )


class GetRegisterRowTool(Tool[GetRegisterRowArgs, RegisterRowResult]):
    name = "get_register_row"
    description = "Find a submittal register row in a scoped table by document_id and submittal_id."
    args_model = GetRegisterRowArgs
    result_model = RegisterRowResult

    def __init__(self, session: ScheduleSession) -> None:
        self._session = session

    async def run(self, args: GetRegisterRowArgs, ctx: RunContext) -> RegisterRowResult:
        _check_doc_scope(ctx, args.document_id)
        try:
            tables = ctx.docs.tables(args.document_id)
        except Exception:
            tables = ()
        row: RegisterRow | None = extract_register_row(args.document_id, args.submittal_id, tables)
        if row is None:
            return RegisterRowResult(
                found=False, document_id=args.document_id, submittal_id=args.submittal_id
            )
        key = args.item_id or args.submittal_id
        self._session.register_rows[key] = row
        return RegisterRowResult(
            found=True,
            document_id=row.document_id,
            submittal_id=row.submittal_id,
            revision=row.revision,
            status=row.status,
            submitted_on=row.submitted_on,
            approved_on=row.approved_on,
            po_date=row.po_date,
        )


class EvaluateItemTool(Tool[EvaluateItemArgs, ItemEvaluationViewResult]):
    name = "evaluate_item"
    description = (
        "Evaluate need-by, P10/P50/P80, slack, finish effect, decision date, and risk class."
    )
    args_model = EvaluateItemArgs
    result_model = ItemEvaluationViewResult

    def __init__(self, session: ScheduleSession) -> None:
        self._session = session

    async def run(self, args: EvaluateItemArgs, ctx: RunContext) -> ItemEvaluationViewResult:
        del ctx
        s = self._session
        model = _resolve_model(s, args.schedule_id)
        base = s.base_cpm()
        if base is None:
            base = domain_run_cpm(model)
            s.register_cpm(base, is_base=True)
        link_set = s.link_sets.get(args.item_id) or LinkRecordSet(
            item_id=args.item_id, links_by_stage={}
        )
        chain = s.chains.get(args.item_id)
        lt = s.choose_lead_time(args.item_id)
        comp = s.compliance_views.get(args.item_id)
        actuals = s.actuals_by_item.get(args.item_id, {})
        if chain is None:
            chain = domain_build_chain(model, link_set, lt, comp)
            s.chains[args.item_id] = chain

        claim: ScenarioClaim | None = None
        if args.scenario_label is not None:
            for sc in s.scenarios:
                if sc.item_id == args.item_id and sc.scenario_label == args.scenario_label:
                    claim = ScenarioClaim(
                        scenario_label=sc.scenario_label,
                        item_id=sc.item_id,
                        delivery_weeks_low=sc.delivery_weeks_low,
                        delivery_weeks_high=sc.delivery_weeks_high,
                        delivery_clock_start=sc.delivery_clock_start or "UNKNOWN",
                        delivery_date=sc.delivery_date,
                        delivery_evidence_id=sc.delivery_evidence_id,
                        award_by_date=sc.award_by_date,
                        company_id=sc.company_id,
                    )
                    break

        nb_override = s.need_by_overrides.get(args.item_id)
        near_crit = int(rulepack_value(s.cfg, "near_critical_wd", default=10))
        health_status = s.health_result.health_status if s.health_result else HealthStatus.usable
        facts = ItemFacts(
            item_id=args.item_id,
            scenario_label=args.scenario_label,
            link=link_set,
            chain=chain,
            lead_time=lt,
            compliance=comp,
            claim=claim,
            actuals=actuals,
            need_by_override=nb_override[0] if nb_override else None,
            package_need_by=s.package_need_by,
            health=health_status,
            near_critical_wd=near_crit,
        )

        # Evaluate domain & rules (SR-17 doubles UNKNOWN clock into stated + assumed_alternative)
        sr5 = check_sr_5(args.item_id, link_set)
        sr6 = check_sr_6(args.item_id, lt, claim)
        pair_plan = normalise_to_pair(lt, facts.chain, actuals) if lt else None
        sr17 = check_sr_17(claim, pair_plan, s.cfg)
        cal = model.calendars[model.default_calendar_id]
        item_obj = s.item_by_id(args.item_id)
        is_long_lead = (
            bool(item_obj.long_lead) if item_obj and item_obj.long_lead is not None else False
        )
        sr16 = check_sr_16(model, chain)

        variants: list[
            tuple[Literal["stated", "assumed_alternative"], MilestoneEvent | None, str | None]
        ]
        if claim is not None and claim.delivery_clock_start == "UNKNOWN":
            raw_alts = sr17.metadata.get("alternate_clock_starts") or (
                "PO_PLACED",
                "SUBMITTAL_APPROVED",
            )
            alts = [str(c) for c in raw_alts]
            variants = []
            valid_milestones = frozenset(get_args(MilestoneEvent))
            for idx, alt_name in enumerate(alts[:2]):
                var_kind: Literal["stated", "assumed_alternative"] = (
                    "stated" if idx == 0 else "assumed_alternative"
                )
                ms_override: MilestoneEvent | None = (
                    cast(MilestoneEvent, alt_name) if alt_name in valid_milestones else None
                )
                variants.append((var_kind, ms_override, alt_name))
            if not variants:
                variants = [("stated", None, claim.delivery_clock_start)]
        else:
            variants = [("stated", None, claim.delivery_clock_start if claim is not None else None)]

        primary_ev: ItemEvaluation | None = None
        primary_dec: ClassDecision | None = None
        primary_dec_date: date | None = None
        sr14_recorded = False
        sr3_recorded = False

        for var_kind, clk_override, clk_label in variants:
            ev_v = domain_evaluate_item(
                model, facts, base, s.cfg, clock_start_override=clk_override
            )
            ev_v = dc_replace(
                ev_v,
                clock_start_used=clk_label or ev_v.clock_start_used,
                clock_variant=var_kind,
            )
            if ev_v.rr is not None and not sr14_recorded:
                sr14 = check_sr_14(
                    args.item_id,
                    ev_v.rr,
                    has_compliance=(comp is not None),
                    long_lead=is_long_lead,
                )
                if sr14.metadata.get("emit_sr_ho_3"):
                    s.compliance_missing_long_lead.add(args.item_id)
                s.rule_outcomes.append(sr14)
                sr14_recorded = True

            sr3 = check_sr_3(
                args.item_id,
                "need_by_date",
                ev_v.need_by,
                s.package_need_by if nb_override is None else None,
                (),
                (),
                cal,
            )
            cfacts = ClassFacts(
                ev=ev_v,
                health=health_status,
                link_status=(
                    next(iter(link_set.links_by_stage.values())).link_status
                    if link_set.links_by_stage
                    else None
                ),
                link_basis=(
                    next(iter(link_set.links_by_stage.values())).link_basis
                    if link_set.links_by_stage
                    else None
                ),
                has_lead_time_basis=(lt is not None or claim is not None),
                deterministic=ev_v.deterministic,
                near_critical_wd=near_crit,
                date_conflict=bool(sr3.findings),
            )
            decision_v = classify(cfacts)
            if args.item_id in s.dispute_link_items:
                decision_v = dc_replace(
                    decision_v,
                    risk_class=RiskClass.cannot_determine,
                    rule_ids=(*decision_v.rule_ids, "SR-13"),
                    held_class=decision_v.risk_class,
                    withheld_by="SR-13",
                )

            dec_date_v = latest_start_for(model, base, chain, ev_v, s.cfg)
            sr7 = check_sr_7(args.item_id, ev_v, dec_date_v, s.cfg)
            s.rule_outcomes.append(sr7)
            if not sr3_recorded:
                sr13 = check_sr_13(args.item_id, link_set, ev_v, s.cfg)
                s.rule_outcomes.extend([sr3, sr13])
                sr3_recorded = True

            s.evaluations[(args.item_id, args.scenario_label, var_kind)] = ev_v
            s.decisions[(args.item_id, args.scenario_label, var_kind)] = decision_v
            if primary_ev is None:
                primary_ev = ev_v
                primary_dec = decision_v
                primary_dec_date = dec_date_v

        assert primary_ev is not None
        assert primary_dec is not None
        s.rule_outcomes.extend([sr5, sr6, sr17, sr16])
        if claim and claim.company_id:
            pq = s.prequal_views.get(claim.company_id)
            milestones: dict[str, date] = {}
            if primary_ev.need_by:
                milestones["need_by"] = primary_ev.need_by
            s.rule_outcomes.append(check_sr_20(claim.company_id, pq, milestones))

        return ItemEvaluationViewResult(
            item_id=args.item_id,
            scenario_label=args.scenario_label,
            need_by_date=primary_ev.need_by,
            controlling_activity_ref=primary_ev.controlling_activity_ref,
            total_float_wd=primary_ev.total_float_wd,
            avail_p50_date=primary_ev.avail_p50,
            avail_p80_date=primary_ev.avail_p80,
            slack_p50_wd=primary_ev.slack_p50_wd,
            slack_p80_wd=primary_ev.slack_p80_wd,
            finish_shift_p50_wd=primary_ev.shift_p50_wd,
            finish_shift_p80_wd=primary_ev.shift_p80_wd,
            risk_class=primary_dec.risk_class,
            rule_ids=list(primary_dec.rule_ids),
            decision_date=primary_dec_date,
            computation_ids=list(primary_ev.computation_ids),
        )


class WhatIfTool(Tool[WhatIfArgs, FinishEffectViewResult]):
    name = "what_if"
    description = (
        "Simulate what-if overrides on an immutable copy of the schedule without modifying logic."
    )
    args_model = WhatIfArgs
    result_model = FinishEffectViewResult

    def __init__(self, session: ScheduleSession) -> None:
        self._session = session

    async def run(self, args: WhatIfArgs, ctx: RunContext) -> FinishEffectViewResult:
        del ctx
        s = self._session
        model = _resolve_model(s, args.schedule_id)
        base = s.base_cpm() or domain_run_cpm(model)
        overrides = [_to_override(c) for c in args.changes]
        whatif_cpm = domain_run_cpm(model, overrides=overrides)
        proj_cal = model.calendars[model.default_calendar_id]
        shift = domain_finish_effect(proj_cal, base, whatif_cpm)
        return FinishEffectViewResult(
            finish_shift_working_days=shift,
            computation_id=whatif_cpm.computation_id,
            what_if_finish_date=whatif_cpm.finish_date,
            base_finish_date=base.finish_date,
        )


class RunRiskAnalysisTool(Tool[RunRiskAnalysisArgs, RiskSummaryViewResult]):
    name = "run_risk_analysis"
    description = "Run seeded Monte Carlo Schedule Risk Analysis (SR-15)."
    args_model = RunRiskAnalysisArgs
    result_model = RiskSummaryViewResult

    def __init__(self, session: ScheduleSession) -> None:
        self._session = session

    async def run(self, args: RunRiskAnalysisArgs, ctx: RunContext) -> RiskSummaryViewResult:
        s = self._session
        model = _resolve_model(s, args.schedule_id)
        base = s.base_cpm() or domain_run_cpm(model)
        if len(model.activities) >= 500:
            ctx.events.emit(
                "tool.progress",
                {"tool": "run_risk_analysis", "iterations": args.iterations or 2000},
            )
        near_crit = int(rulepack_value(s.cfg, "near_critical_wd", default=10))
        health_status = s.health_result.health_status if s.health_result else HealthStatus.usable
        target_ids = args.item_ids or [it.item_id for it in s.items]
        item_facts: list[ItemFacts] = []
        for iid in target_ids:
            lnk = s.link_sets.get(iid) or LinkRecordSet(item_id=iid, links_by_stage={})
            chn = s.chains.get(iid) or domain_build_chain(
                model,
                lnk,
                s.choose_lead_time(iid),
                s.compliance_views.get(iid),
            )
            nb = s.need_by_overrides.get(iid)
            item_facts.append(
                ItemFacts(
                    item_id=iid,
                    scenario_label=None,
                    link=lnk,
                    chain=chn,
                    lead_time=s.choose_lead_time(iid),
                    compliance=s.compliance_views.get(iid),
                    claim=None,
                    actuals=s.actuals_by_item.get(iid, {}),
                    need_by_override=nb[0] if nb else None,
                    package_need_by=s.package_need_by,
                    health=health_status,
                    near_critical_wd=near_crit,
                )
            )
        summary = domain_run_sra(
            model,
            base,
            item_facts,
            iterations=args.iterations,
            seed=args.seed,
            cfg=s.cfg,
        )
        s.sra_summary = summary
        return RiskSummaryViewResult(
            computation_id=summary.computation_id,
            finish_p50_date=summary.finish_p50_date,
            finish_p80_date=summary.finish_p80_date,
            iterations=summary.iterations,
            seed=summary.seed,
            sensitivity_delta_p80_wd=summary.sensitivity_delta_p80_wd,
            shape_sensitive=summary.shape_sensitive,
            criticality_index=dict(summary.criticality_index),
        )


def build_toolset(
    session: ScheduleSession,
    *,
    phase_name: str | None = None,
    include_shared: bool = True,
    scheduler_fn: SchedulerFn | None = None,
) -> ToolSet:
    """Build phase-scoped ToolSet of read-only specialist tools and optional shared tools."""
    all_tools: dict[str, Tool[Any, Any]] = {
        "load_schedule": LoadScheduleTool(session),
        "query_activities": QueryActivitiesTool(session),
        "get_activity": GetActivityTool(session),
        "trace_path": TracePathTool(session),
        "run_health_checks": RunHealthChecksTool(session),
        "run_cpm": RunCpmTool(session),
        "cross_check_cpm": CrossCheckCpmTool(session, scheduler_fn=scheduler_fn),
        "propose_link": ProposeLinkTool(session),
        "build_chain": BuildChainTool(session),
        "get_lead_time": GetLeadTimeTool(session),
        "get_compliance_view": GetComplianceViewTool(session),
        "get_prequal_notices": GetPrequalNoticesTool(session),
        "get_register_row": GetRegisterRowTool(session),
        "evaluate_item": EvaluateItemTool(session),
        "what_if": WhatIfTool(session),
        "run_risk_analysis": RunRiskAnalysisTool(session),
    }
    if phase_name is not None and phase_name in PHASE_TOOL_MAP:
        allowed = set(PHASE_TOOL_MAP[phase_name])
        selected = [t for name, t in all_tools.items() if name in allowed]
    else:
        selected = list(all_tools.values())

    base = ToolSet({t.name: t for t in selected})
    if include_shared:
        base = base.merged(shared_toolset())
    return base
