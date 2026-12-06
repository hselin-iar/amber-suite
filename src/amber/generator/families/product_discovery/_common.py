"""Shared builder for product_discovery synthetic cases & answer keys (DOC3-PD §P.10)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from amber.core.contract.base import SCHEMA_VERSION, SpecialistId
from amber.core.contract.ids import canonical_json, digest26, subject_key
from amber.core.contract.shared_types import EquipmentClass, Region
from amber.core.contract.tasks.product_discovery import (
    SUBJECT_FAMILY,
    FindAlternativesTask,
    PdFindingType,
    Reason,
    SpecRef,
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
from amber.generator.render.product_discovery import (
    CutSheetLayout,
    render_adversarial_pdf,
    render_cutsheet_pdf,
    render_warc_page,
)
from amber.generator.seed import rng

__all__ = [
    "FIND_TOOL",
    "PD_SPECIALIST",
    "build_pd_case",
    "pd_subject_key",
]

PD_SPECIALIST: SpecialistId = "product_discovery"
FIND_TOOL = "product_discovery.find_alternatives"
_CLASSES: tuple[EquipmentClass, ...] = (
    "generator_diesel",
    "ups_static",
    "switchgear_lv",
    "chiller",
    "crah",
)
_PD_SUBJECT_FIELDS: dict[PdFindingType, tuple[str, ...]] = {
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


def pd_subject_ids_for(type_: PdFindingType, payload: Mapping[str, object]) -> dict[str, object]:
    """Build ordered `subject_ids` matching product_discovery's contract table."""
    result = {key: payload.get(key) or "-" for key in _PD_SUBJECT_FIELDS[type_]}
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


def pd_subject_key(finding_type: PdFindingType, payload: Mapping[str, object]) -> str:
    """Compute outcome-free `SK-<26>` for product_discovery answer keys."""
    return subject_key(SUBJECT_FAMILY[finding_type], pd_subject_ids_for(finding_type, payload))


