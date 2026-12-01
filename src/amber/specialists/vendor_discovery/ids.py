"""Build outcome-independent discovery identifiers."""

from base64 import b32encode
from collections.abc import Mapping
from hashlib import sha256

from amber.core.contract.ids import canonical_json
from amber.core.contract.tasks.vendor_discovery import FindVendorsTask, PairMember, VdFindingType

_SUBJECT_FIELDS = {
    "vendor_candidate": ("need_key", "company_id"),
    "inactive_entity": ("need_key", "company_id"),
    "role_unverified": ("need_key", "company_id"),
    "vendor_lead_unranked": ("need_key", "lead_id"),
    "identity_conflict": ("need_key", "lead_id"),
    "registry_coverage_note": ("subject_ref", "registry_source_id"),
    "evidence_gap_forwarded": ("company_id",),
    "adverse_mention_unverified": ("entity_id", "url"),
    "source_quarantined": ("source_id", "url"),
    "stale_source": ("source_id", "url"),
    "url_not_live": ("source_id", "url"),
    "privacy_restricted": ("entity_id",),
    "radius_shortfall": ("need_key",),
    "entity_redirect": ("old_company_id",),
    "entity_resolved": ("record_ref",),
    "match_candidates": ("record_ref",),
    "entity_status_changed": ("company_id",),
    "terms_restricted_source": ("source_id",),
}


def lead_id(normalized_name: str, source_id: str, source_key: str) -> str:
    digest = sha256(canonical_json([normalized_name, source_id, source_key]).encode()).digest()
    return "LD-" + b32encode(digest).decode("ascii")[:12]


def record_ref(normalized_name: str, source_key: str, caller_ref: str | None = None) -> str:
    return (
        caller_ref
        or "REC-" + sha256(canonical_json([normalized_name, source_key]).encode()).hexdigest()[:10]
    )


def subject_ids_for(
    type_: VdFindingType,
    payload: Mapping[str, object],
    *,
    source_id: str | None = None,
) -> dict[str, object]:
    if type_ == "possible_duplicate":
        members = sorted(PairMember.model_validate(payload[key]).entity_id for key in ("a", "b"))
        return {"entity_id_a": members[0], "entity_id_b": members[1]}

    result = {field: payload.get(field) or "-" for field in _SUBJECT_FIELDS[type_]}
    if "url" in result:
        source_key = str(result.pop("url"))
        if source_key == "-":
            source_key = str(payload["document_id"])
        result["url_hash"] = sha256(source_key.encode()).hexdigest()[:12]
    if type_ == "url_not_live":
        if source_id is None:
            raise ValueError("A URL liveness finding needs an observed source ID")
        result["source_id"] = source_id
    return result


def need_key(task: FindVendorsTask) -> str:
    anchor = task.region.anchor
    need = task.need
    primary = need.equipment_class if need.kind == "PRODUCT_CLASS" else need.trade_code
    material = [
        need.kind,
        primary or need.spec_section or "-",
        need.product_id or "-",
        sorted(task.roles),
        anchor.postal_code or anchor.iso_3166_2,
        anchor.country,
    ]
    return "NK-" + b32encode(sha256(canonical_json(material).encode()).digest()).decode()[:12]
