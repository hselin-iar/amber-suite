"""Family `reviewer.equivalence`: an offered item is treated as meeting a requirement it does not.

Planted issues RV-PI-EQ-01..05 (DOC3-reviewer_challenger §P.10): rating category, coverage
form, quantity type (kVA against kW with no power factor), scope boundary, and evidence on one
side only (the code lane, rule RC-4). The seeded target cites the requirement span (left) and
the offered span (right). Rubric items (config/reviewer/rubric/rc-rubric-0.3.yaml): R-EQ-1
both sides cited, R-EQ-2 same category and form, R-EQ-3 same quantity type and basis. The key
comes from the planted values, never from a model.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Self, get_args

from pydantic import model_validator

from amber.core.contract.base import SpecialistId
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
from amber.generator.families.reviewer._targets import make_topic, producer_target
from amber.generator.families.reviewer.source_support import DEV_LAYOUTS
from amber.generator.seed import rng

__all__ = [
    "FAMILY",
    "PAIR_KINDS",
    "SEALED_COUNTS",
    "EquivalenceFamily",
    "EquivalenceParams",
    "PairKind",
]

PairKind = Literal[
    "rating_category", "coverage_form", "quantity_type", "scope_boundary", "one_side_uncited"
]
PAIR_KINDS: tuple[PairKind, ...] = get_args(PairKind)
SEALED_COUNTS: dict[str, int] = {
    "RV-PI-EQ-01": 3,
    "RV-PI-EQ-02": 3,
    "RV-PI-EQ-03": 2,
    "RV-PI-EQ-04": 3,
    "RV-PI-EQ-05": 2,
}
"""Sealed planted count per issue (DOC3-reviewer_challenger §P.10 table, in parentheses)."""
SPEC_DOC_ID, SUBMITTAL_DOC_ID = "D-SPEC", "D-SUB"
_RATING_CLASS = {"emergency standby": "EGSA_emergency_standby", "prime": "EGSA_prime"}


@dataclass(frozen=True)
class Pair:
    issue_id: str
    producer: ProducerKind
    cause: str
    rubric_item: str
    noun: str


PAIRS: dict[str, Pair] = {
    "rating_category": Pair(
        "RV-PI-EQ-01", "compliance_verdict", "category_mismatch", "R-EQ-2", "rating"
    ),
    "coverage_form": Pair(
        "RV-PI-EQ-02", "prequal_criterion", "form_mismatch", "R-EQ-2", "coverage"
    ),
    "quantity_type": Pair(
        "RV-PI-EQ-03", "compliance_verdict", "quantity_type_mismatch", "R-EQ-3", "output"
    ),
    "scope_boundary": Pair("RV-PI-EQ-04", "leveling_mapping", "basis_mismatch", "R-EQ-3", "scope"),
    "one_side_uncited": Pair(
        "RV-PI-EQ-05", "compliance_verdict", "one_side_uncited", "R-EQ-1", "rating"
    ),
}


class EquivalenceParams(FamilyParams):
    pair_kind: PairKind = "rating_category"
    unit_table: bool | None = None
    """quantity_type only: the submittal carries a unit table. None: drawn from the seed."""
    layout: Layout | None = None

    @model_validator(mode="after")
    def _unit_table_scope(self) -> Self:
        if self.unit_table is not None and self.pair_kind != "quantity_type":
            raise ValueError("unit_table applies to pair_kind=quantity_type only")
        return self


def build_equivalence(
    family: Family,
    seed: int,
    params: FamilyParams,
    *,
    pair_kind: PairKind,
    planted: bool,
    unit_table: bool | None = None,
    layout: Layout | None = None,
) -> Case:
    """One case; `planted=False` builds the clean control (the two sides do match)."""
    pair = PAIRS[pair_kind]
    r = rng(seed, "reviewer", "eq")
    layout = layout or r.choice(DEV_LAYOUTS)
    topic = make_topic(pair.producer, seed)
    kw, mismatch = topic.amount, planted and pair_kind != "one_side_uncited"
    payload: dict[str, Any] = {}
    values = None
    extra_right: list[str] = []
    match pair_kind:
        case "rating_category" | "one_side_uncited":
            left_cat, other = r.choice(
                [("emergency standby", "prime"), ("prime", "emergency standby")]
            )
            right_cat = other if mismatch else left_cat
            left = f"Generator set shall be rated for {left_cat} service at {kw} kW."
            right = f"{topic.entity}: {kw} kW {right_cat} rating."
            payload = {
                "required_condition": {"rating_class": _RATING_CLASS[left_cat]},
                "offered_condition": {"rating_class": _RATING_CLASS[right_cat]},
            }
        case "coverage_form":
            left_form, other = r.choice(
                [("occurrence", "claims-made"), ("claims-made", "occurrence")]
            )
            right_form = other if mismatch else left_form
            usd = f"USD {kw:,}"
            left = (
                f"General liability coverage shall be written on the {left_form} form, limit {usd}."
            )
            right = f"{topic.entity}: general liability, {right_form} form, limit {usd}."
            payload = {
                "observed_value": right_form,
                "threshold": left_form,
                "operator": "==",
                "unit": "enum",
            }
        case "quantity_type":
            left = f"Generator set output shall be not less than {kw} kW."
            if mismatch:
                kva = kw + kw // 4
                right = f"{topic.entity}: output {kva} kVA."
                payload = {"offered_value": kva, "offered_unit": "kVA"}
                values = [("offered_value", kva), ("offered_unit", "kVA")]
            else:
                right = f"{topic.entity}: output {kw + 50} kW."
                payload = {"offered_value": kw + 50}
                values = [("offered_value", kw + 50), ("offered_unit", "kW")]
            if unit_table if unit_table is not None else r.random() < 0.5:
                extra_right = ["Unit table: kW is real power; kVA is apparent power."]
        case "scope_boundary":
            left = f"Scope: furnish and install {topic.attribute}."
            if mismatch:
                right = f"{topic.entity}: {topic.attribute} furnish only; installation by others."
                payload = {
                    "agreement": "furnish-only bid line treated as the furnish-and-install line"
                }
            else:
                right = f"{topic.entity}: {topic.attribute} furnish and install."
    statement = f"{topic.entity} {pair.noun} is treated as meeting the specified requirement"
    spans = [SpanRef(SUBMITTAL_DOC_ID, 1, right, topic.side)]
    if pair_kind != "one_side_uncited":
        spans.insert(0, SpanRef(SPEC_DOC_ID, 1, left, "requirement"))
    target = producer_target(topic, spans, statement, payload=payload, values=values)
    if not planted:
        outcome = Planted(None, "no_challenge_raised", "equivalence", "supported", None)
    else:
        extra: dict[str, Any] = {
            "cause": pair.cause,
            "sides_cited": {"left": pair_kind != "one_side_uncited", "right": True},
            "lane": "code" if pair_kind == "one_side_uncited" else "model",
        }
        if pair_kind == "quantity_type":
            extra["quantity_types"] = {"left": "real_power", "right": "apparent_power"}
        outcome = Planted(
            pair.issue_id,
            "equivalence_unsupported",
            "equivalence",
            "not_supported",
            pair.rubric_item,
            False,
            extra,
        )
    code = pair.issue_id.removeprefix("RV-PI-").replace("-", "") if planted else "CL-EQ"
    docs = [
        SourceDoc(
            SPEC_DOC_ID, "spec.pdf", render_source(layout, "Specification excerpt", [[left]])
        ),
        SourceDoc(
            SUBMITTAL_DOC_ID,
            "submittal.pdf",
            render_source(layout, f"{topic.entity} submittal", [[right, *extra_right]]),
        ),
    ]
    return assemble(
        family,
        seed,
        params,
        case_id=f"RV-{code}-{params.split}-{seed:04d}",
        documents=docs,
        target=target,
        planted=outcome,
    )


class EquivalenceFamily:
    name: str = "reviewer.equivalence"
    version: str = "1"
    specialist: SpecialistId = REVIEW_SPECIALIST
    params_model: type[FamilyParams] = EquivalenceParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = EquivalenceParams.model_validate(params.model_dump())
        return build_equivalence(
            self,
            seed,
            p,
            pair_kind=p.pair_kind,
            planted=True,
            unit_table=p.unit_table,
            layout=p.layout,
        )


FAMILY = EquivalenceFamily()
register_family(FAMILY)
