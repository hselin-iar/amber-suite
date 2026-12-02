"""Fixed lead-time pipelines."""

import contextlib
import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import TypeAdapter

from amber.core.agent.pipeline import PipelineSpec, Step, UnitState
from amber.core.contract import CheckRun, Confidence, Finding, OpenItem, OpenItemReason
from amber.core.contract.finding import Interval
from amber.core.contract.ids import digest26, finding_id, subject_key
from amber.core.contract.tasks.lead_time import (
    SUBJECT_FAMILY,
    CheckQuoteTask,
    EstimateLeadTimeTask,
    EvidenceConfidence,
    EvidenceRowRecord,
    EvidenceRowSetPayload,
    LeadTimeEstimatePayload,
    LeadTimeItem,
    MilestonePair,
    PoolCandidates,
    QuoteCheckPayload,
    QuoteUnit,
    RefreshEvidenceTask,
    RowDrop,
    subject_ids_for,
)
from amber.core.specialist import RunContext
from amber.core.tools.base import Tool, ToolArgsInvalid, ToolSet
from amber.specialists.lead_time.adapters.sources_registry import SourceRegistryEntry
from amber.specialists.lead_time.config import ClockPhrase, ClockPhraseTable, LeadTimeConfig
from amber.specialists.lead_time.domain.calibration import CalibrationCfg
from amber.specialists.lead_time.domain.classify import is_consistent, size_band
from amber.specialists.lead_time.domain.clock import (
    map_end_phrase,
    map_start_phrase,
    resolve_day_type,
)
from amber.specialists.lead_time.domain.confidence import ConfidenceCfg
from amber.specialists.lead_time.domain.estimate import EstimateCfg, compute_estimate
from amber.specialists.lead_time.domain.units import days_to_weeks, round_days, to_days
from amber.specialists.lead_time.models import (
    ClassKey,
    ClockContext,
    ItemContext,
    NormalizedRange,
    QuoteRecord,
)
from amber.specialists.lead_time.tools import (
    FetchedSource,
    FetchPageArgs,
    FetchPageResult,
    FetchPageTool,
    LtExtractQuoteArgs,
    LtExtractQuoteResult,
    LtExtractQuoteTool,
    LtProposeRowArgs,
    LtProposeRowResult,
    LtProposeRowTool,
    LtRegistrySourcesArgs,
    LtRegistrySourcesResult,
    LtRegistrySourcesTool,
    QuoteFieldClaim,
)

_DELIVERY = re.compile(
    r"^\s*(?:delivery\s+in|lead time\s*(?:is|:))\s+"
    r"(?P<figure>(?P<value>[0-9]+(?:\.[0-9]+)?)\s+(?P<unit>days|weeks|months))\b",
    re.IGNORECASE,
)
_QUOTE_UNIT = TypeAdapter(QuoteUnit)
_QUOTE_TOOLS = ToolSet.of(LtExtractQuoteTool())
_VALIDITY = re.compile(r"^\s*valid until:\s*(?P<value>\d{4}-\d{2}-\d{2})\s*$", re.I)
_QUANTITY = re.compile(r"^\s*quantity:\s*(?P<value>[1-9]\d*)\s*$", re.I)
_TERMS = re.compile(r"^\s*terms:\s*(?P<value>DAP|DDP|FCA|EXW)\s*$", re.I)


@dataclass(frozen=True)
class QuoteCheckState:
    task: CheckQuoteTask
    clocks: ClockPhraseTable


@dataclass(frozen=True)
class EstimateState:
    task: EstimateLeadTimeTask
    config: LeadTimeConfig


@dataclass(frozen=True)
class DocumentQuote:
    check: QuoteCheckPayload
    quantity: int | None
    figure_evidence_id: str
    evidence_ids: list[str]


def _question(
    state: UnitState,
    item_id: str,
    reason: OpenItemReason,
    message: str,
    *,
    findings: list[str] | None = None,
) -> None:
    state.open_items.append(
        OpenItem(
            open_item_id="OI-" + digest26([item_id, reason, message]),
            reason_code=reason,
            needed=message,
            from_role="procurement_lead",
            question=message,
            answer_schema={"type": "object"},
            blocking=True,
            deadline=None,
            finding_ids=findings or [],
            owner_role="procurement_lead",
        )
    )


