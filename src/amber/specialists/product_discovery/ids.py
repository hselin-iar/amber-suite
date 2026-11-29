"""Align product findings by outcome-independent subjects."""

from collections.abc import Mapping

from amber.core.contract.tasks.product_discovery import PdFindingType

_FIELDS: dict[str, tuple[str, ...]] = {
    "requirement_extracted": ("requirement_id",),
    "requirement_ambiguous": ("requirement_id",),
    "specified_product_identity": ("item_id", "mention_id"),
    "substitution_clause": ("item_id", "document_id"),
    "candidate_product": ("product_id",),
    "matrix_cell": ("requirement_id", "product_id"),
    "evidence_conflict": ("requirement_id", "product_id"),
    "claim_only_certification": ("requirement_id", "product_id"),
    "candidate_completeness": ("product_id", "requirement_set_id"),
    "stale_maker_document": ("product_id", "document_id"),
    "delivery_claim_flag": ("product_id", "document_id"),
    "consequential_item": ("item_id",),
    "injection_quarantined": ("document_id",),
    "no_candidates_found": ("item_id",),
    "possible_rebrand": ("product_id_a", "product_id_b"),
    "human_lookup_required": ("product_id", "source_id", "requirement_id"),
}


def subject_ids_for(type_: PdFindingType, payload: Mapping[str, object]) -> dict[str, object]:
    result = {key: payload.get(key) or "-" for key in _FIELDS[type_]}
    if type_ == "specified_product_identity":
        result["mention_id"] = payload.get("mention_id") or "basis"
    elif type_ == "consequential_item":
        result["rule_id"] = "A1-H7"
    elif type_ == "injection_quarantined":
        result["rule_id"] = "A1-H8"
    elif type_ == "possible_rebrand":
        first, second = sorted((str(result["product_id_a"]), str(result["product_id_b"])))
        result.update(product_id_a=first, product_id_b=second)
    return result
