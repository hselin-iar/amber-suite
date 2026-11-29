"""Build typed findings using common subject and evidence IDs."""

import re
from collections.abc import Mapping, Sequence

from amber.core.contract import Confidence, Finding, ids
from amber.core.contract.base import Severity
from amber.core.contract.tasks.product_discovery import (
    PAYLOAD_MODELS,
    PD_DEFAULT_SEVERITY,
    SUBJECT_FAMILY,
    PdFindingType,
)

from .ids import subject_ids_for

_APPROVAL = re.compile(r"\b(?:approved|equivalent|qualified|guaranteed|awarded|accepted)\b", re.I)
_ROLES = {
    "requirement_extracted": "spec_author",
    "requirement_ambiguous": "spec_author",
    "substitution_clause": "engineer_of_record",
    "matrix_cell": "engineer_of_record",
    "evidence_conflict": "engineer_of_record",
    "claim_only_certification": "compliance_reviewer",
    "delivery_claim_flag": "schedule_owner",
    "consequential_item": "licensed_professional",
    "injection_quarantined": "security_reviewer",
}
_SEVERITY = {"info": 0, "review": 1, "blocking": 2}


class FindingFactory:
    def __init__(self) -> None:
        self._seen: set[tuple[str, str]] = set()

    def build(
        self,
        type_: PdFindingType,
        payload: Mapping[str, object],
        *,
        statement: str,
        confidence: Confidence,
        evidence_ids: Sequence[str],
        severity: Severity | None = None,
    ) -> Finding:
        if _APPROVAL.search(statement):
            raise ValueError("Product discovery findings require neutral wording")
        validated = PAYLOAD_MODELS[type_].model_validate(payload)
        data = validated.model_dump(mode="json")
        subject = subject_ids_for(type_, data)
        key = ids.subject_key(SUBJECT_FAMILY[type_], subject)
        wire_type = f"product_discovery.{type_}"
        if (wire_type, key) in self._seen:
            raise ValueError("Duplicate product discovery finding")
        default = PD_DEFAULT_SEVERITY[type_]
        if type_ == "substitution_clause" and data["outcome"] in ("NOT_PERMITTED", "SOLE_SOURCE"):
            default = "blocking"
        if type_ == "matrix_cell" and data["status"] != "MET_BY_EVIDENCE":
            default = "review"
        level = (
            severity
            if severity is not None and _SEVERITY[severity] > _SEVERITY[default]
            else default
        )
        check_status = validated.model_dump(include={"check_status"}).get("check_status")
        finding = Finding.model_validate(
            {
                "finding_id": ids.finding_id(wire_type, subject, evidence_ids),
                "subject_key": key,
                "type": wire_type,
                "statement": statement,
                "severity": level,
                "values": validated.to_values({key: list(evidence_ids) for key in data}),
                "confidence": confidence,
                "evidence_ids": list(evidence_ids),
                "reviewer_role": _ROLES.get(type_, "procurement_lead"),
                "check_status": check_status,
                "payload": data,
            }
        )
        self._seen.add((wire_type, key))
        return finding
