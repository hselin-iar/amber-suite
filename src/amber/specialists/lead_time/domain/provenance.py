"""Provenance for computed lead-time values and derived origin."""

from collections.abc import Iterable, Sequence
from typing import Literal

from amber.core.contract.tasks.lead_time import DriverLine, Origin, Stage

type RequestOrigin = Literal[
    "root", "schedule_risk_follow_up", "schedule_risk_same_run", "other_specialist"
]

CALLER_PREFIX = "specialist:"
_SCHEDULE_RISK_CALLER = CALLER_PREFIX + "schedule_delivery_risk"


def request_origin(
    caller: str, correlation_id: str, *, follow_up_marker: str | None = None
) -> RequestOrigin:
    if caller == _SCHEDULE_RISK_CALLER:
        if follow_up_marker and follow_up_marker in correlation_id:
            return "schedule_risk_follow_up"
        return "schedule_risk_same_run"
    return "other_specialist" if caller.startswith(CALLER_PREFIX) else "root"


def derive_origin(origin_country: str | None, ship_to_country: str) -> Origin | None:
    if origin_country is None:
        return None
    return "domestic" if origin_country.casefold() == ship_to_country.casefold() else "import"


def _references(refs: Iterable[str]) -> str:
    return ",".join(dict.fromkeys(refs))


def estimate_trace(
    *,
    source: str,
    quote_source: str | None,
    pool_sources: Sequence[str],
    evaluated_rows: Sequence[str],
    stages: Sequence[Stage],
    drivers: Sequence[DriverLine],
    has_baseline: bool,
    used_fallback: bool,
) -> dict[str, str]:
    pool = _references(pool_sources)
    stage_sources = [stage.source for stage in stages if stage.stage != "FABRICATION"]
    stage_trace = _references(stage.source for stage in stages)
    quantitative_sources = [source, *pool_sources, *stage_sources]
    if quote_source and not pool:
        quantitative_sources.append("config:quote_slip_default")
    if used_fallback:
        quantitative_sources.append("config:lt12_fallback_segments")

    duration = _references(quantitative_sources)
    center = _references([quote_source, *stage_sources]) if quote_source else duration
    clock = "task:milestones"
    classification = "task:items,config:size_bands"
    evidence = _references([source, *pool_sources])
    trace = {
        "p10_days": duration,
        "p50_days": center,
        "p80_days": duration,
        "lead_time_p50_weeks": center,
        "lead_time_p80_weeks": duration,
        "milestone_pair": clock,
        "clock_start_event": clock,
        "clock_end_event": clock,
        "calendar": clock,
        "calendar_id": clock,
        "method": _references([evidence, "config:rulepack"]),
        "pool_method": "config:pool_method",
        "pool_candidates": _references([*pool_sources, "config:pool_method"]),
        "class_key": classification,
        "equipment_class": classification,
        "equipment_subclass": classification,
        "as_of": evidence,
        "evidence_count_used": evidence,
        "evidence_count_excluded": _references([*evaluated_rows, "config:rulepack"]),
        "stages": stage_trace,
        "drivers": _references(
            [source, *(f"config:{driver.config_key}" for driver in drivers if driver.config_key)]
        ),
        "date_p50_if_start": _references([center, clock, "task:start_date_assumed"]),
        "date_p80_if_start": _references([duration, clock, "task:start_date_assumed"]),
        "commitment_status": "config:commitment_words",
        "evidence_confidence": _references([evidence, "config:rulepack"]),
    }
    if has_baseline:
        trace["baseline_b0_days"] = quote_source or pool or source
    return trace
