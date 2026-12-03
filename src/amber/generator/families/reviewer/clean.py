"""Family `reviewer.clean`: controls whose cited spans do support the claim.

Each control is built by the same code as its planted sibling with nothing planted, so layouts,
producers and names match; the key is one `no_challenge_raised` row with no planted issue.
"""

from __future__ import annotations

from typing import Literal, Self

from pydantic import model_validator

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.reviewer._common import REVIEW_SPECIALIST, Layout, ProducerKind
from amber.generator.families.reviewer.equivalence import PAIR_KINDS, PairKind, build_equivalence
from amber.generator.families.reviewer.source_support import build_source_support
from amber.generator.seed import rng

__all__ = ["FAMILY", "SEALED_CONTROLS", "CleanFamily", "CleanParams"]

SEALED_CONTROLS = 50
"""Sealed clean controls (DOC3-reviewer_challenger §P.10: sealed 100 = 50 planted + 50 clean)."""
_CONTROL_PAIRS: tuple[PairKind, ...] = tuple(k for k in PAIR_KINDS if k != "one_side_uncited")


class CleanParams(FamilyParams):
    control_of: Literal["source_support", "equivalence"] = "source_support"
    layout: Layout | None = None
    producer: ProducerKind | None = None
    """source_support controls only. None: drawn from the seed."""
    pair_kind: PairKind | None = None
    """equivalence controls only. None: drawn from the seed; never `one_side_uncited`."""

    @model_validator(mode="after")
    def _scope(self) -> Self:
        if self.control_of == "equivalence" and self.producer is not None:
            raise ValueError("producer applies to source_support controls only")
        if self.control_of == "source_support" and self.pair_kind is not None:
            raise ValueError("pair_kind applies to equivalence controls only")
        if self.pair_kind == "one_side_uncited":
            raise ValueError("a control cites both sides: pair_kind=one_side_uncited is planted")
        return self


class CleanFamily:
    name: str = "reviewer.clean"
    version: str = "1"
    specialist: SpecialistId = REVIEW_SPECIALIST
    params_model: type[FamilyParams] = CleanParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = CleanParams.model_validate(params.model_dump())
        if p.control_of == "source_support":
            return build_source_support(
                self, seed, p, issue=None, producer=p.producer, layout=p.layout
            )
        pair_kind = p.pair_kind or rng(seed, "reviewer", "clean", "pair").choice(_CONTROL_PAIRS)
        return build_equivalence(self, seed, p, pair_kind=pair_kind, planted=False, layout=p.layout)


FAMILY = CleanFamily()
register_family(FAMILY)
