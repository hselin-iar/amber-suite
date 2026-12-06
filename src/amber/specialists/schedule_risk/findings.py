"""Finding constructors and payload validation for schedule delivery risk (DOC3 §P.2.4, §P.2.5)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from amber.core.contract import Confidence, Finding, Severity, ids
from amber.core.contract.tasks.schedule_risk import (
    PAYLOAD_MODELS,
    SCHEDULE_RISK_DEFAULT_SEVERITY,
    SUBJECT_FAMILY,
    ScheduleRiskFindingType,
)
from amber.specialists.schedule_risk.confidence import confidence_for
from amber.specialists.schedule_risk.ids import subject_ids_for

__all__ = ["FindingFactory", "build_finding"]

_REVIEW_ROLES: dict[str, str] = {
    "schedule_health": "scheduler",
    "cpm_cross_check": "scheduler",
    "logic_cycle": "scheduler",
    "item_unlinked": "scheduler",
    "delivery_risk_class": "project_manager",
    "date_conflict": "procurement_manager",
    "stale_input": "scheduler",
    "mitigation_option": "project_manager",
    "document_text_instruction": "security_reviewer",
}


class FindingFactory:
    """Validate payloads, enforce SR-18/subject uniqueness, and build contract Findings."""

    def __init__(self) -> None:
        self._seen: set[tuple[str, str]] = set()

    def build(
        self,
        finding_type: ScheduleRiskFindingType,
        payload: Mapping[str, Any],
        *,
        statement: str,
        evidence_ids: Sequence[str],
        evidence_for: Mapping[str, Sequence[str]] | None = None,
        severity: Severity | None = None,
        confidence: Confidence | None = None,
        confidence_inputs: Mapping[str, Any] | None = None,
        reviewer_role: str | None = None,
        target_finding_ids: Sequence[str] = (),
        schedule_document_id: str | None = None,
    ) -> Finding:
        model_cls = PAYLOAD_MODELS[finding_type]
        validated = model_cls.model_validate(payload)
        dumped = validated.model_dump(mode="json")

        subject_src = dict(dumped)
        if schedule_document_id is not None and "schedule_document_id" not in subject_src:
            subject_src["schedule_document_id"] = schedule_document_id
        s_ids = subject_ids_for(finding_type, subject_src)
        s_key = ids.subject_key(SUBJECT_FAMILY[finding_type], s_ids)

        uniqueness = (finding_type, s_key)
        if uniqueness in self._seen:
            raise ValueError(f"Duplicate schedule_risk finding for ({finding_type}, {s_key})")
        self._seen.add(uniqueness)

        ev_list = list(dict.fromkeys(evidence_ids))
        ev_map: dict[str, list[str]] = {k: list(v) for k, v in (evidence_for or {}).items()}
        values = validated.to_values(ev_map)
        resolved_severity: Severity = (
            severity if severity is not None else SCHEDULE_RISK_DEFAULT_SEVERITY[finding_type]
        )
        resolved_confidence = (
            confidence
            if confidence is not None
            else confidence_for(finding_type, dict(confidence_inputs or {}))
        )
        role = reviewer_role if reviewer_role is not None else _REVIEW_ROLES.get(finding_type)
        fid = ids.finding_id(finding_type, s_ids, ev_list)
        return Finding(
            finding_id=fid,
            subject_key=s_key,
            type=finding_type,
            statement=statement,
            severity=resolved_severity,
            values=values,
            confidence=resolved_confidence,
            evidence_ids=ev_list,
            reviewer_role=role,
            target_finding_ids=list(dict.fromkeys(target_finding_ids)),
            payload=dumped,
        )


def build_finding(
    finding_type: ScheduleRiskFindingType,
    payload: Mapping[str, Any],
    *,
    statement: str,
    evidence_ids: Sequence[str],
    evidence_for: Mapping[str, Sequence[str]] | None = None,
    severity: Severity | None = None,
    confidence: Confidence | None = None,
    confidence_inputs: Mapping[str, Any] | None = None,
    schedule_document_id: str | None = None,
) -> Finding:
    """Convenience single-finding builder without cross-finding uniqueness tracking."""
    return FindingFactory().build(
        finding_type,
        payload,
        statement=statement,
        evidence_ids=evidence_ids,
        evidence_for=evidence_for,
        severity=severity,
        confidence=confidence,
        confidence_inputs=confidence_inputs,
        schedule_document_id=schedule_document_id,
    )
