"""Build findings from validated discovery payloads."""

from collections.abc import Mapping, Sequence

from amber.core.contract import Confidence, Finding, Value, ids
from amber.core.contract.tasks.vendor_discovery import (
    PAYLOAD_MODELS,
    SUBJECT_FAMILY,
    VD_DEFAULT_SEVERITY,
    VdFindingType,
)

from .domain.lint import lint_neutral
from .ids import subject_ids_for

_REVIEW_ROLES = {
    "vendor_candidate": "procurement_lead",
    "inactive_entity": "procurement_lead",
    "role_unverified": "procurement_lead",
    "vendor_lead_unranked": "procurement_lead",
    "identity_conflict": "vendor_master_data_owner",
    "possible_duplicate": "vendor_master_data_owner",
    "match_candidates": "vendor_master_data_owner",
    "evidence_gap_forwarded": "prequal_owner",
    "adverse_mention_unverified": "prequal_owner",
    "source_quarantined": "security_owner",
    "privacy_restricted": "privacy_owner",
    "radius_shortfall": "procurement_lead",
    "stale_source": "procurement_lead",
    "entity_status_changed": "procurement_lead",
    "terms_restricted_source": "procurement_lead",
}


class FindingFactory:
    def __init__(self) -> None:
        self._seen: set[tuple[str, str]] = set()

    def build(
        self,
        type_: VdFindingType,
        payload: Mapping[str, object],
        *,
        statement: str,
        confidence: Confidence,
        evidence_ids: Sequence[str],
        source_id: str | None = None,
    ) -> Finding:
        if lint_neutral(statement):
            raise ValueError("Discovery finding contains prohibited wording")
        data = PAYLOAD_MODELS[type_].model_validate(payload).model_dump(mode="json")
        subject = subject_ids_for(type_, data, source_id=source_id)
        key = ids.subject_key(SUBJECT_FAMILY[type_], subject)
        uniqueness = (type_, key)
        if uniqueness in self._seen:
            raise ValueError(f"Duplicate discovery finding for {key}")
        role = _REVIEW_ROLES.get(type_)
        if type_ == "vendor_candidate" and data["role_basis"] in (
            "MAKER_CHANNEL",
            "REGISTRY_CLASS",
        ):
            role = None
        wire_type = f"vendor_discovery.{type_}"
        finding = Finding(
            finding_id=ids.finding_id(wire_type, subject, evidence_ids),
            subject_key=key,
            type=wire_type,
            statement=statement,
            severity=VD_DEFAULT_SEVERITY[type_],
            confidence=confidence,
            evidence_ids=list(evidence_ids),
            values=[
                Value(
                    field=field,
                    value=value,
                    status="missing" if value is None else "ok",
                    evidence_ids=list(evidence_ids),
                )
                for field, value in data.items()
            ],
            reviewer_role=role,
            payload=data,
        )
        self._seen.add(uniqueness)
        return finding
