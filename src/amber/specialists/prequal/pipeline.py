"""Deterministic reevaluation of stored pre-qualification facts."""

from collections.abc import Sequence
from datetime import date
from typing import Self

from pydantic import model_validator

from amber.core.contract import StrictModel
from amber.core.contract.tasks.prequal import CriterionTemplate, NotAssessedReason
from amber.specialists.prequal.models import Criterion
from amber.specialists.prequal.rules.criteria import CriterionEval, CriterionFacts, check_criterion

DATE_SENSITIVE_TEMPLATES = frozenset(
    {
        CriterionTemplate.licence_active_class,
        CriterionTemplate.insurance_dates,
        CriterionTemplate.wc_active,
        CriterionTemplate.bonding_single,
        CriterionTemplate.bonding_aggregate,
        CriterionTemplate.emr_years_present,
        CriterionTemplate.emr_band,
        CriterionTemplate.fin_statement_type_age,
        CriterionTemplate.exclusion_screen,
    }
)


class SavedCriterionEvaluation(StrictModel):
    criterion: Criterion
    facts: CriterionFacts
    previous: CriterionEval
    registry_valid_until: date | None = None

    @model_validator(mode="after")
    def validate_criterion(self) -> Self:
        if self.criterion.criterion_id != self.previous.criterion_id:
            raise ValueError("Saved evaluation belongs to a different criterion")
        return self


def recheck_saved_evaluations(
    rows: Sequence[SavedCriterionEvaluation], as_of: date
) -> tuple[CriterionEval, ...]:
    evaluations: list[CriterionEval] = []
    for row in rows:
        if row.criterion.template not in DATE_SENSITIVE_TEMPLATES:
            evaluations.append(row.previous)
            continue
        registry_status = row.facts.registry_status
        if row.registry_valid_until is not None and row.registry_valid_until < as_of:
            registry_status = NotAssessedReason.snapshot_stale
        facts = row.facts.model_copy(update={"as_of": as_of, "registry_status": registry_status})
        evaluations.append(check_criterion(row.criterion, facts))
    return tuple(evaluations)
