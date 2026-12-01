from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from typing import Any

from amber.core.contract.envelope import Envelope
from amber.core.contract.ids import canonical_json, finding_id, result_id, subject_key
from amber.core.contract.tasks.compliance import PAYLOAD_BY_TYPE, subject_family_for
from amber.specialists.compliance.domain.ids import subject_ids_for
from amber.specialists.compliance.models import FindingDraft

SEVERITY = {
    "verdict_deviation_undisclosed": "blocking",
    "verdict_conflicting_evidence": "blocking",
    "document_identity_mismatch": "blocking",
    "verdict_deviation_declared": "review",
    "requirement_conflict": "review",
    "routed_to_design_professional": "review",
    "verdict_missing_evidence": "review",
}

STATEMENTS = {
    "requirement_record": "Extracted requirement for {parameter}.",
    "requirement_ambiguous": "Requirement needs review for {parameter}.",
    "requirement_conflict": "Conflicting requirements need review for {parameter}.",
    "submittal_summary": "Submittal compliance summary.",
    "disposition_suggestion": "Disposition suggestion requires human review.",
}


def ensure_one_finding_per_family_subject_type(findings: list[dict[str, Any]]) -> None:
    seen: set[tuple[str, str, str]] = set()
    for finding in findings:
        key = (
            str(finding["family"]),
            canonical_json(finding["subject_ids"]),
            str(finding["type"]),
        )
        if key in seen:
            raise ValueError(f"duplicate finding for family/subject/type: {key!r}")
        seen.add(key)


def assemble_findings(
    drafts: list[FindingDraft],
    *,
    evidence_for: dict[str, list[str]] | None = None,
    judgment_pair_keys: set[str] | None = None,
) -> list[dict[str, Any]]:
    evidence_for = evidence_for or {}
    judgment_pair_keys = judgment_pair_keys or set()
    findings: list[dict[str, Any]] = []
    identity_rows: list[dict[str, Any]] = []
    for draft in drafts:
        payload_model = PAYLOAD_BY_TYPE[draft.type]
        payload = payload_model.model_validate(draft.payload)
        payload_json = payload.model_dump(mode="json")
        family = subject_family_for(draft.type, payload_json)
        ids = subject_ids_for(draft.type, payload_json)
        ensure_one_finding_per_family_subject_type(
            [*identity_rows, {"family": family, "subject_ids": ids, "type": draft.type}]
        )
        identity_rows.append({"family": family, "subject_ids": ids, "type": draft.type})
        value_rows = [value.model_dump(mode="json") for value in payload.to_values(evidence_for)]
        confidence_kind = (
            "judgment"
            if draft.type == "document_identity_mismatch"
            or (
                draft.type.startswith("verdict_")
                and payload_json.get("pair_key") in judgment_pair_keys
            )
            else "extraction"
        )
        findings.append(
            {
                "finding_id": finding_id(draft.type, ids, draft.evidence_ids),
                "subject_key": subject_key(family, ids),
                "type": draft.type,
                "statement": _statement(draft.type, payload_json),
                "severity": draft.severity,
                "values": value_rows,
                "confidence": {
                    "band": "low",
                    "value": None,
                    "kind": confidence_kind,
                    "calibration": "uncalibrated",
                    "method": "compliance code assembly",
                    "interval": None,
                },
                "evidence_ids": draft.evidence_ids,
                "reviewer_role": _reviewer_role(draft.type, payload_json),
                "target_finding_ids": [],
                "dispute_state": "none",
                "check_status": None,
                "freshness": "fresh",
                "payload": payload_json,
            }
        )
    return findings


def assemble_envelope(
    *,
    request_id: str,
    correlation_id: str,
    specialist: dict[str, Any],
    status: str,
    summary: str,
    finding_drafts: list[FindingDraft],
    judgment_pair_keys: set[str] | None = None,
    evidence: list[dict[str, Any]],
    open_items: list[dict[str, Any]],
    handoff_requests: list[dict[str, Any]],
    assumptions: list[dict[str, Any]],
    checks_run: list[dict[str, Any]],
    depends_on: list[dict[str, Any]],
    dictionary_version: str,
    dictionary_hash: str,
    rule_pack_hash: str,
    run: dict[str, Any],
    review: dict[str, Any],
    errors: list[dict[str, Any]],
    as_of: date | None = None,
    valid_until: date | None = None,
    model_runtime: dict[str, Any] | None = None,
    created_at: datetime,
) -> Envelope:
    findings = assemble_findings(
        finding_drafts,
        judgment_pair_keys=judgment_pair_keys,
    )
    config_edges = config_dependencies(
        dictionary_version=dictionary_version,
        dictionary_hash=dictionary_hash,
        rule_pack_version=str(run["rule_pack_version"]),
        rule_pack_hash=rule_pack_hash,
    )
    existing_refs = {item["ref_id"] for item in depends_on if item.get("kind") == "config"}
    merged_dependencies: list[Mapping[str, Any]] = [
        *depends_on,
        *(item for item in config_edges if item["ref_id"] not in existing_refs),
    ]
    envelope_data = {
        "schema_version": "1.0.0",
        "request_id": request_id,
        "correlation_id": correlation_id,
        "result_id": result_id(
            {"status": status, "findings": findings},
            {"request_id": request_id, "correlation_id": correlation_id},
        ),
        "specialist": specialist,
        "model_runtime": model_runtime,
        "status": status,
        "summary": summary,
        "findings": findings,
        "evidence": evidence,
        "open_items": open_items,
        "handoff_requests": handoff_requests,
        "assumptions": assumptions,
        "checks_run": checks_run,
        "depends_on": merged_dependencies,
        "as_of": as_of,
        "valid_until": valid_until,
        "created_at": created_at,
        "review": review,
        "errors": errors,
        "run": run,
        "next_cursor": None,
    }
    return Envelope.model_validate(envelope_data)


def config_dependencies(
    *,
    dictionary_version: str,
    dictionary_hash: str,
    rule_pack_version: str,
    rule_pack_hash: str,
) -> list[dict[str, str | None]]:
    if not dictionary_version or not rule_pack_version:
        raise ValueError("dictionary and rule-pack versions are required")
    for label, digest in (
        ("dictionary", dictionary_hash),
        ("rule pack", rule_pack_hash),
    ):
        if len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest):
            raise ValueError(f"{label} content hash must be lowercase SHA-256 hex")
    return [
        {
            "ref_id": "config/compliance/dictionary.yaml",
            "kind": "config",
            "version": dictionary_version,
            "content_hash": dictionary_hash,
        },
        {
            "ref_id": "config/rulepacks/compliance.yaml",
            "kind": "config",
            "version": rule_pack_version,
            "content_hash": rule_pack_hash,
        },
    ]


def _statement(type_: str, payload: dict[str, Any]) -> str:
    template = STATEMENTS.get(type_, "Compliance finding for {parameter}.")
    return template.format(parameter=payload.get("parameter") or "item")


def _reviewer_role(type_: str, payload: dict[str, Any]) -> str:
    if type_ == "routed_to_design_professional":
        return "design_professional"
    if type_.startswith("verdict_") and payload.get("safety_class"):
        return "design_professional"
    if type_ in ("rfi_draft",):
        return "design_professional"
    return "submittal_reviewer"
