from datetime import date
from decimal import Decimal

from amber.core.contract.tasks.prequal import CriterionStatus, CriterionTemplate, EvidenceRank
from amber.specialists.prequal.models import Criterion
from amber.specialists.prequal.rules.criteria import CriterionFacts, check_criterion


def criterion(template: CriterionTemplate, **updates: object) -> Criterion:
    return Criterion.model_validate(
        {
            "criterion_id": "synthetic-criterion",
            "criteria_set_id": "synthetic-set",
            "template": template,
            "pqc_id": "PQC-05",
            "parameter": "limit",
            "operator": ">=",
            "unit": "USD",
            "threshold": Decimal(100),
            "hard": True,
            "required": True,
            "source": "policy_profile",
            "basis": "synthetic fixture",
            **updates,
        }
    )


def test_insurance_expiration_requires_verified_authority() -> None:
    rule = criterion(CriterionTemplate.insurance_dates, operator="not_expired_on")
    old = date(2026, 11, 20)
    as_of = date(2026, 11, 29)
    assert check_criterion(rule, CriterionFacts(as_of=as_of)).status == CriterionStatus.unknown
    assert (
        check_criterion(
            rule,
            CriterionFacts(
                as_of=as_of,
                expires_on=old,
                evidence_rank=EvidenceRank.self_stated,
                evidence_ids=("synthetic-evidence",),
            ),
        ).status
        == CriterionStatus.flagged
    )
    assert (
        check_criterion(
            rule,
            CriterionFacts(
                as_of=as_of,
                expires_on=old,
                evidence_rank=EvidenceRank.issuing_authority,
                evidence_ids=("synthetic-evidence",),
            ),
        ).status
        == CriterionStatus.not_met
    )


def test_criteria_honor_status_precedence() -> None:
    rule = criterion(CriterionTemplate.insurance_limit)
    facts = CriterionFacts(
        as_of=date(2026, 11, 29), observed_value=Decimal(100), evidence_ids=("synthetic-evidence",)
    )
    assert check_criterion(rule, facts).status == CriterionStatus.met
    assert (
        check_criterion(rule, facts.model_copy(update={"unverified": True})).observed_value is None
    )
    assert check_criterion(rule, facts.model_copy(update={"restricted": True})).status == (
        CriterionStatus.not_assessed
    )
    assert check_criterion(rule.model_copy(update={"info_only": True}), facts).status is None


def test_identity_conflict_overrides_name_and_inactive_is_flagged() -> None:
    from amber.core.contract.tasks.vendor_discovery import IdentityStatus
    from amber.specialists.prequal.rules.criteria import check_identity

    assert (
        check_identity(
            IdentityStatus.CONFLICT,
            identifier_agreement=True,
            name_score=Decimal(1),
            name_strong=Decimal("0.92"),
            inactive=False,
        ).status
        == CriterionStatus.conflicting
    )
    assert (
        check_identity(
            None,
            identifier_agreement=False,
            name_score=Decimal("0.92"),
            name_strong=Decimal("0.92"),
            inactive=True,
        ).status
        == CriterionStatus.flagged
    )
    assert (
        check_identity(
            None,
            identifier_agreement=False,
            name_score=Decimal("0.8"),
            name_strong=Decimal("0.92"),
            inactive=False,
        ).status
        == CriterionStatus.conflicting
    )
