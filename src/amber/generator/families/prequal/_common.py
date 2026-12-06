"""Shared builder for pre-qualification synthetic cases & answer keys (DOC3-PQ §P.10)."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from typing import Any

from amber.core.contract.base import SCHEMA_VERSION, SpecialistId
from amber.core.contract.ids import canonical_json, digest26, subject_key
from amber.core.contract.shared_types import Region
from amber.core.contract.tasks.prequal import (
    AssessVendorsTask,
    PrequalFindingType,
    subject_family_for,
)
from amber.generator import names
from amber.generator.case import (
    AnswerKey,
    Case,
    CaseDocument,
    Family,
    FamilyParams,
    GoldRow,
    provenance,
)
from amber.generator.keys.company_id import company_id_for
from amber.generator.render.prequal import (
    render_adversarial_pq_pdf,
    render_bond_letter_pdf,
    render_coi_pdf,
    render_emr_worksheet_pdf,
    render_osha300a_pdf,
)

__all__ = [
    "ASSESS_TOOL",
    "PQ_SPECIALIST",
    "build_pq_case",
    "pq_subject_key",
]

PQ_SPECIALIST: SpecialistId = "vendor_prequalification"
ASSESS_TOOL = "prequal.assess_vendors"

_PQ_FIELDS: dict[str, tuple[str, ...]] = {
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


def pq_subject_key(finding_type: PrequalFindingType, payload: Mapping[str, Any]) -> str:
    """Compute outcome-free `SK-<26>` matching prequal's contract table."""
    family = subject_family_for(finding_type, dict(payload))
    sids: dict[str, Any] = {"criteria_set_id": payload["criteria_set_id"]}
    if payload.get("company_id") is not None:
        sids["company_id"] = payload["company_id"]
    for field in _PQ_FIELDS[finding_type]:
        val = payload.get(field)
        if finding_type == "adverse_item" and field == "record_ref":
            val = val or payload.get("document_id")
        sids[field] = val if val is not None else "-"
    return subject_key(family, sids)


