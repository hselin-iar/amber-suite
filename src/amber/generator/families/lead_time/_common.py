"""Shared Case builder for lead_time generator families (DOC3-LT §P.10)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any

from amber.core.contract.base import SCHEMA_VERSION, SpecialistId
from amber.core.contract.ids import canonical_json, digest26, subject_key
from amber.core.contract.shared_types import EquipmentClass, Region
from amber.core.contract.tasks.lead_time import (
    SUBJECT_FAMILY,
    EstimateLeadTimeTask,
    LeadTimeFindingType,
    MilestonePair,
    subject_ids_for,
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
from amber.generator.families.lead_time.market_world import sample_market_world
from amber.generator.families.lead_time.pages import PageVariant, build_snapshot_page
from amber.generator.families.lead_time.quotes import QuoteFormat, render_quote
from amber.generator.seed import rng

__all__ = [
    "DEFAULT_PAIR",
    "ESTIMATE_TOOL",
    "LEAD_SPECIALIST",
    "build_lt_case",
    "lt_subject_key",
]

LEAD_SPECIALIST: SpecialistId = "lead_time_prediction"
ESTIMATE_TOOL = "lead_time.estimate_lead_time"
DEFAULT_PAIR = MilestonePair(
    start_event="PO_PLACED", end_event="DELIVERED_TO_SITE", calendar="CALENDAR_DAYS"
)
_CLASSES: tuple[EquipmentClass, ...] = (
    "generator_diesel",
    "ups_static",
    "switchgear_lv",
    "switchgear_mv",
    "switchboard",
    "ats",
    "chiller",
    "crah",
    "transformer_dry",
)
_CLASS_CSI: dict[str, str] = {
    "generator_diesel": "26 32 13",
    "ups_static": "26 33 53",
    "switchgear_lv": "26 24 13",
    "switchgear_mv": "26 13 13",
    "switchboard": "26 24 13",
    "ats": "26 36 23",
    "chiller": "23 64 00",
    "crah": "23 81 23",
    "transformer_dry": "26 22 13",
}


def lt_subject_key(
    finding_type: LeadTimeFindingType,
    payload: dict[str, Any],
    pair: MilestonePair | None = DEFAULT_PAIR,
) -> str:
    """Compute outcome-free `SK-<26>` matching lead_time's contract table."""
    return subject_key(
        SUBJECT_FAMILY[finding_type],
        {"ids": subject_ids_for(finding_type, payload, pair)},
    )


