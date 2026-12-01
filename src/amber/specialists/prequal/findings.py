"""Build findings and enforce per-envelope subject uniqueness."""

from collections.abc import Mapping, Sequence

from amber.core.contract import Confidence, Finding, Value, ids
from amber.core.contract.base import Severity
from amber.core.contract.tasks.prequal import (
    PAYLOAD_MODELS,
    PrequalFindingType,
    subject_family_for,
)
from amber.specialists.prequal.ids import subject_ids_for

_ROLES: dict[str, str] = {
    "criterion_restricted": "counsel",
    "registry_exclusion_hit": "counsel",
    "not_assessed": "procurement_coordinator",
    "document_missing": "procurement_coordinator",
    "document_stale": "procurement_coordinator",
    "registry_not_found": "procurement_coordinator",
    "expiry_before_milestone": "procurement_coordinator",
    "stated_vs_recomputed": "safety_reviewer",
    "coverage_term_issue": "risk_manager",
    "injection_text_found": "security_reviewer",
    "possible_alteration": "security_reviewer",
}


class FindingFactory:
    def __init__(self) -> None:
        self._subjects: set[tuple[str, str]] = set()

    def build(
        self,
        type_: PrequalFindingType,
        payload: Mapping[str, object],
        *,
        statement: str,
        severity: Severity,
        confidence: Confidence,
        evidence_ids: Sequence[str] = (),
    ) -> Finding:
        data = PAYLOAD_MODELS[type_].model_validate(payload).model_dump(mode="json")
        family = subject_family_for(type_, data)
        subject = subject_ids_for(type_, data)
        key = ids.subject_key(family, subject)
        uniqueness = (family if family == "vendor_criterion" else type_, key)
        if uniqueness in self._subjects:
            raise ValueError(f"Duplicate pre-qualification finding for {key}")
        finding = Finding(
            type=type_,
            finding_id=ids.finding_id(type_, subject, evidence_ids),
            subject_key=key,
            statement=statement,
            severity=severity,
            values=[
                Value(
                    field=field,
                    value=value,
                    status="missing" if value is None else "ok",
                    evidence_ids=list(evidence_ids),
                )
                for field, value in data.items()
            ],
            confidence=confidence,
            evidence_ids=list(evidence_ids),
            reviewer_role=_ROLES.get(type_, "qualification_officer"),
            payload=data,
        )
        self._subjects.add(uniqueness)
        return finding
