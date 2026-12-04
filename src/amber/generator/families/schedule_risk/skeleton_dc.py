"""Schedule Risk family: data-center skeleton schedule DCMA health checks (XER / MSPDI)."""

from __future__ import annotations

from datetime import datetime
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
from amber.generator.families.schedule_risk.mutators import (
    add_must_finish_constraint_mspdi,
    build_dc_schedule,
    serialize_schedule,
)
from amber.generator.families.schedule_risk.reference import verify_schedule_bytes
from amber.generator.names import product_name
from amber.generator.seed import rng

__all__ = ["FAMILY", "DcHealthParams", "ScheduleDcHealthFamily"]

_DATA_DATE = datetime(2026, 11, 18, 8, 0)


class DcHealthParams(FamilyParams):
    clean_rate_pct: int = 35


class ScheduleDcHealthFamily:
    name: str = "schedule_risk.dc_health"
    version: str = "1"
    specialist: SpecialistId = "schedule_delivery_risk"
    params_model: type[FamilyParams] = DcHealthParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = DcHealthParams.model_validate(params.model_dump())
        r = rng(seed, self.name)
        is_clean = r.randrange(100) < p.clean_rate_pct
        scenario = (
            "clean" if is_clean else r.choice(("open_end", "negative_lag", "hard_constraint"))
        )
        fmt = "MSPDI" if (scenario == "hard_constraint" or seed % 2 == 0) else "XER"
        prov = provenance(self, seed, p)
        case_id = f"SR-DC-{p.split}-{seed:04d}"
        sched_doc_id = f"DOC-SR-DC-{seed:04d}"

        sched = build_dc_schedule(
            project_id=100 + seed,
            project_code=f"DC-{seed:04d}",
            project_name=f"{product_name(seed, 'dc')} Facility Build",
            data_date=_DATA_DATE,
            with_open_end=(scenario == "open_end"),
            with_negative_lag=(scenario == "negative_lag"),
        )
        fname, mtype, content = serialize_schedule(sched, fmt)
        if scenario == "hard_constraint":
            content = add_must_finish_constraint_mspdi(content, "2027-02-15")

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
        rows: list[GoldRow] = [
            GoldRow(
                subject_key=subject_key(
                    SUBJECT_FAMILY["schedule_health"],
                    {"schedule_document_id": sched_doc_id},
                ),
                finding_type="schedule_health",
                severity="info" if scenario == "clean" else "review",
                fields={},
                planted_issue_id=None if scenario == "clean" else f"SR-{scenario.upper()}",
            )
        ]
        if scenario == "open_end":
            rows.append(
                GoldRow(
                    subject_key=subject_key(
                        SUBJECT_FAMILY["dcma_check"],
                        {"schedule_document_id": sched_doc_id, "check_id": "DCMA-01"},
                    ),
                    finding_type="dcma_check",
                    severity="review",
                    fields={"check_id": "DCMA-01", "flagged": True},
                    planted_issue_id="PI-SR-DCMA01",
                    dangerous_if_missed=True,
                )
            )
        elif scenario == "negative_lag":
            rows.append(
                GoldRow(
                    subject_key=subject_key(
                        SUBJECT_FAMILY["dcma_check"],
                        {"schedule_document_id": sched_doc_id, "check_id": "DCMA-02"},
                    ),
                    finding_type="dcma_check",
                    severity="review",
                    fields={"check_id": "DCMA-02", "flagged": True},
                    planted_issue_id="PI-SR-DCMA02",
                    dangerous_if_missed=True,
                )
            )

        task: dict[str, Any] = {
            "schedule_document_id": sched_doc_id,
            "project_finish_activity_ref": "105" if fmt == "MSPDI" else "FINISH",
        }
        return Case(
            case_id=case_id,
            specialist="schedule_delivery_risk",
            tool="schedule_risk.check_schedule_health",
            family=self.name,
            split=p.split,
            documents=[doc],
            request={"document_ids": [sched_doc_id], "task": task},
            key=AnswerKey(rows=rows, provenance=prov),
            provenance=prov,
        )


FAMILY = ScheduleDcHealthFamily()
register_family(FAMILY)