def build_lt_case(
    family: Family,
    seed: int,
    params: FamilyParams,
    *,
    case_prefix: str,
    planted_issue_id: str | None,
    quote_format: QuoteFormat = "typst_pdf",
    page_variant: PageVariant = "clean",
    lead_phrase: str | None = None,
    quote_date: str = "2026-11-01",
    valid_until: str = "2027-02-01",
    needed_by_delta_days: int = 240,
    extra_lines: Sequence[str] = (),
    second_quote_phrase: str | None = None,
    include_quote: bool = True,
    include_snapshot: bool = True,
    extra_gold_rows: Sequence[GoldRow] = (),
    override_gold_rows: Sequence[GoldRow] | None = None,
    answerable: bool = True,
    mode: str = "OFFLINE_SNAPSHOT",
) -> Case:
    """Construct a complete, byte-stable lead-time `Case` + outcome-free `AnswerKey`."""
    r = rng(seed, "lead_time", family.name)
    eq_class: EquipmentClass = r.choice(_CLASSES)
    world = sample_market_world(seed, eq_class, thin=(planted_issue_id == "LT-PI-THIN-CLASS"))
    prov = provenance(family, seed, params)
    vendor = names.company_name(seed, "lead_time", family.name, "vendor")
    item_id = f"ITM-{digest26([family.name, seed])[:8]}"
    quote_id = f"Q-{digest26([family.name, seed, 'quote'])[:8]}"
    class_key = f"{eq_class}:standard:domestic:factory_standard"

    base_date = date(2026, 11, 20)
    needed_by = base_date + timedelta(days=needed_by_delta_days)
    phrase = lead_phrase or f"{max(4, round(world.realized_days / 7))} weeks ARO"

    docs: list[CaseDocument] = []
    doc_ids: list[str] = []
    quote_refs: list[dict[str, Any]] = []

    if include_quote:
        q_doc_id = f"DOC-LTQ-{seed:04d}"
        fname, media, raw = render_quote(
            quote_format,
            quote_id=quote_id,
            vendor=vendor,
            equipment_label=eq_class.replace("_", " "),
            lead_phrase=phrase,
            quote_date=quote_date,
            valid_until=valid_until,
            lines=extra_lines,
        )
        docs.append(
            CaseDocument(
                document_id=q_doc_id,
                file_name=fname,
                media_type=media,
                content=raw,
                provenance=prov,
            )
        )
        doc_ids.append(q_doc_id)
        quote_refs.append({"document_id": q_doc_id})

    if second_quote_phrase is not None:
        q2_id = f"{quote_id}-B"
        q2_doc_id = f"DOC-LTQ2-{seed:04d}"
        fname2, media2, raw2 = render_quote(
            quote_format,
            quote_id=q2_id,
            vendor=vendor,
            equipment_label=eq_class.replace("_", " "),
            lead_phrase=second_quote_phrase,
            quote_date="2026-11-18",
            valid_until=valid_until,
        )
        docs.append(
            CaseDocument(
                document_id=q2_doc_id,
                file_name=fname2,
                media_type=media2,
                content=raw2,
                provenance=prov,
            )
        )
        doc_ids.append(q2_doc_id)
        quote_refs.append({"document_id": q2_doc_id})

    if include_snapshot:
        page_doc_id = f"DOC-LTP-{seed:04d}"
        _url, pmedia, pbytes = build_snapshot_page(
            class_key=class_key,
            maker=vendor,
            weeks_text=f"{max(4, round(world.analyst_days / 7))} weeks ARO",
            published_date="2026-10-15",
            variant=page_variant,
        )
        ext = "html" if pmedia == "text/html" else "warc"
        docs.append(
            CaseDocument(
                document_id=page_doc_id,
                file_name=f"market_{seed:04d}.{ext}",
                media_type=pmedia,
                content=pbytes,
                provenance=prov,
            )
        )
        doc_ids.append(page_doc_id)

    task_obj = EstimateLeadTimeTask.model_validate(
        {
            "items": [
                {
                    "item_id": item_id,
                    "equipment_class": eq_class,
                    "quantity": 1,
                    "spec_section": _CLASS_CSI.get(eq_class, "26 32 13"),
                    "quote_refs": quote_refs,
                }
            ],
            "accept_default_milestones": planted_issue_id != "LT-PI-NO-PAIR",
            "needed_by_date": needed_by.isoformat(),
            "ship_to_region": Region(country="US", iso_3166_2="US-VA").model_dump(mode="json"),
        }
    )

    if override_gold_rows is not None:
        rows = list(override_gold_rows)
    else:
        rows = [
            GoldRow(
                subject_key=lt_subject_key("lead_time_estimate", {"item_id": item_id}),
                finding_type="lead_time.lead_time_estimate",
                severity="info",
                fields={
                    "item_id": item_id,
                    "equipment_class": eq_class,
                    "true_median_days": world.true_median_days,
                    "true_p80_days": world.true_p80_days,
                    "baseline_b0_days": world.baseline_b0_days,
                },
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
        "project_id": "PRJ-SYN-LT",
        "package_id": "PKG-SYN-LT",
        "document_ids": doc_ids,
        "snapshot_id": f"SNAP-LT-{seed:04d}" if include_snapshot else None,
        "jurisdiction_profile_id": "us_federal_default",
        "deployment_profile_id": "cloud",
        "task": task_obj.model_dump(mode="json", exclude_none=True),
    }
    return Case(
        case_id=case_id,
        specialist=LEAD_SPECIALIST,
        tool=ESTIMATE_TOOL,
        family=family.name,
        split=params.split,
        documents=docs,
        request=req,
        key=AnswerKey(answerable=answerable, rows=rows, provenance=prov),
        provenance=prov,
    )
