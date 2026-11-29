"""Pre-qualification identifiers from stable subject fields."""

from collections.abc import Mapping

_FIELDS: dict[str, tuple[str, ...]] = {
    "criteria_set_built": ("criterion_id",),
    "policy_line_unmapped": ("document_id", "page"),
    "criterion_restricted": ("criterion_id",),
    "criterion_result": ("criterion_id",),
    "not_assessed": ("criterion_id",),
    "vendor_screen_summary": (),
    "document_missing": ("criterion_id",),
    "document_stale": ("criterion_id",),
    "value_conflict": ("field", "criterion_id"),
    "stated_vs_recomputed": ("criterion_id",),
    "registry_possible_match": ("registry_source_id", "record_ref"),
    "registry_exclusion_hit": ("registry_source_id", "record_ref"),
    "registry_not_found": ("registry_source_id", "record_ref"),
    "adverse_item": ("kind", "record_ref"),
    "coverage_term_issue": ("policy_line", "issue"),
    "expiry_before_milestone": ("criterion_id", "milestone_label"),
    "extraction_unverified": ("document_id", "field"),
    "injection_text_found": ("document_id",),
    "possible_alteration": ("document_id",),
}


def criterion_id(criteria_set_id: str, template: str, n: str) -> str:
    return f"{criteria_set_id}/{template}/{n}"


def subject_ids_for(type_: str, payload: Mapping[str, object]) -> dict[str, object]:
    result = {"criteria_set_id": payload["criteria_set_id"]}
    if payload.get("company_id") is not None:
        result["company_id"] = payload["company_id"]
    for field in _FIELDS[type_]:
        value = payload.get(field)
        if type_ == "adverse_item" and field == "record_ref":
            value = value or payload.get("document_id")
        result[field] = value if value is not None else "-"
    return result
