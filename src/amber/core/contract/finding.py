"""Finding (DOC3-overall §3.13 L-5). LOCKED."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Literal

from amber.core.contract.base import EvidenceId, FindingId, OpenModel, Severity, SubjectKey

__all__ = ["Confidence", "Finding", "Interval", "Value"]


class Interval(OpenModel):
    """CR-lead_time-02 / schedule_risk-03 (§2.13); `level` per CR-lead_time-04 (§2.15 A)."""

    p10: Decimal | None = None
    p50: Decimal
    p80: Decimal
    unit: Literal["weeks", "days", "date"]
    level: Decimal
    """Nominal probability between the reported bounds."""
    method: str
    calibrated: bool
    calibration_reason: str | None = None
    n_comparable: int | None = None
    coverage_last_checked: date | None = None


class Confidence(OpenModel):
    band: Literal["low", "medium", "high"]
    value: Decimal | None = None
    kind: Literal["extraction", "match", "judgment"]
    calibration: Literal["measured", "uncalibrated"]
    method: str
    interval: Interval | None = None
    """lead_time and schedule_risk only."""


class Value(OpenModel):
    field: str
    value: Any
    unit: str | None = None
    as_of: date | None = None
    status: Literal["ok", "missing", "stale", "conflicting"]
    evidence_ids: list[EvidenceId] = []  # noqa: RUF012 (pydantic copies defaults)


class Finding(OpenModel):
    finding_id: FindingId
    subject_key: SubjectKey
    type: str
    """Namespaced per specialist registry (tasks/<folder>.py)."""
    statement: str
    severity: Severity
    values: list[Value] = []  # noqa: RUF012 (pydantic copies defaults)
    confidence: Confidence
    evidence_ids: list[EvidenceId]
    reviewer_role: str | None = None
    target_finding_ids: list[FindingId] = []  # noqa: RUF012 (pydantic copies defaults)
    """CR-reviewer-01."""
    dispute_state: Literal["none", "disputed", "resolved"] = "none"
    """Coordinator-written only (CR-reviewer-03)."""
    check_status: Literal["DISCOVERED_UNCHECKED", "COMPLIANCE_RESULT_LINKED"] | None = None
    freshness: Literal["fresh", "stale", "superseded"] = "fresh"
    payload: dict[str, Any] = {}  # noqa: RUF012 (pydantic copies defaults)
    """Specialist-specific; schema = tasks/<folder>.<Type>Payload."""
