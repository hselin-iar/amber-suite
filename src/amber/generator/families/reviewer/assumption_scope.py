"""Family `reviewer.assumption_scope`: an unsupported assumption, or a claim outside its owner.

Planted issues (DOC3-reviewer_challenger §P.10):
- RV-PI-AS-01: a lead_time `quote_optimistic` finding assumes a reserved factory slot that no
  cited span states -> `unsupported_assumption` (check kind `assumption`, rubric R-AS-1).
- RV-PI-SC-01: a bid_leveling `line_mapping` finding asserts that the line meets the
  specification, which is the compliance specialist's call -> `scope_creep` (check kind
  `scope_creep`, rubric R-SC-1, owner `spec_submittal_compliance`).
The key comes from the planted values, never from a model.
"""

from __future__ import annotations

from typing import Literal

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.reviewer._common import (
    REVIEW_SPECIALIST,
    Layout,
    Planted,
    SeededTarget,
    SourceDoc,
    SpanRef,
    assemble,
    render_source,
)
from amber.generator.families.reviewer._targets import make_topic, producer_target
from amber.generator.families.reviewer.source_support import DEV_LAYOUTS
from amber.generator.seed import rng

__all__ = ["FAMILY", "SEALED_COUNTS", "AssumptionScopeFamily", "AssumptionScopeParams"]

SEALED_COUNTS: dict[str, int] = {"RV-PI-AS-01": 2, "RV-PI-SC-01": 2}
"""Sealed planted count per issue (DOC3-reviewer_challenger §P.10 table, in parentheses)."""
SOURCE_DOC_ID = "D-SRC"
_SPEC_SECTIONS = ("26 32 13", "26 24 13", "26 36 23")


class AssumptionScopeParams(FamilyParams):
    finding_type: Literal["unsupported_assumption", "scope_creep"] = "unsupported_assumption"
    layout: Layout | None = None


def _assumption(seed: int) -> tuple[SeededTarget, str, str, Planted]:
    topic = make_topic("lead_time_quote", seed)
    days = topic.amount * 7
    quote = f"{topic.entity}: lead time {topic.amount} weeks ARO."
    statement = (
        f"{topic.entity}: quoted lead time {topic.amount} weeks assumes a reserved factory slot"
    )
    target = SeededTarget(
        type="quote_optimistic",
        subject_family="item_quote",
        subject_ids={"entity": topic.entity, "attribute": "quote_optimistic"},
        statement=statement,
        payload={
            "item_id": f"ITEM-{topic.tag}",
            "quote_id": f"Q-{topic.tag}",
            "normalized_days": days,
            "class_p10_days": days + 28,
            "open_item_id": f"OI-{topic.tag}",
        },
        values=[("normalized_days", days)],
        spans=[SpanRef(SOURCE_DOC_ID, 1, quote, topic.side)],
    )
    planted = Planted(
        "RV-PI-AS-01", "unsupported_assumption", "assumption", "not_supported", "R-AS-1"
    )
    return target, quote, f"{topic.entity} written quote", planted


def _scope_creep(seed: int) -> tuple[SeededTarget, str, str, Planted]:
    topic = make_topic("leveling_mapping", seed)
    section = rng(seed, "reviewer", "sc").choice(_SPEC_SECTIONS)
    quote = f"{topic.entity}: {topic.attribute} included."
    statement = (
        f"{topic.entity} bid line for {topic.attribute} is included and meets specification "
        f"section {section}"
    )
    target = producer_target(topic, [SpanRef(SOURCE_DOC_ID, 1, quote, topic.side)], statement)
    planted = Planted(
        "RV-PI-SC-01",
        "scope_creep",
        "scope_creep",
        "not_supported",
        "R-SC-1",
        False,
        {"owner_specialist": "spec_submittal_compliance"},
    )
    return target, quote, f"{topic.entity} priced bid form", planted


class AssumptionScopeFamily:
    name: str = "reviewer.assumption_scope"
    version: str = "1"
    specialist: SpecialistId = REVIEW_SPECIALIST
    params_model: type[FamilyParams] = AssumptionScopeParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = AssumptionScopeParams.model_validate(params.model_dump())
        layout = p.layout or rng(seed, "reviewer", "as").choice(DEV_LAYOUTS)
        build = _assumption if p.finding_type == "unsupported_assumption" else _scope_creep
        target, quote, title, planted = build(seed)
        assert planted.issue_id is not None
        code = planted.issue_id.removeprefix("RV-PI-").replace("-", "")
        return assemble(
            self,
            seed,
            p,
            case_id=f"RV-{code}-{p.split}-{seed:04d}",
            documents=[
                SourceDoc(SOURCE_DOC_ID, "source.pdf", render_source(layout, title, [[quote]]))
            ],
            target=target,
            planted=planted,
        )


FAMILY = AssumptionScopeFamily()
register_family(FAMILY)
