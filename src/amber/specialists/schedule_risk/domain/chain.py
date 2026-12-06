"""Procurement chain assembly, single-bar split (PC-05), and milestone-pair normalisation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal

from amber.core.contract import MilestoneEvent
from amber.core.contract.tasks.schedule_risk import ChainStage, StageRow
from amber.specialists.schedule_risk.domain.calendars import workdays_between
from amber.specialists.schedule_risk.domain.events import CLOCK_ANCHOR_STAGE, pair_is_ordered
from amber.specialists.schedule_risk.models import (
    ActualInput,
    ComplianceView,
    LeadTimeStage,
    LeadTimeView,
    LinkRecordSet,
    PairPlan,
    ProcurementChain,
    ScheduleModel,
)

__all__ = ["STAGE_ORDER", "build_chain", "normalise_to_pair", "split_single_bar"]

STAGE_ORDER: tuple[ChainStage, ...] = (
    ChainStage.SUBMITTAL_PREP,
    ChainStage.SUBMITTAL_REVIEW,
    ChainStage.APPROVAL,
    ChainStage.RELEASE_PO,
    ChainStage.FABRICATION,
    ChainStage.FAT,
    ChainStage.SHIP,
    ChainStage.DELIVER,
    ChainStage.RECEIVE_INSPECT,
    ChainStage.SET,
)


def _to_working_days(duration_days: Decimal, cal_kind: str) -> Decimal:
    if cal_kind == "CALENDAR_DAYS":
        return (duration_days * Decimal("5") / Decimal("7")).quantize(Decimal("0.01"))
    return duration_days


def split_single_bar(
    bar_duration_wd: Decimal,
    lead_time_stages: Sequence[LeadTimeStage],
) -> list[StageRow]:
    """Notional split of a PC-05 single-bar duration across lead_time stage proportions."""
    if not lead_time_stages:
        return []
    total_days = sum((s.duration_days for s in lead_time_stages), Decimal("0"))
    if total_days <= 0:
        return [
            StageRow(
                stage=s.stage,
                activity_ref=None,
                duration_working_days=Decimal("0"),
                source="assumption",
                source_ref="pc05_notional_split",
            )
            for s in lead_time_stages
        ]
    return [
        StageRow(
            stage=s.stage,
            activity_ref=None,
            duration_working_days=(bar_duration_wd * s.duration_days / total_days).quantize(
                Decimal("0.01")
            ),
            source="assumption",
            source_ref="pc05_notional_split",
        )
        for s in lead_time_stages
    ]


def build_chain(
    model: ScheduleModel,
    links: LinkRecordSet,
    lead_time_view: LeadTimeView | None = None,
    compliance_view: ComplianceView | None = None,
) -> ProcurementChain:
    """Assemble ordered StageRow entries from linked schedule activities and upstream views."""
    cal = model.calendars[model.default_calendar_id]
    lt_by_stage = {s.stage: s for s in lead_time_view.stages} if lead_time_view else {}
    rows: list[StageRow] = []
    gaps: list[ChainStage] = []

    has_submittal_or_app = any(
        s in links.links_by_stage
        for s in (ChainStage.SUBMITTAL_PREP, ChainStage.SUBMITTAL_REVIEW, ChainStage.APPROVAL)
    )
    single_bar = False
    for st in (ChainStage.FABRICATION, ChainStage.DELIVER):
        lnk = links.links_by_stage.get(st)
        if lnk and lnk.activity_ref in model.activities:
            act = model.activities[lnk.activity_ref]
            if not has_submittal_or_app and act.original_duration_wd > Decimal("44"):
                single_bar = True

    for stage in STAGE_ORDER:
        lnk = links.links_by_stage.get(stage)
        if lnk is not None and lnk.activity_ref in model.activities:
            act = model.activities[lnk.activity_ref]
            rows.append(
                StageRow(
                    stage=stage,
                    activity_ref=act.activity_ref,
                    duration_working_days=act.original_duration_wd,
                    source="schedule",
                    source_ref=lnk.decision_ref or act.activity_ref,
                )
            )
            continue

        if stage in lt_by_stage:
            lt_stage = lt_by_stage[stage]
            rows.append(
                StageRow(
                    stage=stage,
                    activity_ref=None,
                    duration_working_days=_to_working_days(
                        lt_stage.duration_days, lt_stage.calendar
                    ),
                    source="lead_time",
                    source_ref=lead_time_view.result_id if lead_time_view else None,
                )
            )
            continue

        if (
            stage == ChainStage.SUBMITTAL_REVIEW
            and compliance_view is not None
            and compliance_view.review_due_date is not None
        ):
            due_wd = Decimal(
                max(0, workdays_between(cal, model.data_date, compliance_view.review_due_date))
            )
            rows.append(
                StageRow(
                    stage=stage,
                    activity_ref=None,
                    duration_working_days=due_wd,
                    source="compliance",
                    source_ref=compliance_view.result_id,
                )
            )
            continue

        if (single_bar and stage == ChainStage.SUBMITTAL_REVIEW) or not links.links_by_stage:
            gaps.append(stage)

    return ProcurementChain(
        item_id=links.item_id,
        stages=tuple(rows),
        gaps=tuple(gaps),
        lead_time_result_id=lead_time_view.result_id if lead_time_view else None,
        lead_time_finding_id=lead_time_view.finding_id if lead_time_view else None,
        milestone_pair=lead_time_view.milestone_pair if lead_time_view else None,
        single_bar=single_bar,
    )


def normalise_to_pair(
    view: LeadTimeView,
    chain: ProcurementChain,
    actuals: Mapping[MilestoneEvent, ActualInput] = {},
) -> PairPlan:
    """Validate how lead_time (start_event, end_event) attaches to our procurement chain."""
    start = view.milestone_pair.start_event
    end = view.milestone_pair.end_event
    if end != "DELIVERED_TO_SITE":
        return PairPlan(
            ok=False, start_event=start, end_event=end, reason="end_event_not_delivered"
        )
    if not pair_is_ordered(start, end):
        return PairPlan(
            ok=False, start_event=start, end_event=end, reason="unordered_milestone_pair"
        )

    anchor_stage = CLOCK_ANCHOR_STAGE.get(start)
    anchored_stages = {row.stage for row in chain.stages if row.activity_ref is not None}
    has_stage_anchor = anchor_stage is not None and anchor_stage in anchored_stages
    if not has_stage_anchor and start not in actuals:
        return PairPlan(ok=False, start_event=start, end_event=end, reason="start_event_unanchored")

    return PairPlan(ok=True, start_event=start, end_event=end)
