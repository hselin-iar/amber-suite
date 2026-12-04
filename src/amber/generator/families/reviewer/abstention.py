"""Family `reviewer.abstention`: a producer finding that cites no evidence at all.

Planted issue RV-PI-EV-01 (DOC3-reviewer_challenger §P.10): the reviewer must refuse the target
before reading anything (RC-1) and report `missing_evidence` with reason `no_evidence_ids`. The
source document exists in the package; the producer simply did not cite it. The key comes from
the planted values, never from a model.
"""

from __future__ import annotations

from dataclasses import replace
from typing import get_args

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.reviewer._common import (
    REVIEW_SPECIALIST,
    Layout,
    Planted,
    ProducerKind,
    SourceDoc,
    SpanRef,
    assemble,
    render_source,
)
from amber.generator.families.reviewer._targets import make_topic, producer_target
from amber.generator.families.reviewer.source_support import DEV_LAYOUTS
from amber.generator.seed import rng

__all__ = ["FAMILY", "SEALED_COUNTS", "AbstentionFamily", "AbstentionParams"]

SEALED_COUNTS: dict[str, int] = {"RV-PI-EV-01": 1}
"""Sealed planted count per issue (DOC3-reviewer_challenger §P.10 table, in parentheses)."""
SOURCE_DOC_ID = "D-SRC"
_PRODUCERS: tuple[ProducerKind, ...] = get_args(ProducerKind)


class AbstentionParams(FamilyParams):
    layout: Layout | None = None
    producer: ProducerKind | None = None
    """None: drawn from the seed."""


class AbstentionFamily:
    name: str = "reviewer.abstention"
    version: str = "1"
    specialist: SpecialistId = REVIEW_SPECIALIST
    params_model: type[FamilyParams] = AbstentionParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = AbstentionParams.model_validate(params.model_dump())
        r = rng(seed, "reviewer", "ev")
        producer = p.producer or r.choice(_PRODUCERS)
        layout = p.layout or r.choice(DEV_LAYOUTS)
        topic = make_topic(producer, seed)
        statement = f"{topic.entity}: {topic.attribute} {topic.value} (per {topic.required_source})"
        cited = producer_target(
            topic, [SpanRef(SOURCE_DOC_ID, 1, topic.sentence, topic.side)], statement
        )
        target = replace(cited, spans=[])
        planted = Planted(
            "RV-PI-EV-01",
            "missing_evidence",
            "source_support",
            None,
            None,
            False,
            {"reason": "no_evidence_ids"},
        )
        title = f"{topic.entity} {topic.required_source}"
        return assemble(
            self,
            seed,
            p,
            case_id=f"RV-EV01-{p.split}-{seed:04d}",
            documents=[
                SourceDoc(
                    SOURCE_DOC_ID, "source.pdf", render_source(layout, title, [[topic.sentence]])
                )
            ],
            target=target,
            planted=planted,
        )


FAMILY = AbstentionFamily()
register_family(FAMILY)