def _pair(task: CheckQuoteTask) -> MilestonePair | None:
    if task.milestones is not None:
        return MilestonePair.model_validate(task.milestones.model_dump())
    if task.accept_default_milestones:
        return MilestonePair(
            start_event="PO_PLACED", end_event="DELIVERED_TO_SITE", calendar="CALENDAR_DAYS"
        )
    return None


def _clock_words(text: str, rules: tuple[ClockPhrase, ...]) -> str | None:
    for rule in rules:
        if match := re.search(rule.pattern, text, re.I):
            return match.group()
    return None


async def _read_document_quote(
    ctx: RunContext,
    state: UnitState,
    task: CheckQuoteTask,
    clocks: ClockPhraseTable,
) -> DocumentQuote | None:
    item_id = task.item.item_id
    document_id = task.quote_ref.document_id
    if document_id is None or document_id not in ctx.request.document_ids:
        _question(state, item_id, OpenItemReason.DOCUMENT_MISSING, "Provide the quote document.")
        return None
    Tool.check_document(ctx, document_id)
    candidates = [
        (number, line, match)
        for number in range(1, ctx.docs.page_count(document_id) + 1)
        for line in ctx.docs.page(document_id, number).text.splitlines()
        for match in _DELIVERY.finditer(line)
    ]
    if len(candidates) != 1 or Decimal(candidates[0][2]["value"]) <= 0:
        _question(
            state, item_id, OpenItemReason.DOCUMENT_MISSING, "Provide one stated delivery duration."
        )
        return None
    page, line, match = candidates[0]
    result = await _QUOTE_TOOLS.call(
        "lt_extract_quote",
        LtExtractQuoteArgs(
            document_id=document_id,
            fields=[QuoteFieldClaim(field="figure", quote=match["figure"], page=page)],
        ),
        ctx,
    )
    if not isinstance(result, LtExtractQuoteResult) or result.quote_id is None:
        _question(
            state,
            item_id,
            OpenItemReason.DOCUMENT_MISSING,
            "Provide a verifiable delivery duration.",
        )
        return None
    start_words = _clock_words(line, clocks.start)
    end_words = _clock_words(line, clocks.end)
    claims: list[QuoteFieldClaim] = []
    if start_words:
        claims.append(QuoteFieldClaim(field="clock_phrase", quote=start_words, page=page))
    if end_words:
        claims.append(QuoteFieldClaim(field="end_phrase", quote=end_words, page=page))
    page_lines = ctx.docs.page(document_id, page).text.splitlines()
    validity = [found["value"] for row in page_lines if (found := _VALIDITY.match(row))]
    quantities = [found["value"] for row in page_lines if (found := _QUANTITY.match(row))]
    terms = [found["value"] for row in page_lines if (found := _TERMS.match(row))]
    if len(validity) == 1:
        claims.append(QuoteFieldClaim(field="valid_until", quote=validity[0], page=page))
    if len(quantities) == 1:
        matches = [row.strip() for row in page_lines if _QUANTITY.match(row)]
        claims.append(QuoteFieldClaim(field="quantity", quote=matches[0], page=page))
    if len(terms) == 1:
        claims.append(QuoteFieldClaim(field="incoterm", quote=terms[0], page=page))
    accepted = (
        await _QUOTE_TOOLS.call(
            "lt_extract_quote", LtExtractQuoteArgs(document_id=document_id, fields=claims), ctx
        )
        if claims
        else None
    )
    fields = accepted.accepted_fields if isinstance(accepted, LtExtractQuoteResult) else ()
    start_words = start_words if "clock_phrase" in fields else None
    end_words = end_words if "end_phrase" in fields else None
    started = map_start_phrase(start_words or "", clocks)
    incoterm = terms[0] if "incoterm" in fields else None
    ended, _ = map_end_phrase(end_words, incoterm, clocks)
    if incoterm is not None and incoterm.upper() in {"FCA", "EXW"}:
        # An origin term conflicts with destination wording on a delivery figure.
        ended = "SHIPPED" if ended != "DELIVERED_TO_SITE" else "UNKNOWN"
    pair = _pair(task)
    unit = _QUOTE_UNIT.validate_python(match["unit"].lower())
    duration = Decimal(match["value"])
    normalized = None
    day_type, _ = resolve_day_type("unstated", match["figure"] + " " + (start_words or ""))
    if (
        day_type == "calendar"
        and pair
        and pair.calendar == "CALENDAR_DAYS"
        and (started, ended)
        == (
            pair.start_event,
            pair.end_event,
        )
    ):
        month_days = TypeAdapter(Decimal).validate_python(ctx.rulepack["months_to_days"])
        normalized = round_days(to_days(duration, unit, months_to_days=month_days), kind="p50")
    valid_until = None
    if "valid_until" in fields:
        with contextlib.suppress(ValueError):
            valid_until = date.fromisoformat(validity[0])
    quantity = int(quantities[0]) if "quantity" in fields else None
    missing: list[Literal["validity", "quantity", "terms", "clock_start"]] = []
    if valid_until is None:
        missing.append("validity")
    if quantity is None or quantity != task.item.quantity:
        missing.append("quantity")
    if incoterm is None:
        missing.append("terms")
    if started == "UNKNOWN":
        missing.append("clock_start")
    payload = QuoteCheckPayload(
        item_id=item_id,
        quote_id=result.quote_id,
        quote_ref=task.quote_ref,
        treated_as_tier="T2_MAKER_ESTIMATE" if missing else "T1_QUOTE",
        lead_time_value=duration,
        lead_time_unit=unit,
        day_type="unstated",
        clock_phrase_quote=start_words,
        end_phrase_quote=end_words,
        incoterm=incoterm,
        clock_start_event=started,
        clock_end_event=ended,
        normalized_days=normalized,
        milestone_pair=pair,
        missing_fields=missing,
        quote_date=None,
        valid_until=valid_until,
        quote_age_days=None,
        stale=valid_until is not None and valid_until < ctx.clock.now().date(),
        band_check="no_class_pool",
    )
    cited_text = {match["figure"], *(claim.quote for claim in claims if claim.field in fields)}
    evidence = [
        ev
        for ev in state.evidence.values()
        if ev.document_id == document_id
        and ev.locator is not None
        and ev.locator.page == page
        and ev.quote in cited_text
    ]
    figure_evidence = next(ev.evidence_id for ev in evidence if ev.quote == match["figure"])
    return DocumentQuote(
        payload, quantity, figure_evidence, sorted(ev.evidence_id for ev in evidence)
    )


