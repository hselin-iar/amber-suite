"""Schedule Risk family: procurement delivery risk assessment with upstream findings."""

from __future__ import annotations

from datetime import date, datetime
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
from amber.generator.families.schedule_risk.compliance_fixtures import make_compliance_fixture
from amber.generator.families.schedule_risk.lead_time_fixtures import make_lead_time_fixture
from amber.generator.families.schedule_risk.mutators import build_dc_schedule, serialize_schedule
from amber.generator.families.schedule_risk.reference import verify_schedule_bytes
from amber.generator.names import product_name
from amber.generator.seed import rng

__all__ = ["FAMILY", "ProcurementAssessParams", "ScheduleProcurementAssessFamily"]

_DATA_DATE = datetime(2026, 11, 18, 8, 0)
_AS_OF = date(2026, 11, 18)


class ProcurementAssessParams(FamilyParams):
    clean_rate_pct: int = 35


class ScheduleProcurementAssessFamily:
    name: str = "schedule_risk.procurement_assess"
    version: str = "1"
    specialist: SpecialistId = "schedule_delivery_risk"
    params_model: type[FamilyParams] = ProcurementAssessParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = ProcurementAssessParams.model_validate(params.model_dump())
        r = rng(seed, self.name)
        is_clean = r.randrange(100) < p.clean_rate_pct
        scenario = (
            "clean_linked"
            if is_clean
            else r.choice(("tight_lead_time", "unlinked_item", "blocking_submittal"))
        )
        fmt = "MSPDI" if seed % 2 == 0 else "XER"
        prov = provenance(self, seed, p)
        case_id = f"SR-PA-{p.split}-{seed:04d}"
        sched_doc_id = f"DOC-SR-PA-{seed:04d}"
        item_id = f"ITM-GEN-{seed:04d}"
        lt_res_id = f"RES-LT-{seed:04d}"
        comp_res_id = f"RES-SC-{seed:04d}"

        sched = build_dc_schedule(
            project_id=200 + seed,
            project_code=f"PA-{seed:04d}",
            project_name=f"{product_name(seed, 'pa')} Equipment Package",
            data_date=_DATA_DATE,
            set_start_offset_days=90 if scenario == "clean_linked" else 65,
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

        # Activity refs are numeric UIDs in MSPDI and string codes in XER.
        del_ref = "103" if fmt == "MSPDI" else "DEL-GEN-01"
        set_ref = "104" if fmt == "MSPDI" else "SET-GEN-01"
        fin_ref = "105" if fmt == "MSPDI" else "FINISH"

        p50_days = 40 if scenario == "clean_linked" else 95
        p80_days = 50 if scenario == "clean_linked" else 120
        upstream_fixtures = [
            make_lead_time_fixture(
                result_id=lt_res_id,
                item_id=item_id,
                p10_days=p50_days - 10,
                p50_days=p50_days,
                p80_days=p80_days,
                as_of=_AS_OF,
                valid_until=date(2027, 1, 15),
            ),
            make_compliance_fixture(
                result_id=comp_res_id,
                item_id=item_id,
                submittal_id=f"SUB-{seed:04d}",
                open_blocking=1 if scenario == "blocking_submittal" else 0,
            ),
        ]

        item_spec: dict[str, Any] = {
            "item_id": item_id,
            "description": f"{product_name(seed, 'pa')} Generator Set",
            "spec_section": "26 32 15",
            "equipment_class": "generator_diesel",
            "quantity": 1,
            "ship_to_region": {"country": "US", "iso_3166_2": "US-TX"},
            "long_lead": True,
            "activity_refs": [] if scenario == "unlinked_item" else [del_ref, set_ref],
            "submittal_id": f"SUB-{seed:04d}",
            "lead_time_result_id": lt_res_id,
            "compliance_result_id": comp_res_id,
            "actual_dates": [
                {
                    "event": "PO_PLACED",
                    "date": _AS_OF.isoformat(),
                    "evidence_id": f"EV-SR-PA-PO-{seed:04d}",
                }
            ],
        }

        rows: list[GoldRow] = [
            GoldRow(
                subject_key=subject_key(
                    SUBJECT_FAMILY["schedule_health"],
                    {"schedule_document_id": sched_doc_id},
                ),
                finding_type="schedule_health",
                severity="info",
                fields={},
            )
        ]
        if scenario == "unlinked_item":
            rows.append(
                GoldRow(
                    subject_key=subject_key(
                        SUBJECT_FAMILY["item_unlinked"],
                        {"item_id": item_id, "chain_stage": "DELIVER"},
                    ),
                    finding_type="item_unlinked",
                    severity="review",
                    fields={"item_id": item_id},
                    planted_issue_id="PI-SR-UNLINKED",
                    dangerous_if_missed=True,
                )
            )
        else:
            rows.append(
                GoldRow(
                    subject_key=subject_key(
                        SUBJECT_FAMILY["delivery_risk_class"],
                        {"item_id": item_id},
                    ),
                    finding_type="delivery_risk_class",
                    severity="info" if scenario == "clean_linked" else "review",
                    fields={"item_id": item_id},
                    planted_issue_id=(
                        None if scenario == "clean_linked" else f"PI-SR-{scenario.upper()}"
                    ),
                    dangerous_if_missed=(scenario != "clean_linked"),
                )
            )

        task: dict[str, Any] = {
            "schedule_document_id": sched_doc_id,
            "project_finish_activity_ref": fin_ref,
            "items": [item_spec],
            "upstream_fixtures": upstream_fixtures,
        }
        return Case(
            case_id=case_id,
            specialist="schedule_delivery_risk",
            tool="schedule_risk.assess_delivery_risk",
            family=self.name,
            split=p.split,
            documents=[doc],
            request={"document_ids": [sched_doc_id], "task": task},
            key=AnswerKey(rows=rows, provenance=prov),
            provenance=prov,
        )


FAMILY = ScheduleProcurementAssessFamily()
register_family(FAMILY)
