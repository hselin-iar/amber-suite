"""Evaluate a pre-qualification criterion from normalized evidence facts."""

from datetime import date, timedelta
from decimal import Decimal

from amber.core.contract import StrictModel
from amber.core.contract.tasks.prequal import (
    CriterionStatus as Status,
)
from amber.core.contract.tasks.prequal import (
    CriterionTemplate as Template,
)
from amber.core.contract.tasks.prequal import EvidenceRank, NotAssessedReason
from amber.core.contract.tasks.vendor_discovery import IdentityStatus
from amber.specialists.prequal.models import Criterion

TEMPLATE_TO_PQC: dict[Template, str] = {
    Template.licence_active_class: "PQC-02",
    Template.disciplinary_screen: "PQC-03",
    Template.exclusion_screen: "PQC-04",
    Template.insurance_limit: "PQC-05",
    Template.insurance_dates: "PQC-05",
    Template.additional_insured: "PQC-05",
    Template.wc_active: "PQC-06",
    Template.bonding_single: "PQC-07",
    Template.bonding_aggregate: "PQC-07",
    Template.emr_band: "PQC-08",
    Template.emr_years_present: "PQC-08",
    Template.trir_vs_benchmark: "PQC-09",
    Template.dart_vs_benchmark: "PQC-09",
    Template.safety_trend: "PQC-09",
    Template.osha_citations: "PQC-10",
    Template.fin_ratio: "PQC-11",
    Template.fin_statement_type_age: "PQC-11",
    Template.litigation_disclosure: "PQC-12",
    Template.experience_similar: "PQC-13",
    Template.references: "PQC-14",
}

_EXPIRY = {Template.licence_active_class, Template.insurance_dates, Template.wc_active}
_ADVERSE = {Template.disciplinary_screen, Template.osha_citations, Template.litigation_disclosure}
_BONDING = {Template.bonding_single, Template.bonding_aggregate}


class CriterionFacts(StrictModel):
    as_of: date
    observed_value: Decimal | str | date | None = None
    evidence_ids: tuple[str, ...] = ()
    evidence_rank: EvidenceRank | None = None
    document_date: date | None = None
    expires_on: date | None = None
    restricted: bool = False
    budget_exhausted: bool = False
    registry_status: NotAssessedReason | None = None
    unverified: bool = False
    conflict: bool = False
    stated_mismatch: bool = False
    wrong_scope: bool = False
    broker_issued: bool = False
    requires_endorsement: bool = False
    has_endorsement: bool = False
    exemption_claimed: bool = False
    survey_complete: bool = False
    adverse_found: bool = False
    active_exact_exclusion: bool = False
    possible_registry_hit: bool = False
    band_flag_max: Decimal | None = None


class CriterionEval(StrictModel):
    criterion_id: str
    status: Status | None
    observed_value: Decimal | str | date | None = None
    evidence_ids: tuple[str, ...] = ()
    evidence_rank: EvidenceRank | None = None
    expires_on: date | None = None
    not_assessed_reason: NotAssessedReason | None = None
    flags: tuple[str, ...] = ()
    rule_ids: tuple[str, ...] = ()
    hard_failure: bool = False
    message: str = ""


