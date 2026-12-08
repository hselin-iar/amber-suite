"""Open-item constructors for schedule delivery risk (DOC3 §P.6.1, §P.6.2)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any, cast

from amber.core.contract.envelope import OpenItem
from amber.core.contract.ids import digest26
from amber.core.contract.registries import TolerantOpenItemReason
from amber.core.specialist_answers import answer_schema as typed_answer_schema

__all__ = ["build_open_item", "open_item_from_rule"]


def build_open_item(
    *,
    reason_code: str,
    needed: str,
    from_role: str,
    owner_role: str,
    question: str,
    answer_schema: Mapping[str, Any] | None = None,
    blocking: bool = False,
    deadline: date | None = None,
    finding_ids: Sequence[str] = (),
) -> OpenItem:
    """Construct a deterministic OpenItem validated against the core contract."""
    oi_id = "OI-" + digest26(
        {
            "reason_code": reason_code,
            "needed": needed,
            "owner_role": owner_role,
            "from_role": from_role,
            "blocking": blocking,
        }
    )
    return OpenItem(
        open_item_id=oi_id,
        reason_code=cast(TolerantOpenItemReason, reason_code),
        needed=needed,
        from_role=from_role,
        question=question[:300],
        answer_schema=dict(answer_schema or {"note": "string"}),
        blocking=blocking,
        deadline=deadline,
        finding_ids=list(dict.fromkeys(finding_ids)),
        owner_role=owner_role,
    )


def open_item_from_rule(
    raw: Mapping[str, Any],
    *,
    finding_ids: Sequence[str] = (),
) -> OpenItem:
    """Convert a rule-pack open-item dictionary into a contract OpenItem."""
    reason_code = str(raw["reason_code"])
    owner_role = str(raw.get("owner_role") or raw.get("from_role") or "project_manager")
    from_role = str(raw.get("from_role") or owner_role)
    needed = str(
        raw.get("needed")
        or (
            f"{raw['item_id']}:{raw['scenario_label']}"
            if raw.get("item_id") and raw.get("scenario_label")
            else raw.get("item_id") or reason_code.lower()
        )
    )
    default_schemas: dict[str, dict[str, Any]] = {
        "LINK_UNCONFIRMED": {"activity_ref": "string", "chain_stage": "string"},
        "EXPERT_ESTIMATE_NEEDED": {
            "p50_days": "integer",
            "p80_days": "integer",
            "p10_days": "integer|null",
            "start_event": "string",
            "end_event": "string",
            "calendar": "CALENDAR_DAYS|WORKING_DAYS",
            "rationale": "string",
        },
        "VALUE_CONFLICT": {"source_of_truth": "schedule|po_log|supplied", "date": "date"},
        "MITIGATION_DECISION_NEEDED": {
            "choice": "accept_mitigation|revise_schedule|escalate",
            "note": "string",
        },
        "COMPLIANCE_PENDING": {"submittal_id": "string", "note": "string"},
        "MILESTONE_PAIR_NEEDED": {"clock_start": "string"},
        "SCHEDULE_FIX_REQUIRED": {"fix_note": "string"},
        "DOCUMENT_MISSING": {"schedule_document_id": "string"},
        "DOCUMENT_STALE": {"schedule_document_id": "string"},
        "EXPIRY_BEFORE_MILESTONE": {"renewed_valid_until": "date"},
        "EVIDENCE_INSUFFICIENT": {"value": "string"},
    }
    schema = raw.get("answer_schema") or default_schemas.get(
        reason_code, typed_answer_schema(reason_code)
    )
    deadline_raw = raw.get("deadline")
    deadline = (
        deadline_raw
        if isinstance(deadline_raw, date)
        else (date.fromisoformat(str(deadline_raw)) if deadline_raw else None)
    )
    return build_open_item(
        reason_code=reason_code,
        needed=needed,
        from_role=from_role,
        owner_role=owner_role,
        question=str(raw.get("question") or f"Action needed: {reason_code}"),
        answer_schema=dict(schema),
        blocking=bool(raw.get("blocking", False)),
        deadline=deadline,
        finding_ids=finding_ids,
    )
