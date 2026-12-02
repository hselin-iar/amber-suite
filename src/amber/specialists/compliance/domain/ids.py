import base64
import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any, cast


def requirement_id(section: str, article: str, param_code: str, ordinal: int) -> str:
    if ordinal < 1:
        raise ValueError("ordinal must be positive")
    section_digits = re.sub(r"\D", "", section)
    article_key = re.sub(r"[^A-Za-z0-9.-]", "", article)
    parameter_key = re.sub(r"[^A-Za-z0-9_-]", "", param_code).upper()
    if not section_digits or not article_key or not parameter_key:
        raise ValueError("section, article and parameter code are required")
    return f"REQ-{section_digits}-{article_key}-{parameter_key}-{ordinal:02d}"


def requirement_set_id(
    doc_hashes: list[str],
    task: Any,
    precedence_hash: str,
    dictionary_version: str,
    rule_pack_version: str,
) -> str:
    if not doc_hashes:
        raise ValueError("at least one document hash is required")
    task_dump = task.model_dump(mode="json") if hasattr(task, "model_dump") else task
    return "RS-" + _digest(
        [sorted(doc_hashes), task_dump, precedence_hash, dictionary_version, rule_pack_version]
    )


def claim_id(evidence_id: str, parameter: str) -> str:
    return "CL-" + _digest([evidence_id, parameter])


def declaration_id(evidence_id: str) -> str:
    return "DC-" + _digest(evidence_id)


def offered_key(tool: str, task: Any, item_id: str | None, candidate_lineage_ids: list[str]) -> str:
    if tool == "check_submittal":
        submittal_id = _field(task, "submittal_id")
        resolved_item = item_id or _field(task, "item_id")
        if not submittal_id or not resolved_item:
            raise ValueError("check_submittal offered_key requires submittal and item IDs")
        return f"{submittal_id}|{resolved_item}"
    if tool != "check_candidate":
        raise ValueError(f"unsupported compliance tool for offered_key: {tool!r}")
    product_id = _field(task, "product_id")
    if product_id:
        return str(product_id)
    if not candidate_lineage_ids:
        raise ValueError("candidate lineage IDs are required when product_id is absent")
    scope_id = _field(task, "bidder_scope_id") or ""
    resolved_item = item_id or _field(task, "item_id") or ""
    return f"{scope_id}|{resolved_item}|{min(candidate_lineage_ids)}"


def pair_key(requirement_id: str, offered_key: str) -> str:
    if not requirement_id or not offered_key:
        raise ValueError("requirement_id and offered_key are required")
    return "PK-" + _digest([requirement_id, offered_key])


def subject_ids_for(type_: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    if type_ in ("requirement_record", "requirement_ambiguous"):
        requirement_id = payload.get("requirement_id")
        if requirement_id is not None:
            return {"requirement_id": str(requirement_id)}
        if type_ == "requirement_ambiguous":
            return {
                "requirement_set_id": str(payload["requirement_set_id"]),
                "parameter": str(payload["parameter"]),
            }
        raise ValueError("requirement_record requires requirement_id")
    if type_ == "requirement_conflict":
        return {"requirement_ids": sorted(str(item) for item in payload["requirement_ids"])}
    if type_.startswith("verdict_") or type_ == "routed_to_design_professional":
        return {
            "requirement_id": str(payload["requirement_id"]),
            "offered_key": str(payload["offered_key"]),
        }
    if type_.startswith("package_"):
        return {
            "submittal_id": str(payload["submittal_id"]),
            "check": str(payload["check"]),
            "sd_code": str(payload.get("sd_code") or ""),
        }
    if type_ == "document_superseded":
        return {
            "document_id": str(payload["document_id"]),
            "cause": str(payload["cause"]),
        }
    if type_ == "document_identity_mismatch":
        return {"document_ids": sorted(str(item) for item in payload["document_ids"])}
    if type_ in ("submittal_summary", "disposition_suggestion"):
        submittal_id = payload.get("submittal_id") or payload.get("_offered_key")
        if not submittal_id:
            raise ValueError(f"{type_} requires a submittal ID or internal offered key")
        return {"submittal_id": str(submittal_id)}
    if type_ == "suspicious_hidden_text":
        return {
            "document_id": str(payload["document_id"]),
            "page": str(payload["page"]),
            "kind": str(payload["kind"]),
            "ordinal": str(payload.get("ordinal", 1)),
        }
    if type_ == "injection_text_quoted":
        return {
            "document_id": str(payload["document_id"]),
            "page": str(payload["page"]),
            "pattern_id": str(payload["pattern_id"]),
            "ordinal": str(payload.get("ordinal", 1)),
        }
    if type_ in ("rfi_draft", "supplier_question_draft"):
        subject_keys = payload.get("_about_subject_keys")
        if subject_keys is None:
            raise ValueError("question subject IDs require resolved about_finding subject keys")
        return {
            "template_id": str(payload["template_id"]),
            "about_subject_keys": sorted(str(item) for item in subject_keys),
        }
    raise KeyError(f"no compliance subject-ID rule for finding type {type_!r}")


def _field(source: Any, name: str) -> Any:
    if isinstance(source, Mapping):
        return cast(Mapping[str, Any], source).get(name)
    return getattr(source, name, None)


def _digest(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    return base64.b32encode(hashlib.sha256(encoded).digest()).decode().lower()[:26]
