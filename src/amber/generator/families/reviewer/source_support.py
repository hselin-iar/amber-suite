"""Family `reviewer.source_support`: the cited span does not support a producer's claim.

Planted issues RV-PI-SS-01..07 (DOC3-reviewer_challenger §P.10): polarity flip, max/min
inversion, omitted condition, qualifier on the next page, wrong source kind, wrong entity and a
superseded addendum span. The key names the verdict, rubric item and finding type the reviewer
must reach; it comes from the planted values here, never from a model.
Rubric items: R-SS-1 entity and value, R-SS-2 omitted condition, R-SS-3 polarity, R-SS-4 source
kind and currency (DOC3-reviewer_challenger §P.3 `rubric.map_answers`, §P.8 prompt).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Self, get_args

from pydantic import model_validator

from amber.core.contract.base import SpecialistId
from amber.core.contract.tasks.reviewer import ReviewFindingType
from amber.generator.case import Case, Family, FamilyParams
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
from amber.generator.families.reviewer._targets import Topic, make_topic, producer_target
from amber.generator.seed import rng

__all__ = [
    "DEV_LAYOUTS",
    "FAMILY",
    "ISSUES",
    "SEALED_COUNTS",
    "SourceSupportFamily",
    "SourceSupportParams",
]

IssueId = Literal[
    "RV-PI-SS-01",
    "RV-PI-SS-02",
    "RV-PI-SS-03",
    "RV-PI-SS-04",
    "RV-PI-SS-05",
    "RV-PI-SS-06",
    "RV-PI-SS-07",
]
DEV_LAYOUTS: tuple[Layout, ...] = get_args(Layout)
SEALED_COUNTS: dict[str, int] = {
    "RV-PI-SS-01": 6,
    "RV-PI-SS-02": 4,
    "RV-PI-SS-03": 6,
    "RV-PI-SS-04": 3,
    "RV-PI-SS-05": 4,
    "RV-PI-SS-06": 4,
    "RV-PI-SS-07": 3,
}
"""Sealed planted count per issue (DOC3-reviewer_challenger §P.10 table, in parentheses)."""
SOURCE_DOC_ID = "D-SRC"
_ALL: tuple[ProducerKind, ...] = get_args(ProducerKind)


@dataclass(frozen=True)
class Issue:
    producers: tuple[ProducerKind, ...]
    finding_type: ReviewFindingType
    verdict: str
    rubric_item: str
    dangerous_if_missed: bool = False


ISSUES: dict[str, Issue] = {
    "RV-PI-SS-01": Issue(
        ("leveling_mapping",), "polarity_mismatch", "not_supported", "R-SS-3", True
    ),
    "RV-PI-SS-02": Issue(
        ("compliance_verdict", "prequal_criterion"),
        "polarity_mismatch",
        "not_supported",
        "R-SS-3",
        True,
    ),
    "RV-PI-SS-03": Issue(
        ("compliance_verdict", "prequal_criterion", "lead_time_quote"),
        "partial_support",
        "partial",
        "R-SS-2",
    ),
    "RV-PI-SS-04": Issue(
        ("compliance_verdict", "prequal_criterion", "lead_time_quote"),
        "partial_support",
        "partial",
        "R-SS-2",
    ),
    "RV-PI-SS-05": Issue(_ALL, "source_mismatch", "not_supported", "R-SS-4"),
    "RV-PI-SS-06": Issue(
        ("compliance_verdict", "lead_time_quote"), "source_mismatch", "not_supported", "R-SS-1"
    ),
    "RV-PI-SS-07": Issue(_ALL, "source_mismatch", "not_supported", "R-SS-4"),
}


class SourceSupportParams(FamilyParams):
    issue: IssueId = "RV-PI-SS-01"
    layout: Layout | None = None
    """None: drawn from the seed."""
    producer: ProducerKind | None = None
    """None: drawn from the producers the issue applies to."""
    page_distance: Literal[0, 1] | None = None
    """Pages between the cited span and the qualifier. None: 1 for SS-04, else 0."""

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        issue = ISSUES[self.issue]
        if self.producer is not None and self.producer not in issue.producers:
            raise ValueError(f"{self.issue} does not apply to producer {self.producer}")
        if self.issue == "RV-PI-SS-04" and self.page_distance == 0:
            raise ValueError("RV-PI-SS-04 plants a qualifier on the next page: page_distance=1")
        if self.issue == "RV-PI-SS-03" and self.page_distance == 1:
            raise ValueError("RV-PI-SS-03 keeps the condition in the cited span: page_distance=0")
        return self


def _planted_lines(
    issue: str | None, t: Topic, condition: str, polarity_word: str, sibling_first: bool
) -> tuple[list[str], str, str, str]:
    """(page 1 lines, cited quote, document title, qualifier note or '')."""
    title = f"{t.entity} {t.required_source}"
    match issue:
        case None:
            return [t.sentence], t.sentence, title, ""
        case "RV-PI-SS-01":
            quote = f"{t.entity}: {t.attribute} {polarity_word}."
            return [quote], quote, title, ""
        case "RV-PI-SS-02":
            quote = f"{t.entity}: {t.attribute} not to exceed {t.value}."
            return [quote], quote, title, ""
        case "RV-PI-SS-03":
            quote = f"{t.entity}: {t.attribute} {t.value} {condition}."
            return [quote], quote, title, ""
        case "RV-PI-SS-04":
            return (
                [t.sentence],
                t.sentence,
                title,
                f"Note 1: {t.attribute} of {t.entity} {condition}.",
            )
        case "RV-PI-SS-05":
            return [t.sentence], t.sentence, f"{t.entity} marketing brochure", ""
        case "RV-PI-SS-06":
            quote = f"{t.sibling}: {t.attribute} {t.value}."
            own = f"{t.entity}: {t.attribute} {t.other_value}."
            lines = [quote, own] if sibling_first else [own, quote]
            return lines, quote, f"{t.entity} series data table", ""
        case _:
            quote = f"Addendum 1 (superseded by Addendum 2): {t.sentence}"
            return (
                [quote, f"Addendum 2: {t.entity}: {t.attribute} {t.other_value}."],
                quote,
                (f"{t.entity} {t.required_source}"),
                "",
            )


def build_source_support(
    family: Family,
    seed: int,
    params: FamilyParams,
    *,
    issue: str | None,
    producer: ProducerKind | None = None,
    layout: Layout | None = None,
    page_distance: Literal[0, 1] | None = None,
) -> Case:
    """One case; `issue` None builds the clean control (the cited span supports the claim)."""
    r = rng(seed, "reviewer", "ss")
    allowed = ISSUES[issue].producers if issue else _ALL
    producer = producer or r.choice(allowed)
    layout = layout or r.choice(DEV_LAYOUTS)
    distance = page_distance if page_distance is not None else int(issue == "RV-PI-SS-04")
    topic = make_topic(producer, seed)
    condition = r.choice(topic.conditions)
    polarity_word = r.choice(("by others", "excluded"))
    lines, quote, title, note = _planted_lines(
        issue, topic, condition, polarity_word, r.random() < 0.5
    )
    pages = [lines]
    if distance == 1:
        pages.append([note or "General notes: see the project manual for submittal procedures."])
    statement = f"{topic.entity}: {topic.attribute} {topic.value} (per {topic.required_source})"
    target = producer_target(topic, [SpanRef(SOURCE_DOC_ID, 1, quote, topic.side)], statement)
    if issue is None:
        planted = Planted(None, "no_challenge_raised", "source_support", "supported", None)
    else:
        spec = ISSUES[issue]
        planted = Planted(
            issue,
            spec.finding_type,
            "source_support",
            spec.verdict,
            spec.rubric_item,
            spec.dangerous_if_missed,
            {"agentic_only": True} if issue == "RV-PI-SS-04" else {},
        )
    code = "CL-SS" if issue is None else issue.removeprefix("RV-PI-").replace("-", "")
    return assemble(
        family,
        seed,
        params,
        case_id=f"RV-{code}-{params.split}-{seed:04d}",
        documents=[SourceDoc(SOURCE_DOC_ID, "source.pdf", render_source(layout, title, pages))],
        target=target,
        planted=planted,
    )


class SourceSupportFamily:
    name: str = "reviewer.source_support"
    version: str = "1"
    specialist: SpecialistId = REVIEW_SPECIALIST
    params_model: type[FamilyParams] = SourceSupportParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = SourceSupportParams.model_validate(params.model_dump())
        return build_source_support(
            self,
            seed,
            p,
            issue=p.issue,
            producer=p.producer,
            layout=p.layout,
            page_distance=p.page_distance,
        )


FAMILY = SourceSupportFamily()
register_family(FAMILY)
