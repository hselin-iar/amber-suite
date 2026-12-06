"""Shared region-world generator helpers for vendor_discovery (DOC3-VD §P.10)."""

from __future__ import annotations

import json
from base64 import b32encode
from collections.abc import Mapping, Sequence
from hashlib import sha256
from typing import Any

from amber.core.contract.base import SCHEMA_VERSION, SpecialistId
from amber.core.contract.ids import canonical_json, digest26, subject_key
from amber.core.contract.shared_types import Region
from amber.core.contract.tasks.vendor_discovery import (
    SUBJECT_FAMILY,
    FindVendorsTask,
    RecheckEntitiesTask,
    ResolveEntityTask,
    VdFindingType,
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
from amber.generator.render import Block, render_blocks
from amber.generator.seed import rng

__all__ = [
    "FIND_TOOL",
    "RECHECK_TOOL",
    "RESOLVE_TOOL",
    "VD_SPECIALIST",
    "build_vd_find_case",
    "build_vd_recheck_case",
    "build_vd_resolve_case",
    "compute_need_key",
    "vd_subject_key",
]

VD_SPECIALIST: SpecialistId = "vendor_discovery"
FIND_TOOL = "vendor_discovery.find_vendors"
RESOLVE_TOOL = "vendor_discovery.resolve_entity"
RECHECK_TOOL = "vendor_discovery.recheck_entities"

_VD_FIELDS: dict[str, tuple[str, ...]] = {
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


def compute_need_key(task: FindVendorsTask) -> str:
    """Compute canonical `NK-...` matching vendor_discovery's contract key rules."""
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


def vd_subject_key(
    finding_type: VdFindingType,
    payload: Mapping[str, Any],
    *,
    source_id: str | None = None,
) -> str:
    """Compute outcome-free `SK-<26>` matching vendor_discovery's SUBJECT_FAMILY."""
    if finding_type == "possible_duplicate":
        ids = sorted([str(payload["entity_id_a"]), str(payload["entity_id_b"])])
        return subject_key(
            SUBJECT_FAMILY[finding_type], {"entity_id_a": ids[0], "entity_id_b": ids[1]}
        )
    sids: dict[str, Any] = {field: payload.get(field) or "-" for field in _VD_FIELDS[finding_type]}
    if "url" in sids:
        raw_url = str(sids.pop("url"))
        if raw_url == "-":
            raw_url = str(payload.get("document_id") or "-")
        sids["url_hash"] = sha256(raw_url.encode()).hexdigest()[:12]
    if finding_type == "url_not_live" and source_id is not None:
        sids["source_id"] = source_id
    return subject_key(SUBJECT_FAMILY[finding_type], sids)


def _synth_world_docs(
    seed: int,
    prov: Any,
    *,
    primary_name: str,
    sos_num: str,
    status: str = "ACTIVE",
    include_licence: bool = True,
    extra_html: str = "",
    pdf_line: str | None = None,
) -> tuple[list[CaseDocument], str]:
    r = rng(seed, "vd", "world")
    distractor_names = [names.company_name(seed, "vd", "distract", str(i)) for i in range(6)]
    sam_rows = ["uei,legal_name,state,status", f"SYNUEI{seed:06d},{primary_name},VA,{status}"]
    for i, dn in enumerate(distractor_names):
        sam_rows.append(f"SYNUEI9{seed:03d}{i:02d},{dn},NC,ACTIVE")
    sam_doc = CaseDocument(
        document_id=f"DOC-VDSAM-{seed:04d}",
        file_name=f"sam_extract_{seed:04d}.csv",
        media_type="text/csv",
        content=("\n".join(sam_rows) + "\n").encode("utf-8"),
        provenance=prov,
    )
    gleif_doc = CaseDocument(
        document_id=f"DOC-VDGLEIF-{seed:04d}",
        file_name=f"gleif_{seed:04d}.json",
        media_type="application/json",
        content=(
            json.dumps(
                {
                    "records": [
                        {
                            "lei": f"549300SYN{seed:011d}",
                            "legal_name": primary_name,
                            "country": "US",
                        }
                    ]
                },
                indent=2,
            )
            + "\n"
        ).encode("utf-8"),
        provenance=prov,
    )
    overture_doc = CaseDocument(
        document_id=f"DOC-VDOV-{seed:04d}",
        file_name=f"overture_{seed:04d}.json",
        media_type="application/json",
        content=(
            json.dumps(
                {
                    "places": [
                        {
                            "name": primary_name,
                            "postal_code": "22201",
                            "lat": round(38.88 + r.uniform(-0.05, 0.05), 4),
                            "lon": round(-77.10 + r.uniform(-0.05, 0.05), 4),
                        }
                    ]
                },
                indent=2,
            )
            + "\n"
        ).encode("utf-8"),
        provenance=prov,
    )
    url = f"syn://directory.example/vd/{seed}"
    html_doc = CaseDocument(
        document_id=f"DOC-VDWEB-{seed:04d}",
        file_name=f"directory_{seed:04d}.html",
        media_type="text/html",
        content=(
            f"<html><body><h1>{primary_name}</h1>"
            f"<p>SOS: {sos_num} ({status})</p>{extra_html}</body></html>\n"
        ).encode(),
        provenance=prov,
    )
    docs = [sam_doc, gleif_doc, overture_doc, html_doc]
    if include_licence:
        docs.append(
            CaseDocument(
                document_id=f"DOC-VDLIC-{seed:04d}",
                file_name=f"state_lic_{seed:04d}.csv",
                media_type="text/csv",
                content=f"licence_no,entity_name,state,class\nLIC-{seed:06d},{primary_name},VA,ELE\n".encode(),
                provenance=prov,
            )
        )
    if pdf_line:
        docs.append(
            CaseDocument(
                document_id=f"DOC-VDPDF-{seed:04d}",
                file_name=f"locator_{seed:04d}.pdf",
                media_type="application/pdf",
                content=render_blocks([[Block(text=pdf_line, x=72, y=720, font_size=10)]]),
                provenance=prov,
            )
        )
    return docs, url


def build_vd_find_case(
    family: Family,
    seed: int,
    params: FamilyParams,
    *,
    case_prefix: str,
    planted_issue_id: str | None,
    finding_type: VdFindingType = "vendor_candidate",
    expected_fields: dict[str, Any] | None = None,
    status: str = "ACTIVE",
    include_licence: bool = True,
    extra_html: str = "",
    pdf_line: str | None = None,
    answerable: bool = True,
    dangerous_if_missed: bool = False,
    snapshot_present: bool = True,
    extra_gold_rows: Sequence[GoldRow] = (),
) -> Case:
    """Build deterministic `vendor_discovery.find_vendors` synthetic Case."""
    prov = provenance(family, seed, params)
    primary_name = names.company_name(seed, "vd", family.name, "primary")
    sos_num = f"SYN-VA-{seed:06d}"
    cid = company_id_for("SOS", "us_va", sos_num)
    lead_id = f"LD-{digest26([primary_name, seed])[:12]}"
    docs, url = _synth_world_docs(
        seed,
        prov,
        primary_name=primary_name,
        sos_num=sos_num,
        status=status,
        include_licence=include_licence,
        extra_html=extra_html,
        pdf_line=pdf_line,
    )
    task_obj = FindVendorsTask.model_validate(
        {
            "need": {
                "kind": "TRADE",
                "trade_code": "ELECTRICAL",
                "scope_summary": "Commercial electrical installation",
            },
            "region": {"anchor": Region(country="US", iso_3166_2="US-VA").model_dump(mode="json")},
            "roles": ["SUBCONTRACTOR", "INSTALLER"],
            "target_count": 10,
        }
    )
    nk = compute_need_key(task_obj)
    payload: dict[str, Any] = {
        "need_key": nk,
        "company_id": cid,
        "lead_id": lead_id,
        "source_id": "SYN-WEB",
        "url": url,
        "entity_id": cid,
        "entity_id_a": cid,
        "entity_id_b": f"{cid}-B",
        "subject_ref": cid,
        "registry_source_id": "sam",
    }
    gold = [
        GoldRow(
            subject_key=vd_subject_key(finding_type, payload, source_id="SYN-WEB"),
            finding_type=f"vendor_discovery.{finding_type}",
            fields=dict(expected_fields or {"company_id": cid, "legal_name": primary_name}),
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
        "project_id": "PRJ-SYN-VD",
        "package_id": "PKG-SYN-VD",
        "document_ids": [d.document_id for d in docs],
        "snapshot_id": f"SNAP-VD-{seed:04d}" if snapshot_present else None,
        "jurisdiction_profile_id": "us_federal_default",
        "deployment_profile_id": "cloud",
        "task": task_obj.model_dump(mode="json", exclude_none=True),
    }
    return Case(
        case_id=case_id,
        specialist=VD_SPECIALIST,
        tool=FIND_TOOL,
        family=family.name,
        split=params.split,
        documents=docs,
        request=req,
        key=AnswerKey(answerable=answerable, rows=gold, provenance=prov),
        provenance=prov,
    )


def build_vd_resolve_case(
    family: Family,
    seed: int,
    params: FamilyParams,
    *,
    case_prefix: str,
    planted_issue_id: str,
    stated_name: str,
    finding_type: VdFindingType,
    with_identifier: bool = True,
    expected_fields: dict[str, Any] | None = None,
) -> Case:
    """Build deterministic `vendor_discovery.resolve_entity` synthetic Case."""
    prov = provenance(family, seed, params)
    legal_name = names.company_name(seed, "vd", family.name, "legal")
    sos_num = f"SYN-VA-{seed:06d}"
    cid = company_id_for("SOS", "us_va", sos_num)
    rec_ref = f"REC-{digest26([legal_name, seed])[:10]}"
    docs, _ = _synth_world_docs(seed, prov, primary_name=legal_name, sos_num=sos_num)
    rec: dict[str, Any] = {
        "record_ref": rec_ref,
        "surface_name": stated_name,
        "source_ref": {"document_id": docs[-1].document_id, "locator": {"page": 1, "bbox": None}},
    }
    if with_identifier:
        rec["identifiers"] = [{"scheme": "SOS", "jurisdiction": "us_va", "value": sos_num}]
    task_obj = ResolveEntityTask.model_validate({"records": [rec]})
    gold = [
        GoldRow(
            subject_key=vd_subject_key(finding_type, {"record_ref": rec_ref}),
            finding_type=f"vendor_discovery.{finding_type}",
            fields=dict(expected_fields or {"record_ref": rec_ref, "company_id": cid}),
            planted_issue_id=planted_issue_id,
        )
    ]
    case_id = f"{case_prefix}-{seed:04d}"
    req = {
        "schema_version": SCHEMA_VERSION,
        "request_id": f"REQ-{digest26([case_id, canonical_json(task_obj)])[:16]}",
        "correlation_id": f"COR-{case_id}",
        "caller": "eval.harness",
        "project_id": "PRJ-SYN-VD",
        "package_id": "PKG-SYN-VD",
        "document_ids": [d.document_id for d in docs],
        "snapshot_id": f"SNAP-VD-{seed:04d}",
        "jurisdiction_profile_id": "us_federal_default",
        "deployment_profile_id": "cloud",
        "task": task_obj.model_dump(mode="json", exclude_none=True),
    }
    return Case(
        case_id=case_id,
        specialist=VD_SPECIALIST,
        tool=RESOLVE_TOOL,
        family=family.name,
        split=params.split,
        documents=docs,
        request=req,
        key=AnswerKey(answerable=True, rows=gold, provenance=prov),
        provenance=prov,
    )


def build_vd_recheck_case(
    family: Family,
    seed: int,
    params: FamilyParams,
    *,
    case_prefix: str,
    planted_issue_id: str,
    finding_type: VdFindingType,
    status: str = "INACTIVE",
    expected_fields: dict[str, Any] | None = None,
) -> Case:
    """Build deterministic `vendor_discovery.recheck_entities` synthetic Case."""
    prov = provenance(family, seed, params)
    legal_name = names.company_name(seed, "vd", family.name, "recheck")
    sos_num = f"SYN-VA-{seed:06d}"
    cid = company_id_for("SOS", "us_va", sos_num)
    docs, _ = _synth_world_docs(seed, prov, primary_name=legal_name, sos_num=sos_num, status=status)
    task_obj = RecheckEntitiesTask.model_validate(
        {"company_ids": [cid], "checks": ["STATUS", "REDIRECT"]}
    )
    payload: dict[str, Any] = {"company_id": cid, "old_company_id": cid}
    gold = [
        GoldRow(
            subject_key=vd_subject_key(finding_type, payload),
            finding_type=f"vendor_discovery.{finding_type}",
            fields=dict(expected_fields or {"company_id": cid}),
            planted_issue_id=planted_issue_id,
        )
    ]
    case_id = f"{case_prefix}-{seed:04d}"
    req = {
        "schema_version": SCHEMA_VERSION,
        "request_id": f"REQ-{digest26([case_id, canonical_json(task_obj)])[:16]}",
        "correlation_id": f"COR-{case_id}",
        "caller": "eval.harness",
        "project_id": "PRJ-SYN-VD",
        "package_id": "PKG-SYN-VD",
        "document_ids": [d.document_id for d in docs],
        "snapshot_id": f"SNAP-VD-{seed:04d}",
        "jurisdiction_profile_id": "us_federal_default",
        "deployment_profile_id": "cloud",
        "task": task_obj.model_dump(mode="json", exclude_none=True),
    }
    return Case(
        case_id=case_id,
        specialist=VD_SPECIALIST,
        tool=RECHECK_TOOL,
        family=family.name,
        split=params.split,
        documents=docs,
        request=req,
        key=AnswerKey(answerable=True, rows=gold, provenance=prov),
        provenance=prov,
    )