async def _check_document_quote(ctx: RunContext, state: UnitState) -> None:
    data = state.data
    if not isinstance(data, QuoteCheckState):
        raise TypeError("Lead-time quote-check state is missing")
    quote = await _read_document_quote(ctx, state, data.task, data.clocks)
    if quote is None:
        return
    payload = quote.check
    payload_json = payload.model_dump(mode="json")
    subject = {"ids": subject_ids_for("quote_check", payload_json, payload.milestone_pair)}
    evidence_ids = quote.evidence_ids
    finding = Finding(
        finding_id=finding_id("lead_time.quote_check", subject, evidence_ids),
        subject_key=subject_key(SUBJECT_FAMILY["quote_check"], subject),
        type="lead_time.quote_check",
        statement="The quote states a delivery duration.",
        severity="review",
        confidence=Confidence(
            band="low",
            kind="extraction",
            calibration="uncalibrated",
            method="quote_fields",
        ),
        evidence_ids=evidence_ids,
        payload=payload_json,
    )
    state.findings.append(finding)
    if payload.missing_fields:
        _question(
            state,
            payload.item_id,
            OpenItemReason.DOCUMENT_MISSING,
            "Provide the missing quote validity, quantity, delivery terms, or clock wording.",
            findings=[finding.finding_id],
        )
    if payload.normalized_days is None:
        _question(
            state,
            payload.item_id,
            OpenItemReason.MILESTONE_PAIR_NEEDED,
            "Confirm the delivery milestones and any required clock conversion.",
            findings=[finding.finding_id],
        )


CHECK_QUOTE_PIPELINE = PipelineSpec(steps=(Step("quote_check", _check_document_quote),))


