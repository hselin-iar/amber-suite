"""Deterministic clock phrase interpretation for quote and reference rows."""

import re
from typing import Literal

from amber.core.contract import (
    BID_CLOCK_PHRASE_TO_CLOCK_START,
    BidClockPhrase,
    ClockStart,
    MilestoneEvent,
)
from amber.core.contract.tasks.lead_time import (
    ConversionLine,
    MilestonePair,
    QuoteDayType,
    StageCode,
)
from amber.specialists.lead_time.config import ClockPhrase, ClockPhraseTable
from amber.specialists.lead_time.domain.events import SEGMENT_STAGE, segments_between
from amber.specialists.lead_time.models import ClockContext, NormalizedRange


def _match(phrase: str, rules: tuple[ClockPhrase, ...]) -> ClockStart:
    for rule in rules:
        if re.search(rule.pattern, phrase):
            return rule.event
    return "UNKNOWN"


def map_start_phrase(phrase: str, table: ClockPhraseTable) -> ClockStart:
    return _match(" ".join(phrase.casefold().split()), table.start)


def map_end_phrase(
    phrase: str | None,
    incoterm: str | None,
    table: ClockPhraseTable,
) -> tuple[ClockStart, str | None]:
    wording = " ".join((phrase or "").casefold().split())
    terms = " ".join((incoterm or "").casefold().split())
    if re.search(r"\bdeliver(?:y|ed)\b", wording) and re.search(
        r"\b(fca|exw|fob origin|fob shipping point)\b", f"{wording} {terms}"
    ):
        return "SHIPPED", "LT-16"
    return _match(f"{wording} {terms}", table.end), None


def bid_phrase_to_clock_start(phrase: BidClockPhrase) -> ClockStart:
    return BID_CLOCK_PHRASE_TO_CLOCK_START[phrase]


def resolve_unknown(
    start: ClockStart,
    end: ClockStart,
    policy: Literal["conservative"],
) -> tuple[MilestoneEvent, MilestoneEvent, set[str]]:
    rules: set[str] = {"LT-03"} if start == "UNKNOWN" or end == "UNKNOWN" else set()
    return (
        "SUBMITTAL_APPROVED" if start == "UNKNOWN" else start,
        "SHIPPED" if end == "UNKNOWN" else end,
        rules,
    )


def resolve_day_type(
    day_type: QuoteDayType,
    phrase: str | None,
) -> tuple[Literal["calendar", "working"], str | None]:
    if day_type != "unstated":
        return day_type, None
    if re.search(r"\bdays?\s+aro\b", phrase or "", re.IGNORECASE):
        return "working", "LT-19"
    return "calendar", None


def normalize_range(
    ref: str,
    low_days: int,
    high_days: int,
    src_start: ClockStart,
    src_end: ClockStart,
    target: MilestonePair,
    ctx: ClockContext,
    phrase_quote: str | None,
) -> NormalizedRange:
    if low_days < 0 or high_days < low_days:
        raise ValueError("Source duration bounds must be nonnegative and ordered")
    start, end, assumptions = resolve_unknown(src_start, src_end, "conservative")
    segments = segments_between(target.start_event, start) + segments_between(end, target.end_event)
    durations: dict[StageCode, tuple[int, int] | None] = {
        "APPROVAL": (ctx.approval_p50, ctx.approval_p80),
        "RELEASE": (ctx.release_days or 0, ctx.release_days or 0),
        "DELIVERY": (0, 0),
        "SHIPPING": (ctx.shipping_p50, ctx.shipping_p80),
        "ACCEPTANCE": (
            (ctx.acceptance_days, ctx.acceptance_days) if ctx.acceptance_days is not None else None
        ),
    }
    stages: list[StageCode] = []
    impossible: StageCode | Literal["PRE_PO"] | None = None
    original_low = low_days
    for segment in segments:
        stage = SEGMENT_STAGE[segment]
        if stage is None:
            impossible = "PRE_PO"
            break
        duration = durations.get(stage)
        if duration is None:
            impossible = stage
            break
        low, high = duration
        low_days += low
        high_days += high
        stages.append(stage)
        if stage == "SHIPPING" and ctx.customs_included:
            stages.append("CUSTOMS")

    lines: tuple[ConversionLine, ...] = ()
    if (src_start, src_end) != (target.start_event, target.end_event):
        lines = (
            ConversionLine(
                source_ref=ref,
                phrase_quote=phrase_quote,
                from_start=src_start,
                from_end=src_end,
                to_start=target.start_event,
                to_end=target.end_event,
                days_added=low_days - original_low,
                stage_codes=stages,
                assumed_rule="LT-03" if "LT-03" in assumptions else None,
            ),
        )
    assert high_days >= low_days
    return NormalizedRange(ref, low_days, high_days, lines, frozenset(assumptions), impossible)