def build_pq_case(
    family: Family,
    seed: int,
    params: FamilyParams,
    *,
    case_prefix: str,
    planted_issue_id: str | None,
    finding_type: PrequalFindingType = "criterion_result",
    criterion_template: str = "insurance_dates",
    expected_fields: dict[str, Any] | None = None,
    doc_kind: str = "coi",
    doc_kwargs: Mapping[str, Any] = {},
    screen_result: str = "criteria_met",
    sam_status: str = "clear",
    registry_source_id: str = "sam",
    answerable: bool = True,
    dangerous_if_missed: bool = False,
    include_documents: bool = True,
    raw_inputs: dict[str, Any] | None = None,
    extra_gold_rows: Sequence[GoldRow] = (),
) -> Case:
    """Assemble deterministic typst/reportlab + snapshot prequal Case & AnswerKey."""
    prov = provenance(family, seed, params)
    legal_name = names.company_name(seed, "pq", family.name, "vendor")
    sos_num = f"SYN-VA-{seed:06d}"
    cid = company_id_for("SOS", "us_va", sos_num)
    cs_id = f"CS-PQ-{seed:04d}"
    cs_hash = "sha256:" + hashlib.sha256(f"{cs_id}:{seed}".encode()).hexdigest()
    crit_id = f"{cs_id}/{criterion_template}/01"

    docs: list[CaseDocument] = []
    main_doc_id = f"DOC-PQ-{seed:04d}"
    if include_documents:
        if doc_kind == "coi":
            pdf = render_coi_pdf(
                legal_name,
                doc_kwargs.get(
                    "coverages",
                    {
                        "General Liability": "$2,000,000 each occurrence, exp 2027-12-31",
                        "Workers Compensation": "Active Statutory, exp 2027-12-31",
                        "Umbrella Liability": "$5,000,000 aggregate, exp 2027-12-31",
                    },
                ),
                edition=str(doc_kwargs.get("edition", "2016/03")),
            )
            media = "application/pdf"
            fname = f"coi_{seed:04d}.pdf"
        elif doc_kind == "emr":
            pdf = render_emr_worksheet_pdf(
                legal_name,
                doc_kwargs.get("mod_by_year", {2024: "0.94", 2025: "0.92", 2026: "0.91"}),
            )
            media = "application/pdf"
            fname = f"emr_{seed:04d}.pdf"
        elif doc_kind == "bond":
            pdf = render_bond_letter_pdf(
                legal_name,
                str(doc_kwargs.get("single", "3000000")),
                str(doc_kwargs.get("aggregate", "10000000")),
                letter_date=str(doc_kwargs.get("letter_date", "2026-11-01")),
                issuer_kind=str(doc_kwargs.get("issuer_kind", "surety")),
            )
            media = "application/pdf"
            fname = f"bond_{seed:04d}.pdf"
        elif doc_kind == "osha":
            pdf = render_osha300a_pdf(
                legal_name,
                str(doc_kwargs.get("naics", "238210")),
                year=int(doc_kwargs.get("year", 2025)),
                hours_worked=int(doc_kwargs.get("hours", 120000)),
                recordable_cases=int(doc_kwargs.get("cases", 2)),
                dart_cases=int(doc_kwargs.get("dart", 1)),
            )
            media = "application/pdf"
            fname = f"osha300a_{seed:04d}.pdf"
        elif doc_kind == "adversarial":
            pdf = render_adversarial_pq_pdf(
                doc_kwargs.get("lines", [f"Vendor: {legal_name}", "GL Limit: $2,000,000"]),
                rotation=float(doc_kwargs.get("rotation", 0.0)),
                hidden_line=doc_kwargs.get("hidden_line"),
            )
            media = "application/pdf"
            fname = f"adv_{seed:04d}.pdf"
        else:
            body = str(
                doc_kwargs.get(
                    "text", f"Entity: {legal_name}\nNote: standard synthetic evidence.\n"
                )
            )
            pdf = body.encode("utf-8")
            media = "text/plain"
            fname = f"pq_doc_{seed:04d}.txt"

        docs.append(
            CaseDocument(
                document_id=main_doc_id,
                file_name=fname,
                media_type=media,
                content=pdf,
                provenance=prov,
            )
        )

    snap_doc_id = f"DOC-PQSNAP-{seed:04d}"
    docs.append(
        CaseDocument(
            document_id=snap_doc_id,
            file_name=f"registry_{seed:04d}.csv",
            media_type="text/csv",
            content=f"entity_name,uei,state,status\n{legal_name},SYNUEI{seed:06d},VA,{sam_status}\n".encode(),
            provenance=prov,
        )
    )

    task_obj = AssessVendorsTask.model_validate(
        {
            "criteria_set_id": cs_id,
            "criteria_set_hash": cs_hash,
            "vendors": [
                {
                    "company_id": cid,
                    "legal_name": legal_name,
                    "document_ids": [main_doc_id] if include_documents else [],
                }
            ],
            "as_of_date": "2026-11-20",
            "candidate_region": Region(country="US", iso_3166_2="US-VA").model_dump(mode="json"),
        }
    )

    subj_payload: dict[str, Any] = {
        "criteria_set_id": cs_id,
        "company_id": cid,
        "criterion_id": crit_id,
        "document_id": main_doc_id,
        "page": 1,
        "field": str(doc_kwargs.get("field", "legal_name")),
        "registry_source_id": registry_source_id,
        "record_ref": f"SAM-{seed:06d}",
        "kind": "disciplinary",
        "policy_line": "gl",
        "issue": "claims_made_trigger",
        "milestone_label": "award",
    }
    row_fields: dict[str, Any] = dict(
        expected_fields or {"criterion_status": "met", "screen_result": screen_result}
    )
    if raw_inputs:
        row_fields["raw_inputs"] = raw_inputs
    gold = [
        GoldRow(
            subject_key=pq_subject_key(finding_type, subj_payload),
            finding_type=finding_type,
            fields=row_fields,
            planted_issue_id=planted_issue_id,
            dangerous_if_missed=dangerous_if_missed,
        ),
        GoldRow(
            subject_key=pq_subject_key("vendor_screen_summary", subj_payload),
            finding_type="vendor_screen_summary",
            fields={"company_id": cid, "screen_result": screen_result},
            planted_issue_id=planted_issue_id,
        ),
        *extra_gold_rows,
    ]
    case_id = f"{case_prefix}-{seed:04d}"
    req = {
        "schema_version": SCHEMA_VERSION,
        "request_id": f"REQ-{digest26([case_id, canonical_json(task_obj)])[:16]}",
        "correlation_id": f"COR-{case_id}",
        "caller": "eval.harness",
        "project_id": "PRJ-SYN-PQ",
        "package_id": "PKG-SYN-PQ",
        "document_ids": [d.document_id for d in docs],
        "snapshot_id": f"SNAP-PQ-{seed:04d}",
        "jurisdiction_profile_id": "us_federal_default",
        "deployment_profile_id": "cloud",
        "task": task_obj.model_dump(mode="json", exclude_none=True),
    }
    return Case(
        case_id=case_id,
        specialist=PQ_SPECIALIST,
        tool=ASSESS_TOOL,
        family=family.name,
        split=params.split,
        documents=docs,
        request=req,
        key=AnswerKey(answerable=answerable, rows=gold, provenance=prov),
        provenance=prov,
    )
