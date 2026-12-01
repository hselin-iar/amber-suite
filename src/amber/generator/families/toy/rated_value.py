"""Toy family `toy.rated_value`: two one-page text documents; the first states a rated voltage.

Planted issue `PI-TOY-VOLTAGE`: on some seeds the voltage is not 480 V. The toy specialist only
quotes "rated 480 V", so on those cases its citation fails and it abstains: the gold field is
omitted and, because the row is `dangerous_if_missed`, counted as a dangerous error. The
scorecard then shows both a correct and a failing population.
The answer key comes from the planted values here, never from a model.
"""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.core.contract.ids import subject_key
from amber.generator.case import (
    AnswerKey,
    Case,
    CaseDocument,
    FamilyParams,
    GoldRow,
    provenance,
)
from amber.generator.families import register_family
from amber.generator.seed import rng

TOY_SPECIALIST: SpecialistId = "reviewer_challenger"
"""The toy borrows a real SpecialistId (the Literal is locked); it is never registered."""
TOY_TOOL = "toy.read_value"
DOC_A, DOC_B = "D-A", "D-B"
VOLTAGES = (480, 480, 208, 600)


class RatedValueParams(FamilyParams):
    planted_rate_pct: int = 50
    """Share of cases whose voltage is not 480 V."""


class RatedValueFamily:
    name: str = "toy.rated_value"
    version: str = "1"
    specialist: SpecialistId = TOY_SPECIALIST
    params_model: type[FamilyParams] = RatedValueParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = RatedValueParams.model_validate(params.model_dump())
        r = rng(seed, self.name)
        planted = r.randrange(100) < p.planted_rate_pct
        volts = r.choice([v for v in VOLTAGES if v != 480]) if planted else 480
        tag = f"SYN-{r.randrange(16**6):06X}"
        prov = provenance(self, seed, p)
        texts = {
            DOC_A: f"Switchgear {tag} rated {volts} V, 3 phase.",
            DOC_B: f"Generator {tag}-G rated 480 V standby.",
        }
        docs = [
            CaseDocument(
                document_id=doc_id,
                file_name=f"{doc_id}.txt",
                media_type="text/plain",
                content=text.encode(),
                provenance=prov,
            )
            for doc_id, text in texts.items()
        ]
        gold = GoldRow(
            subject_key=subject_key("toy", {"document_id": DOC_A}),
            finding_type="toy_value",
            severity="info",
            fields={"rating": f"rated {volts} V"},
            planted_issue_id="PI-TOY-VOLTAGE" if planted else None,
            dangerous_if_missed=planted,
        )
        return Case(
            case_id=f"TOY-RV-{p.split}-{seed:04d}",
            specialist=TOY_SPECIALIST,
            tool=TOY_TOOL,
            family=self.name,
            split=p.split,
            documents=docs,
            request={"task": {"label": tag}, "document_ids": [DOC_A, DOC_B]},
            key=AnswerKey(rows=[gold], provenance=prov),
            provenance=prov,
        )


FAMILY = RatedValueFamily()
register_family(FAMILY)