async def _estimate_document_quote(
    ctx: RunContext,
    state: UnitState,
    data: EstimateState,
    item: LeadTimeItem,
    slip: Decimal,
) -> None:
    subclass, coarse = item.equipment_subclass, item.equipment_class
    if subclass is None or coarse is None or not is_consistent(coarse, subclass):
        _question(
            state,
            item.item_id,
            OpenItemReason.EVIDENCE_INSUFFICIENT,
            "Provide a consistent equipment class and subclass.",
        )
        return
    band = size_band(subclass, item.rating, item.voltage_kv, data.config.size_bands)
    if band.band is None:
        _question(
            state,
            item.item_id,
            OpenItemReason.EVIDENCE_INSUFFICIENT,
            "Provide a rating or voltage for the equipment size band.",
        )
        return
    if len(item.quote_refs) != 1:
        _question(
            state,
            item.item_id,
            OpenItemReason.DOCUMENT_MISSING,
            "Provide one current quote document for the estimate.",
        )
        return
    task = data.task
    quote_task = CheckQuoteTask(
        item=item,
        quote_ref=item.quote_refs[0],
        milestones=task.milestones,
        accept_default_milestones=task.accept_default_milestones,
        ship_to_region=task.ship_to_region,
    )
    source = await _read_document_quote(ctx, state, quote_task, data.config.clock_phrases)
    if source is None:
        return
    checked = source.check
    today = ctx.clock.now().date()
    if checked.stale:
        _question(state, item.item_id, OpenItemReason.VALIDITY_EXPIRED, "Provide a current quote.")
        return
    if checked.missing_fields:
        _question(
            state,
            item.item_id,
            OpenItemReason.DOCUMENT_MISSING,
            "Provide verified quote validity, quantity, delivery terms, and clock wording.",
        )
        return
    pair, days = checked.milestone_pair, checked.normalized_days
    if pair is None or days is None:
        _question(
            state,
            item.item_id,
            OpenItemReason.MILESTONE_PAIR_NEEDED,
            "Confirm the delivery milestones and any required clock conversion.",
        )
        return
    evidence = state.evidence[source.figure_evidence_id]
    assert evidence.document_id is not None
    quote = QuoteRecord(
        quote_id=checked.quote_id,
        document_id=evidence.document_id,
        scope_id=ctx.docs.document(evidence.document_id).scope_id,
        company_id=None,
        evidence_ids={"figure": evidence.evidence_id},
        lead_time_value=checked.lead_time_value,
        lead_time_unit=checked.lead_time_unit,
        day_type=checked.day_type,
        clock_phrase_quote=checked.clock_phrase_quote,
        end_phrase_quote=checked.end_phrase_quote,
        incoterm=checked.incoterm,
        clock_start_event=checked.clock_start_event,
        clock_end_event=checked.clock_end_event,
        quote_date=checked.quote_date,
        valid_until=checked.valid_until,
        quantity=source.quantity,
        terms_notes=(),
        deposit_required=None,
        expedite_quoted=None,
        supersedes=None,
        tier="T1_QUOTE",
        origin="document",
    )
    stages = data.config.stage_defaults
    integer = TypeAdapter(int)
    optional_int = TypeAdapter(int | None)
    clock = ClockContext(
        approval_p50=integer.validate_python(stages["approval_p50_days"].value),
        approval_p80=integer.validate_python(stages["approval_p80_days"].value),
        approval_source="config:approval_p50_days",
        release_days=None,
        witness_fat_days=optional_int.validate_python(stages["witness_fat_stage_days"].value),
        shipping_p50=0,
        shipping_p80=0,
        shipping_source="config:domestic_freight_days",
        customs_included=False,
        acceptance_days=None,
    )
    construction = "standard" if item.construction == "unknown" else item.construction
    key = ClassKey(subclass, band.band, construction, item.origin, item.testing)
    context = ItemContext(
        item,
        key,
        pair,
        clock,
        task.start_date_assumed,
        task.needed_by_date,
        band.above_top,
        today,
        item.origin,
        False,
        task.ship_to_region.country,
    )
    pool = data.config.pool_method
    method = pool.method_by_family.get(subclass, pool.default)
    cfg = EstimateCfg(
        rank_weights={},
        row_range_coverage=TypeAdapter(float).validate_python(ctx.rulepack["row_range_coverage"]),
        point_spread=None,
        expert_tail=None,
        quote_slip=slip,
        pool_method=method,
        fallback_segments=frozenset(
            TypeAdapter(list[str]).validate_python(ctx.rulepack["lt12_fallback_segments"])
        ),
        confidence=ConfidenceCfg(
            integer.validate_python(ctx.rulepack["confidence_newest_months"])
            * integer.validate_python(
                Decimal(str(ctx.rulepack["months_to_days"])).to_integral_value()
            ),
            integer.validate_python(ctx.rulepack["confidence_high_min_agreeing_rows"]),
        ),
        calibration=CalibrationCfg(
            None,
            TypeAdapter(float).validate_python(ctx.rulepack["a2_c4_coverage_target"]),
            0,
        ),
    )
    draft = compute_estimate(
        context,
        [],
        {},
        [(quote, NormalizedRange(quote.quote_id, days, days, (), frozenset(), None))],
        [],
        cfg,
    )
    q = draft.quantiles
    valid = today + timedelta(days=integer.validate_python(ctx.rulepack["result_valid_days"]))
    payload = LeadTimeEstimatePayload(
        item_id=item.item_id,
        p10_days=q.p10,
        p50_days=q.p50,
        p80_days=q.p80,
        milestone_pair=pair,
        lead_time_p50_weeks=days_to_weeks(q.p50),
        lead_time_p80_weeks=days_to_weeks(q.p80),
        clock_start_event=pair.start_event,
        clock_end_event=pair.end_event,
        calendar=pair.calendar,
        calendar_id=pair.calendar_id,
        baseline_b0_days=draft.b0_days,
        method=draft.method,
        pool_method=method,
        pool_candidates=PoolCandidates(),
        class_key=str(key),
        equipment_class=coarse,
        equipment_subclass=subclass,
        origin=item.origin,
        origin_country=item.origin_country,
        as_of=draft.as_of,
        valid_until=min(valid, quote.valid_until) if quote.valid_until else valid,
        evidence_count_used=len(source.evidence_ids),
        evidence_count_excluded=0,
        stages=list(draft.stages),
        drivers=list(draft.drivers),
        needed_by_date=task.needed_by_date,
        date_p50_if_start=task.start_date_assumed + timedelta(days=q.p50)
        if task.start_date_assumed
        else None,
        date_p80_if_start=task.start_date_assumed + timedelta(days=q.p80)
        if task.start_date_assumed
        else None,
        evidence_confidence=EvidenceConfidence(band=draft.band, rubric_inputs=draft.rubric),
    )
    body = payload.model_dump(mode="json")
    subject = {"ids": subject_ids_for("lead_time_estimate", body, pair)}
    kind = "lead_time.lead_time_estimate"
    state.findings.append(
        Finding(
            finding_id=finding_id(kind, subject, source.evidence_ids),
            subject_key=subject_key(SUBJECT_FAMILY["lead_time_estimate"], subject),
            type=kind,
            statement="The verified quote anchors the delivery estimate.",
            severity="info",
            evidence_ids=source.evidence_ids,
            values=payload.to_values(),
            payload=body,
            confidence=Confidence(
                band=draft.band,
                kind="judgment",
                calibration="uncalibrated",
                method=draft.method,
                interval=Interval(
                    p10=Decimal(q.p10),
                    p50=Decimal(q.p50),
                    p80=Decimal(q.p80),
                    unit="days",
                    level=Decimal("0.7"),
                    method=draft.interval_method,
                    calibrated=False,
                    calibration_reason=draft.calibration_reason,
                    n_comparable=draft.n_comparable,
                ),
            ),
        )
    )


