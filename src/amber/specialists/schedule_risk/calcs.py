"""Registered verifier calculations for schedule delivery risk (DOC3 §P.5, §P.3.8)."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, cast

from amber.core.contract import ids
from amber.core.contract.evidence import Evidence, Normalized
from amber.core.contract.ids import canonical_json
from amber.core.contract.registries import DataClass, EvidenceSide, EvidenceTier
from amber.core.verifier import CALCS, Calc, CalcRegistry, computed_content_hash, register_calcs
from amber.specialists.schedule_risk.domain.calendars import add_workdays, workdays_between
from amber.specialists.schedule_risk.models import WorkCalendar

__all__ = [
    "ALL_EXPR_IDS",
    "DCMA_EXPR_IDS",
    "PC_EXPR_IDS",
    "SCHEDULE_RISK_CALCS",
    "make_computed_evidence",
    "register_schedule_risk_calcs",
]

VERSION = "1"


def _cal_from_params(params: Mapping[str, Any]) -> WorkCalendar:
    weekdays_raw = params.get("work_weekdays")
    weekdays = (
        frozenset(int(str(d)) for d in cast(Iterable[Any], weekdays_raw))
        if isinstance(weekdays_raw, Iterable) and not isinstance(weekdays_raw, (str, bytes))
        else frozenset({0, 1, 2, 3, 4})
    )
    exceptions: dict[date, bool] = {}
    for d in params.get("holidays") or ():
        exceptions[date.fromisoformat(str(d))] = False
    for d in params.get("work_exceptions") or ():
        exceptions[date.fromisoformat(str(d))] = True
    return WorkCalendar(
        calendar_id=str(params.get("calendar_id", "DEFAULT")),
        name=str(params.get("calendar_name", "Default")),
        work_weekdays=weekdays,
        hours_per_day=Decimal(str(params.get("hours_per_day", "8"))),
        exceptions=exceptions,
        is_default=True,
    )


def _is_iso_date(val: Any) -> bool:
    if not isinstance(val, str):
        return False
    try:
        date.fromisoformat(val)
    except ValueError:
        return False
    return True


def _calc_cpm(_inputs: Sequence[Evidence], params: Mapping[str, Any]) -> Any:
    op = params.get("op")
    if op == "counts_sum" and isinstance(params.get("counts"), Mapping):
        counts = cast(Mapping[str, Any], params["counts"])
        return sum(int(v) for v in counts.values())
    if op == "len" and isinstance(params.get("items"), Sequence):
        return len(cast(Sequence[Any], params["items"]))
    if op == "date_diff_days" and "start_date" in params and "end_date" in params:
        s = date.fromisoformat(str(params["start_date"]))
        e = date.fromisoformat(str(params["end_date"]))
        return (e - s).days
    if "start_date" in params and "end_date" in params:
        cal = _cal_from_params(params)
        diff = workdays_between(
            cal,
            date.fromisoformat(str(params["start_date"])),
            date.fromisoformat(str(params["end_date"])),
        )
        return abs(diff) if params.get("abs") else diff
    if "base_date" in params and "offset_wd" in params:
        cal = _cal_from_params(params)
        return add_workdays(
            cal,
            date.fromisoformat(str(params["base_date"])),
            int(params["offset_wd"]),
        ).isoformat()
    raise ValueError("sr.cpm.v1 requires explicit schedule computation params")


def _calc_need_by(inputs: Sequence[Evidence], params: Mapping[str, Any]) -> Any:
    base_raw = params.get("base_date")
    if base_raw is None and inputs and inputs[0].normalized is not None:
        cand = inputs[0].normalized.value
        if _is_iso_date(cand):
            base_raw = cand
    if base_raw is not None and "calendar_days" in params:
        return (
            date.fromisoformat(str(base_raw)) + timedelta(days=int(params["calendar_days"]))
        ).isoformat()
    if base_raw is not None and "offset_wd" in params:
        cal = _cal_from_params(params)
        return add_workdays(
            cal,
            date.fromisoformat(str(base_raw)),
            int(params["offset_wd"]),
        ).isoformat()
    raise ValueError("sr.need_by.v1 requires base_date and offset_wd or calendar_days")


def _calc_avail(inputs: Sequence[Evidence], params: Mapping[str, Any]) -> Any:
    if params.get("op") == "len" and isinstance(params.get("items"), Sequence):
        return len(cast(Sequence[Any], params["items"]))
    anchor_raw = params.get("anchor_date")
    if anchor_raw is None and inputs and inputs[0].normalized is not None:
        cand = inputs[0].normalized.value
        if _is_iso_date(cand):
            anchor_raw = cand
    if anchor_raw is not None:
        anchor = date.fromisoformat(str(anchor_raw))
        if params.get("calendar") == "WORKING_DAYS":
            cal = _cal_from_params(params)
            return add_workdays(cal, anchor, int(params["days"])).isoformat()
        return (anchor + timedelta(days=int(params.get("days", 0)))).isoformat()
    raise ValueError("sr.avail.v1 requires anchor_date and days (or op=len)")


def _calc_slack(inputs: Sequence[Evidence], params: Mapping[str, Any]) -> Any:
    avail_raw = params.get("avail_date")
    need_raw = params.get("need_by_date")
    if (
        len(inputs) >= 2
        and inputs[0].normalized is not None
        and inputs[1].normalized is not None
        and _is_iso_date(inputs[0].normalized.value)
        and _is_iso_date(inputs[1].normalized.value)
    ):
        avail_raw = inputs[0].normalized.value
        need_raw = inputs[1].normalized.value
    if avail_raw is not None and need_raw is not None:
        cal = _cal_from_params(params)
        return workdays_between(
            cal,
            date.fromisoformat(str(avail_raw)),
            date.fromisoformat(str(need_raw)),
        )
    raise ValueError("sr.slack.v1 requires avail_date and need_by_date (or two date inputs)")


def _calc_finish_effect(_inputs: Sequence[Evidence], params: Mapping[str, Any]) -> Any:
    if "base_finish" in params and "whatif_finish" in params:
        cal = _cal_from_params(params)
        return workdays_between(
            cal,
            date.fromisoformat(str(params["base_finish"])),
            date.fromisoformat(str(params["whatif_finish"])),
        )
    raise ValueError("sr.finish_effect.v1 requires base_finish and whatif_finish")


def _calc_sra(_inputs: Sequence[Evidence], params: Mapping[str, Any]) -> Any:
    if "base_finish" in params and "calendar_days" in params:
        return (
            date.fromisoformat(str(params["base_finish"]))
            + timedelta(days=int(params["calendar_days"]))
        ).isoformat()
    if "base_finish" in params and "offset_wd" in params:
        cal = _cal_from_params(params)
        return add_workdays(
            cal,
            date.fromisoformat(str(params["base_finish"])),
            int(params["offset_wd"]),
        ).isoformat()
    raise ValueError("sr.sra.v1 requires base_finish and offset_wd or calendar_days")


def _calc_metric(_inputs: Sequence[Evidence], params: Mapping[str, Any]) -> Any:
    op = params.get("op")
    if op == "abs_diff" and "a" in params and "b" in params:
        return Decimal(abs(int(params["a"]) - int(params["b"])))
    if op == "diff" and "a" in params and "b" in params:
        return Decimal(str(params["a"])) - Decimal(str(params["b"]))
    if op == "max_of" and isinstance(params.get("values"), Sequence):
        vals = [Decimal(str(v)) for v in cast(Sequence[Any], params["values"])]
        return max(vals) if vals else Decimal("0")
    if op == "workdays_between" and "start_date" in params and "end_date" in params:
        cal = _cal_from_params(params)
        return Decimal(
            workdays_between(
                cal,
                date.fromisoformat(str(params["start_date"])),
                date.fromisoformat(str(params["end_date"])),
            )
        )
    if "numerator" in params and "denominator" in params:
        num = Decimal(str(params["numerator"]))
        den = Decimal(str(params["denominator"]))
        if den == 0:
            zero_val = params.get("zero_value")
            return Decimal(str(zero_val)) if zero_val is not None else Decimal("0")
        scale = Decimal(str(params.get("scale", "100")))
        quant = str(params.get("quant", "0.01"))
        return (num * scale / den).quantize(Decimal(quant), rounding=ROUND_HALF_UP)
    if "count" in params:
        cnt = int(params["count"])
        return Decimal(cnt) if params.get("as_decimal") else cnt
    raise ValueError("sr.dcma/pc metric requires numerator/denominator, count, or op")


DCMA_EXPR_IDS: tuple[str, ...] = tuple(f"sr.dcma.{i:02d}.v1" for i in range(1, 15))
PC_EXPR_IDS: tuple[str, ...] = tuple(f"sr.pc.{i:02d}.v1" for i in range(1, 9))

SCHEDULE_RISK_CALCS: tuple[Calc, ...] = (
    Calc(expr_id="sr.cpm.v1", version=VERSION, fn=_calc_cpm),
    Calc(expr_id="sr.need_by.v1", version=VERSION, fn=_calc_need_by),
    Calc(expr_id="sr.avail.v1", version=VERSION, fn=_calc_avail),
    Calc(expr_id="sr.slack.v1", version=VERSION, fn=_calc_slack),
    Calc(expr_id="sr.finish_effect.v1", version=VERSION, fn=_calc_finish_effect),
    Calc(expr_id="sr.sra.v1", version=VERSION, fn=_calc_sra),
    *(Calc(expr_id=eid, version=VERSION, fn=_calc_metric) for eid in DCMA_EXPR_IDS),
    *(Calc(expr_id=eid, version=VERSION, fn=_calc_metric) for eid in PC_EXPR_IDS),
)

ALL_EXPR_IDS: tuple[str, ...] = tuple(c.expr_id for c in SCHEDULE_RISK_CALCS)


def register_schedule_risk_calcs(registry: CalcRegistry = CALCS) -> None:
    """Register all schedule_delivery_risk expressions with the verifier calc registry."""
    if registry is CALCS:
        register_calcs(list(SCHEDULE_RISK_CALCS))
    else:
        registry.register_all(list(SCHEDULE_RISK_CALCS))


def make_computed_evidence(
    *,
    expr_id: str,
    computation_id: str,
    subject: str,
    value: Any,
    unit: str | None = None,
    input_evidence_ids: Sequence[str] = (),
    params: Mapping[str, Any] | None = None,
    data_class: DataClass | None = None,
    registry: CalcRegistry = CALCS,
) -> Evidence:
    """Build a verifiable computed Evidence record matching DOC3 §P.5 (`tier=computed`)."""
    register_schedule_risk_calcs(registry)
    calc = registry.get(expr_id)
    if calc is None:
        raise KeyError(f"unregistered calc expr_id: {expr_id!r}")
    p = dict(params or {})
    inputs = [str(eid) for eid in input_evidence_ids]
    content_hash = computed_content_hash(calc.function_name, calc.version, inputs, p)
    quote = f"{expr_id}|{computation_id}|{subject}|{value}"
    ev_id = ids.evidence_id(
        {
            "expr_id": expr_id,
            "computation_id": computation_id,
            "subject": subject,
            "value": str(value),
            "content_hash": content_hash,
            "inputs": inputs,
        }
    )
    return Evidence(
        evidence_id=ev_id,
        tier=EvidenceTier.COMPUTED,
        side=EvidenceSide.COMPUTED,
        document_id=None,
        document_version_hash=None,
        locator=None,
        content_hash=content_hash,
        quote=quote,
        normalized=Normalized(comparator="eq", value=value, unit=unit),
        claim_supported=f"{expr_id}:{subject}",
        verified=False,
        verifier_log={
            "expr_id": expr_id,
            "inputs": inputs,
            "function_version": calc.version,
            "params": p,
            "quote_sha256": hashlib.sha256(quote.encode("utf-8")).hexdigest(),
            "canonical_params_len": len(canonical_json(p)),
        },
        data_class=data_class,
    )


register_schedule_risk_calcs()