def build_pd_case(
    family: Family,
    seed: int,
    params: FamilyParams,
    *,
    case_prefix: str,
    planted_issue_id: str | None,
    finding_type: PdFindingType = "matrix_cell",
    expected_fields: dict[str, Any] | None = None,
    layout: CutSheetLayout = "spec_sheet",
    specs: Mapping[str, str] | None = None,
    revision: str = "Rev A (2026-10-01)",
    note: str | None = None,
    spec_text: str = "Section 26 32 13: Basis of design equipment specification.",
    hidden_text: str | None = None,
    off_page_text: str | None = None,
    include_warc: bool = True,
    snapshot_present: bool = True,
    answerable: bool = True,
    dangerous_if_missed: bool = False,
    reason: Reason = "LATE",
    extra_gold_rows: Sequence[GoldRow] = (),
) -> Case:
    """Assemble deterministic Typst/ReportLab + WARC product_discovery `Case`."""
    r = rng(seed, "product_discovery", family.name)
    eq_class: EquipmentClass = r.choice(_CLASSES)
    prov = provenance(family, seed, params)
    maker = names.company_name(seed, "pd", family.name, "maker")
    model = names.model_number(seed, "pd", family.name, "model")
    item_id = f"ITM-PD-{seed:04d}"
    req_set_id = f"RS-PD-{seed:04d}"
    req_id = f"REQ-PD-{seed:04d}-1"
    product_id = f"PRD-{digest26([maker, model, eq_class])[:12]}"
    spec_doc_id = f"DOC-PDS-{seed:04d}"
    cat_doc_id = f"DOC-PDC-{seed:04d}"
    warc_doc_id = f"DOC-PDW-{seed:04d}"
    source_id = "SYN-CATALOG"
    default_specs = {"Rating": "500 kVA", "Enclosure": "NEMA 3R", "Voltage": "480 V"}
    used_specs = dict(specs or default_specs)

    docs: list[CaseDocument] = [
        CaseDocument(
            document_id=spec_doc_id,
            file_name=f"spec_{seed:04d}.txt",
            media_type="text/plain",
            content=spec_text.encode("utf-8"),
            provenance=prov,
        )
    ]
    doc_ids = [spec_doc_id]

    if hidden_text or off_page_text:
        pdf_bytes = render_adversarial_pdf(
            [f"{maker} — {model}", *(f"{k}: {v}" for k, v in sorted(used_specs.items()))],
            hidden_text=hidden_text,
            off_page_text=off_page_text,
        )
    else:
        pdf_bytes = render_cutsheet_pdf(
            layout, maker, model, used_specs, revision=revision, note=note
        )
    docs.append(
        CaseDocument(
            document_id=cat_doc_id,
            file_name=f"cutsheet_{seed:04d}.pdf",
            media_type="application/pdf",
            content=pdf_bytes,
            provenance=prov,
        )
    )
    doc_ids.append(cat_doc_id)

    if include_warc:
        url = f"syn://makers.example/{eq_class}/{seed}"
        html = (
            f"<html><body><h1>{maker} {model}</h1>"
            + "".join(f"<p>{k}: {v}</p>" for k, v in sorted(used_specs.items()))
            + "</body></html>\n"
        )
        docs.append(
            CaseDocument(
                document_id=warc_doc_id,
                file_name=f"maker_{seed:04d}.warc",
                media_type="application/warc",
                content=render_warc_page(url, html),
                provenance=prov,
            )
        )
        doc_ids.append(warc_doc_id)

    task_obj = FindAlternativesTask.model_validate(
        {
            "item_id": item_id,
            "equipment_class": eq_class,
            "reason": reason,
            "requirement_set_id": req_set_id,
            "spec_ref": SpecRef(section="26 32 13", document_id=spec_doc_id).model_dump(
                mode="json"
            ),
            "constraints": {
                "needed_by_date": date(2027, 8, 1).isoformat(),
                "destination_region": Region(country="US", iso_3166_2="US-VA").model_dump(
                    mode="json"
                ),
                "quantity": 1,
            },
            "requested_followups": ["LEAD_TIME"],
        }
    )

    subj_payload: dict[str, Any] = {
        "requirement_id": req_id,
        "item_id": item_id,
        "document_id": spec_doc_id if finding_type == "substitution_clause" else cat_doc_id,
        "product_id": product_id,
        "requirement_set_id": req_set_id,
        "source_id": source_id,
        "product_id_a": product_id,
        "product_id_b": f"{product_id}-ALT",
    }
    gold = [
        GoldRow(
            subject_key=pd_subject_key(finding_type, subj_payload),
            finding_type=f"product_discovery.{finding_type}",
            fields=dict(expected_fields or {"status": "MET_BY_EVIDENCE", "product_id": product_id}),
            planted_issue_id=planted_issue_id,
            dangerous_if_missed=dangerous_if_missed,
        ),
        *extra_gold_rows,
    ]
    case_id = f"{case_prefix}-{seed:04d}"
    req = {
        "schema_version": SCHEMA_VERSION,
        "request_id": f"REQ-{digest26([case_id, canonical_json(task_obj)])[:16]}",
        "correlation_id": f"COR-{case_id}",
        "caller": "eval.harness",
        "project_id": "PRJ-SYN-PD",
        "package_id": "PKG-SYN-PD",
        "document_ids": doc_ids,
        "snapshot_id": f"SNAP-PD-{seed:04d}" if snapshot_present else None,
        "jurisdiction_profile_id": "us_federal_default",
        "deployment_profile_id": "cloud",
        "task": task_obj.model_dump(mode="json", exclude_none=True),
    }
    return Case(
        case_id=case_id,
        specialist=PD_SPECIALIST,
        tool=FIND_TOOL,
        family=family.name,
        split=params.split,
        documents=docs,
        request=req,
        key=AnswerKey(answerable=answerable, rows=gold, provenance=prov),
        provenance=prov,
    )
