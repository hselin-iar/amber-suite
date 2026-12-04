"""Schedule Risk family: multi-bidder delivery scenario comparisons (`run_delivery_scenarios`)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from amber.core.contract.base import SpecialistId
from amber.core.contract.ids import subject_key
from amber.core.contract.tasks.schedule_risk import SUBJECT_FAMILY
from amber.generator.case import (
    AnswerKey,
    Case,
    CaseDocument,
    FamilyParams,
    GoldRow,
    provenance,
)
from amber.generator.families import register_family
from amber.generator.families.schedule_risk.mutators import build_dc_schedule, serialize_schedule
from amber.generator.families.schedule_risk.reference import verify_schedule_bytes
from amber.generator.names import product_name

__all__ = ["FAMILY", "BidScenariosParams", "ScheduleBidScenariosFamily"]

_DATA_DATE = datetime(2026, 11, 18, 8, 0)


class BidScenariosParams(FamilyParams):
    clean_rate_pct: int = 40


class ScheduleBidScenariosFamily:
    name: str = "schedule_risk.scenarios"
    version: str = "1"
    specialist: SpecialistId = "schedule_delivery_risk"
    params_model: type[FamilyParams] = BidScenariosParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = BidScenariosParams.model_validate(params.model_dump())
        fmt = "MSPDI" if seed % 2 == 0 else "XER"
        prov = provenance(self, seed, p)
        case_id = f"SR-SCEN-{p.split}-{seed:04d}"
        sched_doc_id = f"DOC-SR-SCEN-{seed:04d}"
        item_id = f"ITM-GEN-{seed:04d}"

        sched = build_dc_schedule(
            project_id=300 + seed,
            project_code=f"SC-{seed:04d}",
            project_name=f"{product_name(seed, 'scen')} Scenario Build",
            data_date=_DATA_DATE,
            set_start_offset_days=90,
        )
        fname, mtype, content = serialize_schedule(sched, fmt)
        doc = CaseDocument(
            document_id=sched_doc_id,
            file_name=f"{sched_doc_id}_{fname}",
            media_type=mtype,
            content=content,
            provenance=prov,
        )
        agreement = verify_schedule_bytes(
            content,
            file_name=doc.file_name,
            document_id=doc.document_id,
            document_version_hash=doc.sha256,
        )
        if not agreement.agreed:
            raise ValueError(
                f"{case_id} failed reference CPM agreement: {agreement.reason} "
                f"(delta={agreement.finish_delta_days} wd)"
            )

        del_ref = "103" if fmt == "MSPDI" else "DEL-GEN-01"
        set_ref = "104" if fmt == "MSPDI" else "SET-GEN-01"
        fin_ref = "105" if fmt == "MSPDI" else "FINISH"

        scenarios = [
            {
                "scenario_label": "BID_A",
                "item_id": item_id,
                "delivery_weeks_low": str(Decimal("8")),
                "delivery_weeks_high": str(Decimal("10")),
                "delivery_clock_start": "PO_PLACED",
                "delivery_clock_phrase": "ARO",
                "delivery_evidence_id": f"EV-BIDA-{seed:04d}",
                "award_by_date": "2026-11-25",
            },
            {
                "scenario_label": "BID_B",
                "item_id": item_id,
                "delivery_weeks_low": str(Decimal("12")),
                "delivery_weeks_high": str(Decimal("16")),
                "delivery_clock_start": "SUBMITTAL_APPROVED",
                "delivery_clock_phrase": "after_approved_drawings",
                "delivery_evidence_id": f"EV-BIDB-{seed:04d}",
                "award_by_date": "2026-11-25",
            },
        ]
        rows = [
            GoldRow(
                subject_key=subject_key(
                    SUBJECT_FAMILY["scenario_result"],
                    {
                        "scenario_label": "BID_A",
                        "item_id": item_id,
                        "clock_start_used": "PO_PLACED",
                    },
                ),
                finding_type="scenario_result",
                severity="info",
                fields={"scenario_label": "BID_A", "clock_start_used": "PO_PLACED"},
            ),
            GoldRow(
                subject_key=subject_key(
                    SUBJECT_FAMILY["scenario_result"],
                    {
                        "scenario_label": "BID_B",
                        "item_id": item_id,
                        "clock_start_used": "SUBMITTAL_APPROVED",
                    },
                ),
                finding_type="scenario_result",
                severity="review",
                fields={"scenario_label": "BID_B", "clock_start_used": "SUBMITTAL_APPROVED"},
                planted_issue_id="PI-SR-CLOCK",
            ),
        ]
        task: dict[str, Any] = {
            "schedule_document_id": sched_doc_id,
            "project_finish_activity_ref": fin_ref,
            "items": [
                {
                    "item_id": item_id,
                    "description": f"{product_name(seed, 'scen')} Genset",
                    "spec_section": "26 32 15",
                    "equipment_class": "generator_diesel",
                    "quantity": 1,
                    "ship_to_region": {"country": "US", "iso_3166_2": "US-TX"},
                    "long_lead": True,
                    "activity_refs": [del_ref, set_ref],
                }
            ],
            "scenarios": scenarios,
        }
        return Case(
            case_id=case_id,
            specialist="schedule_delivery_risk",
            tool="schedule_risk.run_delivery_scenarios",
            family=self.name,
            split=p.split,
            documents=[doc],
            request={"document_ids": [sched_doc_id], "task": task},
            key=AnswerKey(rows=rows, provenance=prov),
            provenance=prov,
        )


FAMILY = ScheduleBidScenariosFamily()
register_family(FAMILY)