async def _estimate_documents(ctx: RunContext, state: UnitState) -> None:
    data = state.data
    if not isinstance(data, EstimateState):
        raise TypeError("Lead-time estimate state is missing")
    slip = TypeAdapter(Decimal | None).validate_python(ctx.rulepack["quote_slip_default"])
    for item in data.task.items:
        if slip is None:
            _question(
                state,
                item.item_id,
                OpenItemReason.EVIDENCE_INSUFFICIENT,
                "A quote-only spread or a verified class reference range is required.",
            )
        else:
            await _estimate_document_quote(ctx, state, data, item, slip)


ESTIMATE_PIPELINE = PipelineSpec(steps=(Step("estimate_lead_time", _estimate_documents),))


@dataclass(frozen=True)
class RefreshState:
    task: RefreshEvidenceTask
    sources: tuple[SourceRegistryEntry, ...]
    clocks: ClockPhraseTable


_DATED_RANGE = re.compile(
    r"(?P<figure>(?P<low>[1-9]\d*(?:\.\d+)?)\s+to\s+"
    r"(?P<high>[1-9]\d*(?:\.\d+)?)\s+(?P<unit>days|weeks|months))"
    r"\s+(?:in|as of)\s+(?P<period>(?:Q[1-4]\s+)?\d{4})\b",
    re.IGNORECASE,
)


