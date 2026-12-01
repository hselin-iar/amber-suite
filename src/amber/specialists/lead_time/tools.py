"""Read-only lead-time tools for the shared pipeline runner."""

from datetime import date, timedelta
from typing import Literal, Self

from pydantic import model_validator

from amber.core.contract import EquipmentClass, OpenModel, StrictModel
from amber.core.contract.tasks.lead_time import (
    SUBCLASS_TO_COARSE,
    Calendar,
    CheckQuoteTask,
    EquipmentSubclass,
    EstimateLeadTimeTask,
    RefById,
)
from amber.core.specialist import RunContext
from amber.core.tools.base import Tool, ToolArgsInvalid, ToolSet
from amber.core.tools.shared import GetFindingArgs, shared_toolset
from amber.specialists.lead_time.config import SizeBandTable
from amber.specialists.lead_time.domain.classify import build_class_key, size_band
from amber.specialists.lead_time.domain.units import WorkCalendar
from amber.specialists.lead_time.reader import LeadTimeFindingReader, LeadTimeFindingView


class LeadTimeGetFindingTool(Tool[GetFindingArgs, LeadTimeFindingView]):
    name = "get_finding"
    description = "Read the lead-time fields of an upstream finding by ID."
    args_model = GetFindingArgs
    result_model = LeadTimeFindingView

    async def run(self, args: GetFindingArgs, ctx: RunContext) -> LeadTimeFindingView:
        return LeadTimeFindingReader(ctx.findings).get(args.finding_id)


class LtClassifyArgs(StrictModel):
    item_id: str
    equipment_subclass: EquipmentSubclass
    subclass_quote: str | None = None
    subclass_quote_ref: RefById | None = None


class LtClassifyResult(OpenModel):
    class_key: str | None = None
    coarse: EquipmentClass
    size_band: str | None = None
    above_top_band: bool = False
    error: Literal["inconsistent_with_coarse", "rating_needed", "unresolvable"] | None = None


class LtClassifyTool(Tool[LtClassifyArgs, LtClassifyResult]):
    name = "lt_classify"
    description = "Classify a request item against the configured equipment size bands."
    args_model = LtClassifyArgs
    result_model = LtClassifyResult

    def __init__(self, bands: SizeBandTable) -> None:
        self._bands = bands

    async def run(self, args: LtClassifyArgs, ctx: RunContext) -> LtClassifyResult:
        task = ctx.request.task
        items = (
            [CheckQuoteTask.model_validate(task).item]
            if "item" in task
            else EstimateLeadTimeTask.model_validate(task).items
        )
        item = next((entry for entry in items if entry.item_id == args.item_id), None)
        if item is None:
            raise ToolArgsInvalid("item_id is outside the lead-time request")
        subclass = args.equipment_subclass
        coarse = SUBCLASS_TO_COARSE[subclass]
        if item.equipment_class is None:
            return LtClassifyResult(coarse=coarse, error="unresolvable")
        if coarse != item.equipment_class:
            return LtClassifyResult(coarse=item.equipment_class, error="inconsistent_with_coarse")
        band = size_band(subclass, item.rating, item.voltage_kv, self._bands)
        if band.band is None:
            return LtClassifyResult(coarse=coarse, error="rating_needed")
        return LtClassifyResult(
            coarse=coarse,
            class_key=build_class_key(
                subclass, band.band, item.construction, item.origin, item.testing
            ),
            size_band=band.band,
            above_top_band=band.above_top,
        )


class LtDatesArgs(StrictModel):
    start_date: date
    days: int
    calendar: Calendar
    calendar_id: str | None = None

    @model_validator(mode="after")
    def require_working_calendar(self) -> Self:
        if self.calendar == "WORKING_DAYS" and not self.calendar_id:
            raise ValueError("calendar_id is required for WORKING_DAYS")
        return self


class LtDatesResult(OpenModel):
    date: date


class LtDatesTool(Tool[LtDatesArgs, LtDatesResult]):
    name = "lt_dates"
    description = "Add calendar days or working days to a date."
    args_model = LtDatesArgs
    result_model = LtDatesResult

    async def run(self, args: LtDatesArgs, ctx: RunContext) -> LtDatesResult:
        if args.calendar == "CALENDAR_DAYS":
            return LtDatesResult(date=args.start_date + timedelta(days=args.days))
        assert args.calendar_id is not None
        calendar = WorkCalendar.from_id(args.calendar_id, reference_year=args.start_date.year)
        return LtDatesResult(date=calendar.add_working_days(args.start_date, args.days))


def build_toolset(ctx: RunContext, *, bands: SizeBandTable) -> ToolSet:
    shared = shared_toolset()
    return ToolSet.of(
        *(shared[name] for name in shared if name != "get_finding"),
        LeadTimeGetFindingTool(),
        LtClassifyTool(bands),
        LtDatesTool(),
    )
