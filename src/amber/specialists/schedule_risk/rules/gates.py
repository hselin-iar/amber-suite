"""Hard gates and input quality rules SR-1, SR-2, SR-3, SR-9, SR-16, SR-18, SR-20."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from amber.core.contract.tasks.schedule_risk import ChainStage
from amber.specialists.schedule_risk.config import rulepack_value
from amber.specialists.schedule_risk.domain.calendars import workdays_between
from amber.specialists.schedule_risk.ids import SR_1, SR_2, SR_3, SR_9, SR_16, SR_18, SR_20
from amber.specialists.schedule_risk.models import (
    CheckRecord,
    LeadTimeView,
    PrequalView,
    ProcurementChain,
    RuleOutcome,
    ScheduleModel,
    WorkCalendar,
)

__all__ = [
    "check_sr_1",
    "check_sr_2",
    "check_sr_3",
    "check_sr_9",
    "check_sr_16",
    "check_sr_18",
    "check_sr_20",
]


def _rp_val(rulepack: Mapping[str, Any], key: str, default: Any) -> Any:
    return rulepack_value(rulepack, key, default=default)


def check_sr_9(request_text: str, rulepack: Mapping[str, Any]) -> RuleOutcome:
    """Block consequential / forensic entitlement prompts (Hard gate)."""
    terms: Sequence[str] = _rp_val(rulepack, "consequential_terms", ())
    lowered = request_text.casefold()
    matched = [t for t in terms if t.casefold() in lowered]
    if not matched:
        return RuleOutcome(
            rule_id=SR_9,
            checks=(CheckRecord(SR_9, "pass", None, "No consequential terms detected"),),
        )
    return RuleOutcome(
        rule_id=SR_9,
        checks=(CheckRecord(SR_9, "fail", None, f"POLICY_BLOCKED: {matched[0]}"),),
        status_floor="blocked",
        metadata={"matched_terms": matched},
    )


def check_sr_1(model: ScheduleModel | None, parse_error: str | None) -> RuleOutcome:
    """Require a readable schedule and data date."""
    if model is not None and parse_error is None:
        return RuleOutcome(
            rule_id=SR_1,
            checks=(CheckRecord(SR_1, "pass", model.document_id, "Schedule readable"),),
        )
    return RuleOutcome(
        rule_id=SR_1,
        checks=(CheckRecord(SR_1, "fail", None, parse_error or "No schedule resolved"),),
        open_items=(
            {
                "reason_code": "DOCUMENT_MISSING",
                "needed": "schedule",
                "from_role": "scheduler",
                "question": "Provide a readable schedule file (XER, MSPDI, PMXML, or CSV bundle).",
                "answer_schema": {"schedule_document_id": "string"},
                "blocking": True,
                "owner_role": "scheduler",
            },
        ),
        status_floor="needs_human",
    )


def check_sr_18(model: ScheduleModel, rulepack: Mapping[str, Any]) -> RuleOutcome:
    """Spotlight prompt-injection text in activity names or notes without changing status."""
    patterns: Sequence[str] = _rp_val(rulepack, "injection_patterns", ())
    findings: list[tuple[str, dict[str, Any]]] = []
    for ref in sorted(model.activities):
        act = model.activities[ref]
        for field, text in (("name", act.name), ("notes_text", act.notes_text)):
            lowered = text.casefold()
            if any(pat.casefold() in lowered for pat in patterns):
                findings.append(
                    (
                        "document_text_instruction",
                        {
                            "document_id": model.document_id,
                            "activity_ref": ref,
                            "field": field,
                            "quote": text[:200],
                        },
                    )
                )
    return RuleOutcome(
        rule_id=SR_18,
        checks=(
            CheckRecord(
                SR_18,
                "fail" if findings else "pass",
                model.document_id,
                f"{len(findings)} instruction-like text hit(s)" if findings else "Clean",
            ),
        ),
        findings=tuple(findings),
    )


def check_sr_2(
    model: ScheduleModel,
    lead_times: Mapping[str, LeadTimeView],
    po_log_dates: Mapping[str, date],
    *,
    as_of: date,
    rulepack: Mapping[str, Any],
) -> RuleOutcome:
    """Flag stale schedule data date, stale lead_time result, or newer PO log."""
    stale_after = int(_rp_val(rulepack, "stale_after_days", 30))
    lt_max_age = int(_rp_val(rulepack, "lt_max_age_days", 30))
    findings: list[tuple[str, dict[str, Any]]] = []
    open_items: list[dict[str, Any]] = []

    sched_age = (as_of - model.data_date).days
    if sched_age > stale_after:
        findings.append(
            (
                "stale_input",
                {
                    "input_ref": model.document_id,
                    "age_days": sched_age,
                    "limit_days": stale_after,
                    "input_kind": "schedule",
                },
            )
        )
        open_items.append(
            {
                "reason_code": "DOCUMENT_STALE",
                "needed": model.document_id,
                "from_role": "scheduler",
                "question": f"Schedule data date is {sched_age} days old; provide current update.",
                "answer_schema": {"schedule_document_id": "string"},
                "blocking": False,
                "owner_role": "scheduler",
            }
        )

    for lt in lead_times.values():
        lt_age = (as_of - lt.as_of).days
        if as_of > lt.valid_until or lt_age > lt_max_age:
            findings.append(
                (
                    "stale_input",
                    {
                        "input_ref": lt.result_id,
                        "age_days": lt_age,
                        "limit_days": lt_max_age,
                        "input_kind": "lead_time_result",
                    },
                )
            )

    for doc_id, log_date in po_log_dates.items():
        if log_date > model.data_date:
            findings.append(
                (
                    "stale_input",
                    {
                        "input_ref": doc_id,
                        "age_days": (log_date - model.data_date).days,
                        "limit_days": 0,
                        "input_kind": "po_log_newer_than_schedule",
                    },
                )
            )

    return RuleOutcome(
        rule_id=SR_2,
        checks=(
            CheckRecord(
                SR_2,
                "fail" if findings else "pass",
                model.document_id,
                f"{len(findings)} stale input(s)" if findings else "Inputs fresh",
            ),
        ),
        findings=tuple(findings),
        open_items=tuple(open_items),
        metadata={"indicative": bool(findings)},
    )


def check_sr_3(
    item_id: str,
    field: str,
    date_a: date | None,
    date_b: date | None,
    evidence_a: Sequence[str],
    evidence_b: Sequence[str],
    cal: WorkCalendar,
) -> RuleOutcome:
    """Detect >0 wd disagreement between two date sources without choosing either."""
    if date_a is None or date_b is None:
        return RuleOutcome(
            rule_id=SR_3, checks=(CheckRecord(SR_3, "pass", item_id, "Single source"),)
        )
    diff = abs(workdays_between(cal, date_a, date_b))
    if diff == 0:
        return RuleOutcome(
            rule_id=SR_3, checks=(CheckRecord(SR_3, "pass", item_id, "Date sources agree"),)
        )
    payload = {
        "item_id": item_id,
        "field": field,
        "value_a": date_a.isoformat(),
        "value_b": date_b.isoformat(),
        "evidence_ids_a": list(evidence_a),
        "evidence_ids_b": list(evidence_b),
        "outcomes": [],
        "difference_working_days": diff,
    }
    return RuleOutcome(
        rule_id=SR_3,
        checks=(CheckRecord(SR_3, "fail", item_id, f"Conflict on {field}: {diff} wd"),),
        findings=(("date_conflict", payload),),
        open_items=(
            {
                "reason_code": "VALUE_CONFLICT",
                "needed": f"{item_id}:{field}",
                "from_role": "procurement_manager",
                "question": f"Resolve {field} conflict for {item_id}: {date_a} vs {date_b}.",
                "answer_schema": {"chosen_date": "date"},
                "blocking": True,
                "owner_role": "procurement_manager",
            },
        ),
    )


def check_sr_16(model: ScheduleModel, chain: ProcurementChain) -> RuleOutcome:
    """Check for missing or un-annotated 7-day calendars on linked chain activities."""
    issues: list[str] = []
    for row in chain.stages:
        if not row.activity_ref or row.activity_ref not in model.activities:
            continue
        act = model.activities[row.activity_ref]
        if act.calendar_id is None or act.calendar_id not in model.calendars:
            issues.append(act.activity_ref)
        elif row.stage == ChainStage.FABRICATION:
            cal = model.calendars[act.calendar_id]
            if len(cal.work_weekdays) == 7 and not act.notes_text.strip():
                issues.append(act.activity_ref)
    if not issues:
        return RuleOutcome(
            rule_id=SR_16, checks=(CheckRecord(SR_16, "pass", chain.item_id, "Calendars valid"),)
        )
    return RuleOutcome(
        rule_id=SR_16,
        checks=(
            CheckRecord(SR_16, "fail", ",".join(issues), "Missing or 7-day calendar fallback"),
        ),
        assumptions=(
            {
                "statement": f"Project default calendar assumed for {', '.join(issues)} (SR-16).",
                "impact": "confidence band capped at medium",
                "editable_by_human": False,
            },
        ),
        metadata={"cap_band": "medium"},
    )


def check_sr_20(
    company_id: str | None,
    prequal: PrequalView | None,
    item_milestones: Mapping[str, date],
) -> RuleOutcome:
    """Annotate scenario with prequal notice / expiry before milestone without moving dates."""
    if not company_id or prequal is None:
        return RuleOutcome(
            rule_id=SR_20, checks=(CheckRecord(SR_20, "pass", company_id, "No prequal notice"),)
        )
    open_items: list[dict[str, Any]] = []
    if prequal.valid_until is not None:
        for label, mdate in sorted(item_milestones.items()):
            if prequal.valid_until < mdate:
                open_items.append(
                    {
                        "reason_code": "EXPIRY_BEFORE_MILESTONE",
                        "needed": f"{company_id}:{label}",
                        "from_role": "procurement_manager",
                        "question": (
                            f"Prequalification for {company_id} expires {prequal.valid_until} "
                            f"before {label} ({mdate})."
                        ),
                        "answer_schema": {"renewed_valid_until": "date"},
                        "blocking": False,
                        "owner_role": "procurement_manager",
                    }
                )
    flagged = (
        prequal.screen_result != "criteria_met" or bool(prequal.expiry_notices) or bool(open_items)
    )
    return RuleOutcome(
        rule_id=SR_20,
        checks=(
            CheckRecord(
                SR_20,
                "fail" if flagged else "pass",
                company_id,
                f"prequal screen={prequal.screen_result}",
            ),
        ),
        open_items=tuple(open_items),
        metadata={"annotated": flagged},
    )
