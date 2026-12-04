from datetime import date
from decimal import Decimal

from amber.core.contract.tasks.prequal import (
    CriterionStatus,
    CriterionTemplate,
    EvidenceRank,
    NotAssessedReason,
)
from amber.specialists.prequal.pipeline import SavedCriterionEvaluation, recheck_saved_evaluations
from amber.specialists.prequal.rules.criteria import CriterionFacts, check_criterion
from tests.unit.prequal.test_criteria import criterion


def test_recheck_updates_only_date_sensitive_criteria() -> None:
    original_date = date(2026, 11, 20)
    effective_date = date(2026, 12, 3)
    insurance = criterion(
        CriterionTemplate.insurance_dates, criterion_id="SYN-DATES", operator="not_expired_on"
    )
    limit = criterion(CriterionTemplate.insurance_limit, criterion_id="SYN-LIMIT")
    expiry = CriterionFacts(
        as_of=original_date,
        expires_on=date(2026, 11, 29),
        evidence_ids=("SYN-DATE-EVIDENCE",),
        evidence_rank=EvidenceRank.issuing_authority,
    )
    amount = CriterionFacts(
        as_of=original_date, observed_value=Decimal(100), evidence_ids=("SYN-LIMIT-EVIDENCE",)
    )
    previous = check_criterion(limit, amount)
    rows = [
        SavedCriterionEvaluation(
            criterion=insurance, facts=expiry, previous=check_criterion(insurance, expiry)
        ),
        SavedCriterionEvaluation(criterion=limit, facts=amount, previous=previous),
    ]
    refreshed = recheck_saved_evaluations(rows, effective_date)
    assert refreshed[0].status == CriterionStatus.not_met
    assert refreshed[0].hard_failure
    assert refreshed[1] == previous


def test_recheck_marks_expired_registry_snapshot_not_assessed() -> None:
    original_date = date(2026, 11, 20)
    rule = criterion(CriterionTemplate.exclusion_screen, criterion_id="SYN-REGISTRY")
    facts = CriterionFacts(as_of=original_date, survey_complete=True)
    row = SavedCriterionEvaluation(
        criterion=rule,
        facts=facts,
        previous=check_criterion(rule, facts),
        registry_valid_until=date(2026, 12, 2),
    )
    (refreshed,) = recheck_saved_evaluations([row], date(2026, 12, 3))
    assert refreshed.status == CriterionStatus.not_assessed
    assert refreshed.not_assessed_reason == NotAssessedReason.snapshot_stale