def _snapshot_proposals(
    text: str,
    page: FetchPageResult,
    source: SourceRegistryEntry,
    class_key: str,
) -> list[LtProposeRowArgs]:
    label = class_key.split("|", 1)[0].replace("_", " ")
    rows: list[LtProposeRowArgs] = []
    for line in text.splitlines():
        if label not in line.casefold() or "lead time" not in line.casefold():
            continue
        for match in _DATED_RANGE.finditer(line):
            rows.append(
                LtProposeRowArgs(
                    page_id=page.page_id,
                    figure_quote=match["figure"],
                    low=Decimal(match["low"]),
                    high=Decimal(match["high"]),
                    unit=_QUOTE_UNIT.validate_python(match["unit"].lower()),
                    class_key=class_key,
                    as_of_text=match["period"],
                    original_source=source.original_source_key_hint or source.source_id,
                )
            )
    return rows


async def _refresh_snapshot(ctx: RunContext, state: UnitState) -> None:
    data = state.data
    if not isinstance(data, RefreshState):
        raise TypeError("Lead-time refresh state is missing")
    task = data.task
    if task.force_refetch:
        state.checks_run.append(
            CheckRun(
                check_id="LT-FORCE-IGNORED",
                result="skipped",
                location=None,
                message="Offline mode uses the active capture.",
            )
        )
    fetched: dict[str, FetchedSource] = {}
    rows: dict[str, EvidenceRowRecord] = {}
    tools = ToolSet.of(
        LtRegistrySourcesTool(data.sources),
        FetchPageTool(data.sources, fetched=fetched),
        LtProposeRowTool(fetched, rows, data.clocks),
    )
    registry = await tools.call(
        "lt_registry_sources", LtRegistrySourcesArgs(class_key=task.class_key), ctx
    )
    assert isinstance(registry, LtRegistrySourcesResult)
    attempted: list[str] = []
    dropped: list[RowDrop] = []
    for source in registry.sources:
        if source.storage_allowed != "snapshot" or source.url is None:
            continue
        attempted.append(source.source_id)
        try:
            page = await tools.call("fetch_page", FetchPageArgs(source_id=source.source_id), ctx)
        except ToolArgsInvalid as exc:
            state.checks_run.append(
                CheckRun(
                    check_id="LT-01",
                    result="fail",
                    location=source.source_id,
                    message=str(exc),
                )
            )
            continue
        assert isinstance(page, FetchPageResult)
        text = ctx.blobs.get(page.text_ref.ref).decode()
        for args in _snapshot_proposals(text, page, source, task.class_key):
            result = await tools.call("lt_propose_row", args, ctx)
            assert isinstance(result, LtProposeRowResult)
            if result.reject_reason is not None:
                dropped.append(
                    RowDrop(
                        ref="ROW-"
                        + digest26([source.source_id, page.content_hash, args.figure_quote]),
                        reason=result.reject_reason,
                    )
                )
    evidence_ids = sorted(state.evidence)
    if not rows or not evidence_ids:
        _question(
            state,
            task.class_key,
            OpenItemReason.EVIDENCE_INSUFFICIENT,
            "Provide a snapshot with a verifiable range for this equipment class.",
        )
        return
    age = (ctx.clock.now().date() - max(row.retrieved_at.date() for row in rows.values())).days
    payload = EvidenceRowSetPayload(
        class_key=task.class_key,
        mode="OFFLINE_SNAPSHOT",
        snapshot_id=ctx.request.snapshot_id,
        rows_kept=sorted(rows),
        rows_dropped=dropped,
        sources_attempted=attempted,
        force_refetch_ignored=task.force_refetch,
        snapshot_age_days=age,
    )
    body = payload.model_dump(mode="json")
    subject = {"ids": subject_ids_for("evidence_row_set", body, None)}
    kind = "lead_time.evidence_row_set"
    state.findings.append(
        Finding(
            finding_id=finding_id(kind, subject, evidence_ids),
            subject_key=subject_key(SUBJECT_FAMILY["evidence_row_set"], subject),
            type=kind,
            statement="The active snapshot contains verified delivery ranges.",
            severity="info",
            confidence=Confidence(
                band="low",
                kind="extraction",
                calibration="uncalibrated",
                method="snapshot_rows",
            ),
            evidence_ids=evidence_ids,
            payload=body,
        )
    )


REFRESH_PIPELINE = PipelineSpec(steps=(Step("refresh_evidence", _refresh_snapshot),))
