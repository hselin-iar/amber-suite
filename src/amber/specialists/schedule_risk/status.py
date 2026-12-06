"""Deterministic envelope status precedence for schedule delivery risk (DOC3 §P.6.1)."""

from __future__ import annotations

from collections.abc import Sequence

from amber.core.contract.base import Status
from amber.core.contract.envelope import ErrorItem, Finding, OpenItem
from amber.core.contract.registries import ErrorCode
from amber.core.contract.tasks.schedule_risk import HealthStatus, RiskClass

__all__ = ["decide_envelope_status"]

_ERROR_CODES = frozenset(
    {
        ErrorCode.SCHEMA_INVALID.value,
        ErrorCode.SCOPE_VIOLATION.value,
        "INTERNAL",
        "SCHEMA_INVALID",
        "SCOPE_VIOLATION",
        "other",
    }
)
_BLOCKED_CODES = frozenset(
    {
        ErrorCode.POLICY_BLOCKED.value,
        ErrorCode.OPERATOR_CANCELLED.value,
        "POLICY_BLOCKED",
        "OPERATOR_CANCELLED",
    }
)


def decide_envelope_status(
    *,
    tool: str,
    errors: Sequence[ErrorItem] = (),
    open_items: Sequence[OpenItem] = (),
    findings: Sequence[Finding] = (),
    verifier_dropped: Sequence[str] = (),
    gate_effects: Sequence[str] = (),
    budget_exhausted: bool = False,
    health_status: HealthStatus | None = None,
    requested_classes: Sequence[RiskClass] = (),
) -> Status:
    """Apply §P.6.1 precedence: error > blocked > needs_human > partial > abstained > complete."""
    err_codes = {str(e.code) for e in errors}
    if err_codes & _ERROR_CODES:
        return "error"
    has_unavail = ErrorCode.MODEL_UNAVAILABLE.value in err_codes or "MODEL_UNAVAILABLE" in err_codes
    if has_unavail and tool != "schedule_risk.check_schedule_health":
        return "error"

    if (err_codes & _BLOCKED_CODES) or ("blocked" in gate_effects):
        return "blocked"

    if any(item.blocking for item in open_items) or ("needs_human" in gate_effects):
        return "needs_human"
    if tool == "schedule_risk.check_schedule_health" and health_status in (
        HealthStatus.restricted,
        HealthStatus.unusable,
    ):
        return "needs_human"

    all_dropped_or_failed = bool(verifier_dropped) and not findings
    all_abstained_only = (
        ErrorCode.VERIFIER_FAILED.value in err_codes or "VERIFIER_FAILED" in err_codes
    ) and not findings
    if (
        all_dropped_or_failed
        or all_abstained_only
        or ("abstained" in gate_effects and not findings)
    ):
        return "abstained"

    non_blocking_unknown = any(rc == RiskClass.cannot_determine for rc in requested_classes)
    if (
        budget_exhausted
        or bool(verifier_dropped)
        or non_blocking_unknown
        or ("partial" in gate_effects)
    ):
        if not findings and (verifier_dropped or ("abstained" in gate_effects)):
            return "abstained"
        return "partial"

    return "complete"
