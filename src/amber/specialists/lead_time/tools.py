"""Read-only lead-time tools for the shared pipeline runner."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal, Self

from pydantic import ConfigDict, Field, field_validator, model_validator

from amber.core.contract import (
    ClockStart,
    DataClass,
    EquipmentClass,
    Locator,
    OpenModel,
    StrictModel,
)
from amber.core.contract.ids import digest26
from amber.core.contract.tasks.lead_time import (
    SUBCLASS_TO_COARSE,
    Calendar,
    CheckQuoteTask,
    ConversionLine,
    DriverLine,
    EquipmentSubclass,
    EstimateLeadTimeTask,
    EstimateMethod,
    EvidenceRowRecord,
    MilestonePair,
    PoolMethod,
    Quantiles,
    QuoteDayType,
    QuoteUnit,
    RefById,
    Stage,
    StageCode,
)
from amber.core.evidence import CiteError
from amber.core.specialist import RunContext
from amber.core.tools.base import Tool, ToolArgsInvalid, ToolSet, record_evidence
from amber.core.tools.shared import GetFindingArgs, shared_toolset
from amber.specialists.lead_time.config import SizeBandTable
from amber.specialists.lead_time.domain.classify import build_class_key, size_band
from amber.specialists.lead_time.domain.clock import normalize_range, resolve_day_type
from amber.specialists.lead_time.domain.estimate import EstimateCfg, compute_estimate
from amber.specialists.lead_time.domain.units import (
    WorkCalendar,
    round_days,
    to_days,
    to_target_calendar,
)
from amber.specialists.lead_time.models import (
    ClockContext,
    ExpertEstimate,
    ItemContext,
    NormalizedRange,
    QuoteRecord,
)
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


def build_toolset(
    ctx: RunContext,
    *,
    bands: SizeBandTable,
    timings: Mapping[tuple[str, str], VerifiedClockInput],
    months_to_days: Decimal,
    estimates: Mapping[str, EstimateInputs],
) -> ToolSet:
    shared = shared_toolset()
    return ToolSet.of(
        *(shared[name] for name in shared if name != "get_finding"),
        LeadTimeGetFindingTool(),
        LtClassifyTool(bands),
        LtDatesTool(),
        LtExtractQuoteTool(),
        LtNormalizeClockTool(timings, months_to_days=months_to_days),
        LtComputeEstimateTool(estimates),
    )


type QuoteField = Literal[
    "figure",
    "unit",
    "day_type",
    "clock_phrase",
    "end_phrase",
    "incoterm",
    "quote_date",
    "valid_until",
    "quantity",
    "terms",
    "deposit",
    "expedite",
    "supersedes",
]

_PRICE_TEXT = re.compile(r"[$€£¥₹]|\b(?:price|pricing|cost|subtotal|USD|EUR|GBP|INR)\b", re.I)


class QuoteFieldClaim(StrictModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    field: QuoteField
    quote: str = Field(min_length=1)
    page: int = Field(ge=1)

    @field_validator("quote")
    @classmethod
    def delivery_text_only(cls, value: str) -> str:
        if _PRICE_TEXT.search(value):
            raise ValueError("Price text is outside the delivery-field allowlist.")
        return value


class LtExtractQuoteArgs(StrictModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    document_id: str
    fields: list[QuoteFieldClaim]


class RejectedQuoteField(OpenModel):
    field: QuoteField
    verifier_message: str


class LtExtractQuoteResult(OpenModel):
    quote_id: str | None
    accepted_fields: list[QuoteField]
    rejected: list[RejectedQuoteField]


class LtExtractQuoteTool(Tool[LtExtractQuoteArgs, LtExtractQuoteResult]):
    name = "lt_extract_quote"
    description = "Verify allowlisted delivery claims against a scoped quote document."
    args_model = LtExtractQuoteArgs
    result_model = LtExtractQuoteResult

    async def run(self, args: LtExtractQuoteArgs, ctx: RunContext) -> LtExtractQuoteResult:
        self.check_document(ctx, args.document_id)
        result = LtExtractQuoteResult(quote_id=None, accepted_fields=[], rejected=[])
        page_count = ctx.docs.page_count(args.document_id)
        for claim in args.fields:
            if claim.field in result.accepted_fields:
                reason = "A verified claim for this field already exists."
            else:
                reason = self._verify_claim(args.document_id, claim, page_count, ctx, result)
            if reason:
                result.rejected.append(
                    RejectedQuoteField(field=claim.field, verifier_message=reason)
                )
        return result

    @staticmethod
    def _verify_claim(
        document_id: str,
        claim: QuoteFieldClaim,
        page_count: int,
        ctx: RunContext,
        result: LtExtractQuoteResult,
    ) -> str | None:
        if _PRICE_TEXT.search(claim.quote):
            return "Price text is outside the delivery-field allowlist."
        if claim.page > page_count:
            return "Claim page is outside the document."
        text = ctx.docs.page(document_id, claim.page).text
        start = text.find(claim.quote)
        if start < 0:
            return "Claim text was not found on the cited page."
        locator = Locator(page=claim.page, bbox=None, char_span=(start, start + len(claim.quote)))
        try:
            evidence = ctx.docs.cite(document_id, locator, claim.quote, side="quote")
        except CiteError:
            return "The delivery text could not be cited at the stated locator."
        if evidence.data_class == DataClass.PRICE:
            return "The locator covers price evidence."
        if not ctx.verifier.verify(evidence).verified:
            return "The cited delivery text failed verification."
        record_evidence(evidence.model_copy(update={"verified": True}))
        result.accepted_fields.append(claim.field)
        if claim.field == "figure":
            result.quote_id = "QT-" + digest26([document_id, evidence.evidence_id])
        return None


@dataclass(frozen=True)
class VerifiedClockInput:
    low: Decimal
    high: Decimal
    unit: QuoteUnit
    day_type: QuoteDayType
    source_start: ClockStart
    source_end: ClockStart
    phrase: str | None
    target: MilestonePair
    stages: ClockContext
    anchor: date | None = None


class LtNormalizeClockArgs(StrictModel):
    ref: str
    item_id: str


class NormalizedRangeView(OpenModel):
    low_days: int
    high_days: int
    lines: list[ConversionLine]
    assumed_rules: list[str]
    bridge_impossible: StageCode | Literal["PRE_PO"] | None


class LtNormalizeClockTool(Tool[LtNormalizeClockArgs, NormalizedRangeView]):
    name = "lt_normalize_clock"
    description = "Normalize a verified delivery range to an item's milestone clock by reference."
    args_model = LtNormalizeClockArgs
    result_model = NormalizedRangeView

    def __init__(
        self, timings: Mapping[tuple[str, str], VerifiedClockInput], *, months_to_days: Decimal
    ) -> None:
        self._timings = timings
        self._months_to_days = months_to_days

    async def run(self, args: LtNormalizeClockArgs, ctx: RunContext) -> NormalizedRangeView:
        timing = self._timings.get((args.item_id, args.ref))
        if timing is None:
            raise ToolArgsInvalid("The verified timing reference is not available for this item.")
        day_type, assumed_day_rule = resolve_day_type(timing.day_type, timing.phrase)
        calendar_id = timing.target.calendar_id
        calendar = (
            WorkCalendar.from_id(
                calendar_id, reference_year=(timing.anchor or ctx.clock.now().date()).year
            )
            if calendar_id
            else None
        )
        low, high = (
            to_target_calendar(
                to_days(value, timing.unit, months_to_days=self._months_to_days),
                day_type,
                timing.target.calendar,
                calendar,
                timing.anchor,
            )
            for value in (timing.low, timing.high)
        )
        normalized = normalize_range(
            args.ref,
            round_days(low, kind="p10"),
            round_days(high, kind="p80"),
            timing.source_start,
            timing.source_end,
            timing.target,
            timing.stages,
            timing.phrase,
        )
        assumptions = set(normalized.assumed_rules)
        if assumed_day_rule:
            assumptions.add(assumed_day_rule)
        return NormalizedRangeView(
            low_days=normalized.low_days,
            high_days=normalized.high_days,
            lines=list(normalized.lines),
            assumed_rules=sorted(assumptions),
            bridge_impossible=normalized.bridge_impossible,
        )


@dataclass(frozen=True)
class EstimateInputs:
    item: ItemContext
    rows: Mapping[str, tuple[EvidenceRowRecord, NormalizedRange]]
    quotes: Mapping[str, tuple[QuoteRecord, NormalizedRange]]
    experts: Mapping[str, ExpertEstimate]
    config: EstimateCfg


class LtComputeEstimateArgs(StrictModel):
    item_id: str
    row_ids: list[str]
    quote_ids: list[str]
    expert_ids: list[str]


class EstimateDraftView(OpenModel):
    quantiles: Quantiles
    method: EstimateMethod
    linear_pool: Quantiles | None
    quantile_average: Quantiles | None
    released_pool: PoolMethod | None
    stages: list[Stage]
    drivers: list[DriverLine]
    band: Literal["low", "medium", "high"]
    calibrated: bool


class LtComputeEstimateTool(Tool[LtComputeEstimateArgs, EstimateDraftView]):
    name = "lt_compute_estimate"
    description = "Compute a lead-time estimate from normalized references for one item."
    args_model = LtComputeEstimateArgs
    result_model = EstimateDraftView

    def __init__(self, inputs: Mapping[str, EstimateInputs]) -> None:
        self._inputs = inputs

    async def run(self, args: LtComputeEstimateArgs, ctx: RunContext) -> EstimateDraftView:
        try:
            inputs = self._inputs[args.item_id]
            rows = [inputs.rows[ref] for ref in dict.fromkeys(args.row_ids)]
            quotes = [inputs.quotes[ref] for ref in dict.fromkeys(args.quote_ids)]
            experts = [inputs.experts[ref] for ref in dict.fromkeys(args.expert_ids)]
        except KeyError as exc:
            raise ToolArgsInvalid("An estimate reference is not available for this item.") from exc
        result = compute_estimate(
            inputs.item,
            [normalized for _, normalized in rows],
            {row.row_id: row for row, _ in rows},
            quotes,
            experts,
            inputs.config,
        )
        return EstimateDraftView(
            quantiles=result.quantiles,
            method=result.method,
            linear_pool=result.pool.linear_pool if result.pool else None,
            quantile_average=result.pool.quantile_average if result.pool else None,
            released_pool=result.pool.released if result.pool else None,
            stages=list(result.stages),
            drivers=list(result.drivers),
            band=result.band,
            calibrated=result.calibrated,
        )
