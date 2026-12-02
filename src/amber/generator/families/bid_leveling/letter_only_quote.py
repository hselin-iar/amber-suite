"""Bid leveling family F4: incomplete prose-letter quote packages (intake/cannot_rank)."""

from __future__ import annotations

from amber.core.contract.base import SpecialistId
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.bid_leveling._common import (
    BlFamilyParams,
    ScenarioKind,
    build_bl_case,
)

__all__ = ["FAMILY", "LetterOnlyQuoteFamily", "LetterOnlyQuoteParams"]

_SCENARIOS: tuple[ScenarioKind, ...] = ("letter_only", "missing_addendum")


class LetterOnlyQuoteParams(BlFamilyParams):
    clean_rate_pct: int = 0


class LetterOnlyQuoteFamily:
    name: str = "bid_leveling.letter_only_quote"
    version: str = "1"
    specialist: SpecialistId = "bid_leveling"
    params_model: type[FamilyParams] = LetterOnlyQuoteParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = LetterOnlyQuoteParams.model_validate(params.model_dump())
        return build_bl_case(
            self,
            seed=seed,
            params=p,
            equipment_kind="genset",
            allowed_scenarios=_SCENARIOS,
            default_renderer="letter",
        )


FAMILY = LetterOnlyQuoteFamily()
register_family(FAMILY)
