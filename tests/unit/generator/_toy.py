"""A tiny family used only by these tests (the real toy family lives in families/toy/)."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import (
    AnswerKey,
    Case,
    CaseDocument,
    FamilyParams,
    GoldRow,
    provenance,
)
from amber.generator.names import company_name
from amber.generator.render import render_typst
from amber.generator.seed import rng

TEMPLATE = '= #sys.inputs.at("title")\nTotal: #sys.inputs.at("total")\n'


class TinyParams(FamilyParams):
    plant_issue: bool = True


class TinyFamily:
    name: str = "tiny_test"
    version: str = "1"
    specialist: SpecialistId = "bid_leveling"
    params_model: type[FamilyParams] = TinyParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        assert isinstance(params, TinyParams)
        prov = provenance(self, seed, params)
        bidder = company_name(seed, "bidder", snapshot_paths=[])
        total = rng(seed, "total").randint(1_000, 9_999)
        pdf = render_typst(TEMPLATE, inputs={"title": bidder, "total": str(total)})
        doc = CaseDocument(
            document_id="bid-1",
            file_name="bid.pdf",
            media_type="application/pdf",
            content=pdf,
            provenance=prov,
        )
        rows = [
            GoldRow(
                subject_key=f"bidder:{bidder}",
                finding_type="bid_leveling.total",
                fields={"total": total},
                planted_issue_id="TINY-01" if params.plant_issue else None,
            )
        ]
        return Case(
            case_id=f"{self.name}-{seed:04d}",
            specialist="bid_leveling",
            tool="level_bids",
            family=self.name,
            split=params.split,
            documents=[doc],
            request={"documents": ["bid-1"]},
            key=AnswerKey(rows=rows, provenance=prov),
            provenance=prov,
        )


FAMILY = TinyFamily()