def _base(
    criterion: Criterion,
    facts: CriterionFacts,
) -> tuple[Status, bool, tuple[str, ...]]:
    template = criterion.template
    verified_authority = bool(facts.evidence_ids) and facts.evidence_rank in {
        EvidenceRank.issuing_authority,
        EvidenceRank.third_party,
    }
    if template == Template.exclusion_screen:
        if facts.active_exact_exclusion and verified_authority:
            return Status.not_met, True, ("PQ-13",)
        if facts.possible_registry_hit or facts.active_exact_exclusion:
            return Status.flagged, False, ("PQ-14",)
        return (Status.met if facts.survey_complete else Status.unknown), False, ()
    if template in _ADVERSE:
        if facts.adverse_found:
            return Status.flagged, False, ("PQ-6",)
        return (Status.met if facts.survey_complete else Status.unknown), False, ()
    if template in _EXPIRY:
        if facts.exemption_claimed or not facts.evidence_ids or facts.expires_on is None:
            return Status.unknown, False, ("PQ-2",)
        if facts.expires_on < facts.as_of:
            return (
                (Status.not_met, True, ("PQ-1",))
                if verified_authority
                else (Status.flagged, False, ())
            )
        return (Status.flagged if facts.wrong_scope else Status.met), False, ()

    observed, required = facts.observed_value, criterion.threshold
    if observed is None or not facts.evidence_ids or facts.evidence_rank == EvidenceRank.marketing:
        return Status.unknown, False, ("PQ-2",)
    if template == Template.additional_insured and facts.requires_endorsement:
        return (Status.met if facts.has_endorsement else Status.flagged), False, ()
    if template in _BONDING and facts.broker_issued:
        return Status.flagged, False, ()
    if template == Template.safety_trend:
        return (Status.flagged if observed == "rising" else Status.met), False, ()
    if required is None:
        return Status.unknown, False, ()
    if criterion.operator in {">=", "<="}:
        if not isinstance(observed, Decimal) or not isinstance(required, (Decimal, int)):
            return Status.unknown, False, ()
        if isinstance(required, bool):
            return Status.unknown, False, ()
        passes = observed >= required if criterion.operator == ">=" else observed <= required
        if (
            template == Template.emr_band
            and facts.band_flag_max is not None
            and observed > facts.band_flag_max
        ):
            return Status.not_met, False, ()
        return (Status.met if passes else Status.flagged), False, ()
    if criterion.operator == "==":
        return (Status.met if observed == required else Status.flagged), False, ()
    if criterion.operator == "present":
        return Status.met, False, ()
    return Status.unknown, False, ()


def check_criterion(criterion: Criterion, facts: CriterionFacts) -> CriterionEval:
    pqc = TEMPLATE_TO_PQC[criterion.template]
    base = CriterionEval(criterion_id=criterion.criterion_id, status=None, rule_ids=(pqc,))
    if criterion.info_only:
        return base.model_copy(update={"rule_ids": (pqc, "PQ-19")})
    reason = facts.registry_status
    if facts.restricted:
        if facts.observed_value is None:
            return base.model_copy(update={"status": Status.unknown, "rule_ids": (pqc, "PQ-20")})
        reason = NotAssessedReason.restricted_mode
    elif facts.budget_exhausted:
        reason = NotAssessedReason.budget_exhausted
    elif criterion.template == Template.references:
        reason = NotAssessedReason.human_only
    if reason is not None:
        return base.model_copy(
            update={"status": Status.not_assessed, "not_assessed_reason": reason}
        )

    status, hard, gates = _base(criterion, facts)
    if (
        status in {Status.met, Status.flagged}
        and criterion.window_days is not None
        and facts.document_date is not None
        and facts.document_date < facts.as_of - timedelta(days=criterion.window_days)
    ):
        status, gates = Status.stale, (*gates, "PQC-15")
    value = facts.observed_value
    evidence = facts.evidence_ids
    if facts.unverified and not hard:
        status, gates, value, evidence = Status.unverified, (*gates, "PQ-8"), None, ()
    if facts.conflict:
        status, gates, hard = Status.conflicting, (*gates, "PQ-3"), False
        value = None
    flags = ()
    if facts.stated_mismatch:
        if status == Status.met:
            status = Status.flagged
        gates, flags = (*gates, "PQ-7"), ("stated figure unreconciled",)
    return CriterionEval(
        criterion_id=criterion.criterion_id,
        status=status,
        observed_value=value,
        evidence_ids=evidence,
        evidence_rank=facts.evidence_rank,
        expires_on=facts.expires_on,
        hard_failure=hard,
        flags=flags,
        rule_ids=(pqc, *gates),
    )


def check_identity(
    identity_status: IdentityStatus | None,
    *,
    identifier_agreement: bool,
    name_score: Decimal | None,
    name_strong: Decimal,
    inactive: bool,
) -> CriterionEval:
    if identity_status == IdentityStatus.CONFLICT or (
        not identifier_agreement and (name_score is None or name_score < name_strong)
    ):
        return CriterionEval(
            criterion_id="PQC-01",
            status=Status.conflicting,
            rule_ids=("PQC-01", "PQ-3"),
        )
    return CriterionEval(
        criterion_id="PQC-01",
        status=Status.flagged if inactive else Status.met,
        rule_ids=("PQC-01",),
    )
