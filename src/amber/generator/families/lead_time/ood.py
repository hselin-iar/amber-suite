"""Family `lead_time.ood`: out-of-distribution quote formats and page layouts."""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.lead_time._common import LEAD_SPECIALIST, build_lt_case
from amber.generator.families.lead_time.pages import PageVariant
from amber.generator.families.lead_time.quotes import QuoteFormat

OodChannel = Literal["email", "scanned", "letter_table", "unseen_layout"]


class OodParams(FamilyParams):
    channel: OodChannel = "email"


class OodFamily:
    name: str = "lead_time.ood"
    version: str = "1"
    specialist: SpecialistId = LEAD_SPECIALIST
    params_model: type[FamilyParams] = OodParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = OodParams.model_validate(params.model_dump())
        qfmt: QuoteFormat = {
            "email": "email_txt",
            "scanned": "scanned_pdf",
            "letter_table": "letter_table_pdf",
            "unseen_layout": "typst_pdf",
        }[p.channel]  # type: ignore[assignment]
        pvar: PageVariant = "unseen_layout" if p.channel == "unseen_layout" else "clean"
        return build_lt_case(
            self,
            seed,
            p,
            case_prefix="lt_ood",
            planted_issue_id=None,
            quote_format=qfmt,
            page_variant=pvar,
        )


FAMILY = OodFamily()
register_family(FAMILY)
