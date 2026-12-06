"""Decision date computation for first controllable procurement stage (DOC3 §P.3.2)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any

from amber.core.contract.tasks.schedule_risk import ChainStage
from amber.specialists.schedule_risk.domain.calendars import add_workdays
from amber.specialists.schedule_risk.models import (
    CpmResult,
    ItemEvaluation,
    ProcurementChain,
    ScheduleModel,
)

__all__ = ["latest_start_for"]

_CONTROLLABLE_STAGES: tuple[ChainStage, ...] = (
    ChainStage.SUBMITTAL_PREP,
    ChainStage.SUBMITTAL_REVIEW,
    ChainStage.APPROVAL,
    ChainStage.RELEASE_PO,
)


def latest_start_for(
    model: ScheduleModel,
    base: CpmResult,
    chain: ProcurementChain,
    ev: ItemEvaluation,
    cfg: Mapping[str, Any],
) -> date | None:
    """Return latest controllable stage start so avail_p80 <= need_by, or None if impossible."""
    del cfg
    if ev.need_by is None or ev.slack_p80_wd is None:
        return None

    stage_by_kind = {row.stage: row.activity_ref for row in chain.stages if row.activity_ref}
    first_ref: str | None = None
    for st in _CONTROLLABLE_STAGES:
        ref = stage_by_kind.get(st)
        if ref and ref in base.es:
            first_ref = ref
            break
    if first_ref is None:
        return None

    cal_id = model.activities[first_ref].calendar_id or model.default_calendar_id
    cal = model.calendars.get(cal_id, model.calendars[model.default_calendar_id])
    candidate = add_workdays(cal, base.es[first_ref], ev.slack_p80_wd)
    if candidate < model.data_date:
        return None
    return candidate
