"""Read-only lead-time tools for the shared pipeline runner."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import ConfigDict, Field, TypeAdapter, field_validator, model_validator

from amber.core.contract import (
    ClockStart,
    DataClass,
    EquipmentClass,
    Evidence,
    FetchReceipt,
    Locator,
    OpenModel,
    StrictModel,
)
from amber.core.contract.events import TraceBlobRef
from amber.core.contract.ids import digest26
from amber.core.contract.tasks.lead_time import (
    CLASS_KEY_PATTERN,
    SUBCLASS_TO_COARSE,
    Calendar,
    CheckQuoteTask,
    Construction,
    ConversionLine,
    DriverLine,
    EquipmentSubclass,
    EstimateLeadTimeTask,
    EstimateMethod,
    EvidenceRowRecord,
    MilestonePair,
    PoolMethod,
    Quantiles,
    QuoteCheckPayload,
    QuoteDayType,
    QuoteUnit,
    RefById,
    RowRejectReason,
    Stage,
    StageCode,
)
from amber.core.evidence import CiteError
from amber.core.fetch import FetchRefused
from amber.core.llm import to_local_safe
from amber.core.specialist import RunContext
from amber.core.tools import Tool, ToolArgsInvalid, ToolSet, record_evidence, shared_toolset
from amber.core.verifier import Claim
from amber.specialists.lead_time.adapters.sources_registry import SourceRegistryEntry
from amber.specialists.lead_time.config import ClockPhraseTable, SizeBandTable
from amber.specialists.lead_time.domain.asof import AsOfMissing, parse_as_of
from amber.specialists.lead_time.domain.classify import build_class_key, size_band
from amber.specialists.lead_time.domain.clock import (
    map_end_phrase,
    map_start_phrase,
    normalize_range,
    resolve_day_type,
)
from amber.specialists.lead_time.domain.estimate import EstimateCfg, compute_estimate
from amber.specialists.lead_time.domain.pools import NoComponents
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


class LeadTimeGetFindingArgs(StrictModel):
    finding_id: str


class LeadTimeGetFindingTool(Tool[LeadTimeGetFindingArgs, LeadTimeFindingView]):
    name = "get_finding"
    description = "Read the lead-time fields of an upstream finding by ID."
    args_model = LeadTimeGetFindingArgs
    result_model = LeadTimeFindingView

    async def run(self, args: LeadTimeGetFindingArgs, ctx: RunContext) -> LeadTimeFindingView:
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


def _build_default_bands_table() -> SizeBandTable:
    return {}


class _LtClassifyLocalArgs(StrictModel):
    item_id: str
    equipment_subclass: EquipmentSubclass
    subclass_quote: str | None = None
    document_id: str | None = None
    finding_id: str | None = None


class _LtExtractQuoteLocalArgs(StrictModel):
    document_id: str
    field: QuoteField
    quote: str = Field(min_length=1)
    page: int = Field(ge=1)


LOCAL_SCHEMA_DIR = Path(__file__).resolve().parents[4] / "schemas" / "local"


def flat_schemas() -> dict[str, dict[str, Any]]:
    """Local-safe JSON schemas for lead_time tools and two-step formatting (DOC3 §P.4)."""
    models: dict[str, type[StrictModel]] = {
        "lead_time_classify": _LtClassifyLocalArgs,
        "lead_time_dates": LtDatesArgs,
        "lead_time_extract_quote": _LtExtractQuoteLocalArgs,
        "lead_time_propose_row": LtProposeRowArgs,
        "lead_time_registry_sources": LtRegistrySourcesArgs,
    }
    return {name: to_local_safe(model.model_json_schema()) for name, model in models.items()}


def _render_schema(schema: Mapping[str, Any]) -> str:
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def write_local_schemas(out_dir: Path = LOCAL_SCHEMA_DIR, *, check: bool = False) -> list[Path]:
    """Write (or compare when ``check=True``) local-safe schemas; return stale paths."""
    stale: list[Path] = []
    for name, schema in sorted(flat_schemas().items()):
        path = out_dir / f"{name}.json"
        text = _render_schema(schema)
        if path.exists() and path.read_text(encoding="utf-8") == text:
            continue
        stale.append(path)
        if not check:
            out_dir.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
    return stale


def build_default_toolset(
    ctx: RunContext,
    *,
    bands: SizeBandTable | None = None,
    sources: Sequence[SourceRegistryEntry] = (),
) -> ToolSet:
    """Read-only toolset for AgentLoop phases respecting private snapshot policy."""
    shared = shared_toolset()
    tools_list: list[Tool[Any, Any]] = [
        *(shared[name] for name in shared if name != "get_finding"),
        LeadTimeGetFindingTool(),
        LtDatesTool(),
        LtExtractQuoteTool(),
        LtClassifyTool(bands if bands is not None else _build_default_bands_table()),
        LtRegistrySourcesTool(sources),
    ]
    if ctx.profile.kind != "private" and ctx.profile.location_policy != "LOCAL_ONLY" and sources:
        tools_list.append(FetchPageTool(sources))
    unique = {tool.name: tool for tool in tools_list}
    return ToolSet.of(*unique.values())


def build_toolset(
    ctx: RunContext,
    *,
    bands: SizeBandTable,
    timings: Mapping[tuple[str, str], VerifiedClockInput],
    months_to_days: Decimal,
    estimates: Mapping[str, EstimateInputs],
    sources: Sequence[SourceRegistryEntry],
    clocks: ClockPhraseTable,
    proposed_rows: MutableMapping[str, EvidenceRowRecord],
) -> ToolSet:
    shared = shared_toolset()
    fetched: dict[str, FetchedSource] = {}
    private = ctx.profile.location_policy == "LOCAL_ONLY" or ctx.profile.kind == "private"
    core_tools: list[Tool[Any, Any]] = [
        *(shared[name] for name in shared if name != "get_finding"),
        LeadTimeGetFindingTool(),
        LtClassifyTool(bands),
        LtDatesTool(),
        LtExtractQuoteTool(),
        LtNormalizeClockTool(timings, months_to_days=months_to_days),
        LtComputeEstimateTool(estimates),
        LtCheckQuoteTool(estimates),
        LtRegistrySourcesTool(sources),
        LtProposeRowTool(fetched, proposed_rows, clocks),
    ]
    if not private:
        core_tools.append(FetchPageTool(sources, fetched=fetched))
    return ToolSet.of(*core_tools)


_SOURCE_RANK = {"R1": 0, "R2": 1, "M": 2, "R3": 3, "R4": 4}
_INTEGER_SETTING = TypeAdapter(int)


class LtRegistrySourcesArgs(StrictModel):
    class_key: str = Field(pattern=CLASS_KEY_PATTERN)


class LtRegistrySourcesResult(OpenModel):
    sources: list[SourceRegistryEntry]


class LtRegistrySourcesTool(Tool[LtRegistrySourcesArgs, LtRegistrySourcesResult]):
    name = "lt_registry_sources"
    description = "List configured sources for a lead-time class, ranked by source quality."
    args_model = LtRegistrySourcesArgs
    result_model = LtRegistrySourcesResult

    def __init__(self, sources: Sequence[SourceRegistryEntry]) -> None:
        self._sources = tuple(sources)

    async def run(self, args: LtRegistrySourcesArgs, ctx: RunContext) -> LtRegistrySourcesResult:
        subclass = args.class_key.split("|", maxsplit=1)[0]
        top_k = _INTEGER_SETTING.validate_python(ctx.rulepack["top_k_sources"], strict=True)
        if top_k < 0:
            raise ValueError("top_k_sources must be nonnegative")
        relevant = [
            row
            for row in self._sources
            if row.rank in _SOURCE_RANK and subclass in row.class_subclasses
        ]
        relevant.sort(key=lambda row: (_SOURCE_RANK[row.rank], row.source_id))
        return LtRegistrySourcesResult(sources=relevant[:top_k])


class FetchPageArgs(StrictModel):
    source_id: str


class FetchPageResult(OpenModel):
    page_id: str
    content_hash: str
    retrieved_at: datetime
    fetch_receipt_id: str
    text_ref: TraceBlobRef
    truncated: bool


@dataclass(frozen=True)
class FetchedSource:
    source: SourceRegistryEntry
    receipt: FetchReceipt


class FetchPageTool(Tool[FetchPageArgs, FetchPageResult]):
    name = "fetch_page"
    description = "Read an allowlisted lead-time source from the active snapshot by source ID."
    args_model = FetchPageArgs
    result_model = FetchPageResult

    def __init__(
        self,
        sources: Sequence[SourceRegistryEntry],
        *,
        fetched: MutableMapping[str, FetchedSource] | None = None,
    ) -> None:
        self._sources = {row.source_id: row for row in sources}
        self._fetched: MutableMapping[str, FetchedSource] = fetched if fetched is not None else {}

    async def run(self, args: FetchPageArgs, ctx: RunContext) -> FetchPageResult:
        source = self._sources.get(args.source_id)
        if source is None:
            raise ToolArgsInvalid("source_id is not registered for lead time")
        if (
            source.rank not in _SOURCE_RANK
            or source.storage_allowed != "snapshot"
            or not source.url
        ):
            raise ToolArgsInvalid("source_id is not eligible for snapshot fetches")
        if ctx.fetch is None:
            raise ToolArgsInvalid("source_id has no active snapshot page")
        budget = _INTEGER_SETTING.validate_python(
            ctx.rulepack["page_section_max_tokens"], strict=True
        )
        if budget <= 0:
            raise ValueError("page_section_max_tokens must be positive")
        page = await ctx.fetch.fetch_snapshot_source(source.source_id, url=source.url)
        if isinstance(page, FetchRefused):
            raise ToolArgsInvalid(f"Snapshot fetch refused: {page.code}")
        if (
            page.receipt.provider != "snapshot"
            or page.receipt.url != source.url
            or page.receipt.terms_decision != "allowed"
        ):
            raise ToolArgsInvalid("The receipt does not authorize the registered snapshot source")
        self.check_document(ctx, page.document_id)
        text = "\n".join(
            line
            for number in range(1, page.page_count + 1)
            for line in ctx.docs.page(page.document_id, number).text.splitlines()
            if not _PRICE_TEXT.search(line)
        ).encode()
        # A UTF-8 byte cap upper-bounds tokens and keeps the reference provider-independent.
        limited = text[:budget].decode(errors="ignore").encode()
        self._fetched[page.document_id] = FetchedSource(source, page.receipt)
        return FetchPageResult(
            page_id=page.document_id,
            content_hash=page.receipt.content_hash,
            retrieved_at=page.receipt.fetched_at,
            fetch_receipt_id=page.receipt.receipt_id,
            text_ref=ctx.blobs.put(limited, data_class=DataClass.INTERNAL),
            truncated=len(limited) < len(text),
        )


_DURATION = re.compile(
    r"(?<![\d.])(?P<low>\d+(?:\.\d+)?)"
    r"(?:\s*(?:to|[-\u2013\u2014])\s*(?P<high>\d+(?:\.\d+)?))?"
    r"\s+(?P<unit>days?|weeks?|months?)\b",
    re.IGNORECASE,
)
_OPEN_DURATION = re.compile(r"\b(?:over|at least|more than)\b|[>≥]", re.IGNORECASE)
_CLASS_PARTS = TypeAdapter(tuple[EquipmentSubclass, str, Construction, str, str])


class LtProposeRowArgs(StrictModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    page_id: str
    figure_quote: str = Field(min_length=1, max_length=200)
    low: Decimal = Field(gt=0)
    high: Decimal | None = Field(default=None, gt=0)
    unit: QuoteUnit
    class_key: str = Field(pattern=CLASS_KEY_PATTERN)
    as_of_text: str | None = None
    clock_text: str | None = None
    end_text: str | None = None
    original_source: str
    original_source_quote: str | None = None
    paired_figure_quote: str | None = Field(default=None, max_length=200)

    @field_validator(
        "figure_quote",
        "as_of_text",
        "clock_text",
        "end_text",
        "original_source",
        "original_source_quote",
        "paired_figure_quote",
    )
    @classmethod
    def delivery_text_only(cls, value: str | None) -> str | None:
        if value is not None and _PRICE_TEXT.search(value):
            raise ValueError("Price text is outside the delivery-field allowlist.")
        return value


class LtProposeRowResult(OpenModel):
    row_id: str | None = None
    accepted: bool = False
    reject_reason: RowRejectReason | None = None


def _parse_duration(quote: str, unit: QuoteUnit) -> tuple[Decimal, Decimal | None] | None:
    matches = list(_DURATION.finditer(quote))
    if len(matches) != 1:
        return None
    figure = matches[0]
    if figure["unit"].lower().rstrip("s") != unit.rstrip("s"):
        return None
    low = Decimal(figure["low"])
    high = Decimal(figure["high"]) if figure["high"] is not None else None
    return (low, high) if low > 0 and (high is None or high >= low) else None


class LtProposeRowTool(Tool[LtProposeRowArgs, LtProposeRowResult]):
    name = "lt_propose_row"
    description = "Verify a proposed lead-time evidence range against a fetched page."
    args_model = LtProposeRowArgs
    result_model = LtProposeRowResult

    def __init__(
        self,
        fetched: Mapping[str, FetchedSource],
        rows: MutableMapping[str, EvidenceRowRecord],
        clocks: ClockPhraseTable,
    ) -> None:
        self._fetched = fetched
        self._rows = rows
        self._clocks = clocks

    async def run(self, args: LtProposeRowArgs, ctx: RunContext) -> LtProposeRowResult:
        fetched = self._fetched.get(args.page_id)
        if fetched is None or fetched.receipt.terms_decision != "allowed":
            return LtProposeRowResult(reject_reason="terms_denied")
        source, receipt = fetched.source, fetched.receipt
        if source.rank == "D":
            return LtProposeRowResult(reject_reason="draft_rank_not_pooled")
        if source.rank == "C":
            return LtProposeRowResult(reject_reason="terms_denied")
        subclass, size_band, construction, _, _ = _CLASS_PARTS.validate_python(
            tuple(args.class_key.split("|"))
        )
        if subclass not in source.class_subclasses:
            return LtProposeRowResult(reject_reason="class_mismatch")
        if args.original_source.casefold() not in {
            source.publisher.casefold(),
            (source.original_source_key_hint or source.source_id).casefold(),
        }:
            return LtProposeRowResult(reject_reason="attribution_conflict")
        if _parse_duration(args.figure_quote, args.unit) != (args.low, args.high):
            return LtProposeRowResult(reject_reason="number_parse_mismatch")
        low, high = args.low, args.high or args.low
        paired = args.paired_figure_quote
        flags: list[str] = []
        if paired is not None:
            second = _parse_duration(paired, args.unit)
            if second is None:
                return LtProposeRowResult(reject_reason="number_parse_mismatch")
            low, high = min(low, second[0]), max(high, second[1] or second[0])
            if second != (args.low, args.high):
                flags.append("internal_inconsistency")
        try:
            period = parse_as_of(args.as_of_text, None)
        except AsOfMissing:
            return LtProposeRowResult(reject_reason="uncited_figure")
        self.check_document(ctx, args.page_id)
        quotes = tuple(
            dict.fromkeys(
                quote
                for quote in (
                    args.figure_quote,
                    paired,
                    args.as_of_text,
                    args.clock_text,
                    args.end_text,
                    args.original_source_quote,
                )
                if quote
            )
        )
        evidence: list[Evidence] = []
        for quote in quotes:
            cited = self._verified_quote(ctx, args.page_id, quote)
            if cited is None:
                reason = (
                    "figure_not_on_page"
                    if quote in (args.figure_quote, paired)
                    else "uncited_figure"
                )
                return LtProposeRowResult(reject_reason=reason)
            evidence.append(cited)
        month_days = TypeAdapter(Decimal).validate_python(ctx.rulepack["months_to_days"])
        end_event, end_rule = map_end_phrase(args.end_text, None, self._clocks)
        if end_rule is not None:
            flags.append(end_rule)
        open_ended = args.high is None and bool(_OPEN_DURATION.search(args.figure_quote))
        row_id = "ROW-" + digest26([source.source_id, receipt.content_hash, args.figure_quote])
        if row_id in self._rows:
            return LtProposeRowResult(reject_reason="duplicate_of_original")
        self._rows[row_id] = EvidenceRowRecord(
            row_id=row_id,
            source_id=source.source_id,
            url=receipt.final_url,
            publisher=source.publisher,
            original_source_key=source.original_source_key_hint or source.source_id,
            original_source_name=source.publisher,
            publish_date=None,
            as_of_start=period.start,
            as_of_end=period.end,
            retrieved_at=receipt.fetched_at,
            content_hash=receipt.content_hash,
            page_quote=args.figure_quote,
            equipment_class=subclass,
            size_band=size_band,
            construction=construction,
            low_weeks=to_days(low, args.unit, months_to_days=month_days) / 7,
            high_weeks=to_days(high, args.unit, months_to_days=month_days) / 7,
            point_value=low == high and not open_ended,
            open_ended=open_ended,
            clock_start_event=map_start_phrase(args.clock_text or "", self._clocks),
            clock_end_event=end_event,
            clock_phrase_quote=args.clock_text,
            rank=source.rank,
            tier="T4A_REFERENCE_ROW",
            verified=True,
            verifier_log={"flags": flags, "evidence_ids": [item.evidence_id for item in evidence]},
            snapshot_id=ctx.request.snapshot_id,
        )
        for item in evidence:
            record_evidence(item)
        return LtProposeRowResult(row_id=row_id, accepted=True)

    @staticmethod
    def _verified_quote(ctx: RunContext, document_id: str, quote: str) -> Evidence | None:
        if len(quote.split()) > 15:
            return None
        for number in range(1, ctx.docs.page_count(document_id) + 1):
            page = ctx.docs.page(document_id, number)
            start = page.text.find(quote)
            if start < 0:
                continue
            end = start + len(quote)
            spans = [
                span
                for token in page.tokens
                if (span := token.char_span) is not None and span[0] < end and start < span[1]
            ]
            if spans:
                start, end = min(start, spans[0][0]), max(end, spans[-1][1])
            locator = Locator(page=number, bbox=None, char_span=(start, end))
            try:
                item = ctx.docs.cite(document_id, locator, quote, side="web", tier="document_text")
            except CiteError:
                return None
            if (
                item.data_class != DataClass.PRICE
                and ctx.verifier.verify(item, Claim(value=quote)).verified
            ):
                return item.model_copy(update={"verified": True})
        return None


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


class LtCheckQuoteArgs(StrictModel):
    quote_id: str
    item_id: str


class LtCheckQuoteTool(Tool[LtCheckQuoteArgs, QuoteCheckPayload]):
    name = "lt_check_quote"
    description = "Check a verified quote against its item and class reference range."
    args_model = LtCheckQuoteArgs
    result_model = QuoteCheckPayload

    def __init__(self, inputs: Mapping[str, EstimateInputs]) -> None:
        self._inputs = inputs

    async def run(self, args: LtCheckQuoteArgs, ctx: RunContext) -> QuoteCheckPayload:
        try:
            inputs = self._inputs[args.item_id]
            quote, duration = inputs.quotes[args.quote_id]
        except KeyError as exc:
            raise ToolArgsInvalid("The quote reference is not available for this item.") from exc
        missing: list[Literal["validity", "quantity", "terms", "clock_start"]] = []
        if quote.valid_until is None:
            missing.append("validity")
        if quote.quantity is None:
            missing.append("quantity")
        if not (quote.incoterm or quote.terms_notes or quote.evidence_ids.get("terms")):
            missing.append("terms")
        if not quote.clock_phrase_quote or quote.clock_start_event == "UNKNOWN":
            missing.append("clock_start")
        today = ctx.clock.now().date()
        age = (today - quote.quote_date).days if quote.quote_date else None
        max_age = _INTEGER_SETTING.validate_python(
            ctx.rulepack["a2_c3_quote_max_age_days"], strict=True
        )
        normalized = duration.low_days if duration.bridge_impossible is None else None
        class_range = self._class_range(inputs) if normalized is not None else None
        band: Literal["below_p10", "in_band", "far_above", "no_class_pool"] = "no_class_pool"
        if class_range is not None and normalized is not None:
            factor = TypeAdapter(Decimal | None).validate_python(
                ctx.rulepack["lt05_far_above_factor"]
            )
            band = "in_band"
            if normalized < class_range.p10:
                band = "below_p10"
            elif (
                factor is not None
                and class_range.p90 is not None
                and normalized > class_range.p90 * factor
            ):
                band = "far_above"
        return QuoteCheckPayload(
            item_id=args.item_id,
            quote_id=quote.quote_id,
            quote_ref=RefById(document_id=quote.document_id),
            treated_as_tier="T2_MAKER_ESTIMATE" if missing else quote.tier,
            lead_time_value=quote.lead_time_value,
            lead_time_unit=quote.lead_time_unit,
            day_type=quote.day_type,
            clock_phrase_quote=quote.clock_phrase_quote,
            end_phrase_quote=quote.end_phrase_quote,
            incoterm=quote.incoterm,
            clock_start_event=quote.clock_start_event,
            clock_end_event=quote.clock_end_event,
            normalized_days=normalized,
            milestone_pair=inputs.item.pair,
            missing_fields=missing,
            quote_date=quote.quote_date,
            valid_until=quote.valid_until,
            quote_age_days=age,
            stale=(age is not None and age > max_age)
            or (quote.valid_until is not None and quote.valid_until < today),
            class_p10_days=class_range.p10 if class_range else None,
            class_p50_days=class_range.p50 if class_range else None,
            class_p90_days=class_range.p90 if class_range else None,
            band_check=band,
            conversions=list(duration.lines),
        )

    @staticmethod
    def _class_range(inputs: EstimateInputs) -> Quantiles | None:
        try:
            return compute_estimate(
                inputs.item,
                [duration for _, duration in inputs.rows.values()],
                {key: row for key, (row, _) in inputs.rows.items()},
                [],
                list(inputs.experts.values()),
                inputs.config,
            ).quantiles
        except NoComponents:
            return None
