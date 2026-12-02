"""Fixed lead-time quote-check pipeline."""

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from pydantic import TypeAdapter

from amber.core.agent.pipeline import PipelineSpec, Step, UnitState
from amber.core.contract import Confidence, Finding, OpenItem, OpenItemReason
from amber.core.contract.ids import digest26, finding_id, subject_key
from amber.core.contract.tasks.lead_time import (
    SUBJECT_FAMILY,
    CheckQuoteTask,
    MilestonePair,
    QuoteCheckPayload,
    QuoteUnit,
    subject_ids_for,
)
from amber.core.specialist import RunContext
from amber.core.tools.base import Tool, ToolSet
from amber.specialists.lead_time.config import ClockPhrase, ClockPhraseTable
from amber.specialists.lead_time.domain.clock import (
    map_end_phrase,
    map_start_phrase,
    resolve_day_type,
)
from amber.specialists.lead_time.domain.units import round_days, to_days
from amber.specialists.lead_time.tools import (
    LtExtractQuoteArgs,
    LtExtractQuoteResult,
    LtExtractQuoteTool,
    QuoteFieldClaim,
)

_DELIVERY = re.compile(
    r"^\s*(?:delivery\s+in|lead time\s*(?:is|:))\s+"
    r"(?P<figure>(?P<value>[0-9]+(?:\.[0-9]+)?)\s+(?P<unit>days|weeks|months))\b",
    re.IGNORECASE,
)
_QUOTE_UNIT = TypeAdapter(QuoteUnit)
_QUOTE_TOOLS = ToolSet.of(LtExtractQuoteTool())


@dataclass(frozen=True)
class QuoteCheckState:
    task: CheckQuoteTask
    clocks: ClockPhraseTable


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


async def _check_document_quote(ctx: RunContext, state: UnitState) -> None:
    data = state.data
    if not isinstance(data, QuoteCheckState):
        raise TypeError("Lead-time quote-check state is missing")
    task = data.task
    item_id = task.item.item_id
    document_id = task.quote_ref.document_id
    if document_id is None or document_id not in ctx.request.document_ids:
        _question(state, item_id, OpenItemReason.DOCUMENT_MISSING, "Provide the quote document.")
        return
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
        return
    page, line, match = candidates[0]
    before = set(state.evidence)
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
        return
    start_words = _clock_words(line, data.clocks.start)
    end_words = _clock_words(line, data.clocks.end)
    claims: list[QuoteFieldClaim] = []
    if start_words:
        claims.append(QuoteFieldClaim(field="clock_phrase", quote=start_words, page=page))
    if end_words:
        claims.append(QuoteFieldClaim(field="end_phrase", quote=end_words, page=page))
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
    started = map_start_phrase(start_words or "", data.clocks)
    ended, _ = map_end_phrase(end_words, None, data.clocks)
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
    missing: list[Literal["validity", "quantity", "terms", "clock_start"]] = [
        "validity",
        "quantity",
        "terms",
    ]
    if started == "UNKNOWN":
        missing.append("clock_start")
    payload = QuoteCheckPayload(
        item_id=item_id,
        quote_id=result.quote_id,
        quote_ref=task.quote_ref,
        treated_as_tier="T2_MAKER_ESTIMATE",
        lead_time_value=duration,
        lead_time_unit=unit,
        day_type="unstated",
        clock_phrase_quote=start_words,
        end_phrase_quote=end_words,
        incoterm=None,
        clock_start_event=started,
        clock_end_event=ended,
        normalized_days=normalized,
        milestone_pair=pair,
        missing_fields=missing,
        quote_date=None,
        valid_until=None,
        quote_age_days=None,
        stale=False,
        band_check="no_class_pool",
    )
    payload_json = payload.model_dump(mode="json")
    subject = {"ids": subject_ids_for("quote_check", payload_json, pair)}
    evidence_ids = sorted(state.evidence.keys() - before)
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
    _question(
        state,
        item_id,
        OpenItemReason.DOCUMENT_MISSING,
        "Provide the quote validity, quantity, and delivery terms.",
        findings=[finding.finding_id],
    )
    if normalized is None:
        _question(
            state,
            item_id,
            OpenItemReason.MILESTONE_PAIR_NEEDED,
            "Confirm the delivery milestones and any required clock conversion.",
            findings=[finding.finding_id],
        )


CHECK_QUOTE_PIPELINE = PipelineSpec(steps=(Step("quote_check", _check_document_quote),))
