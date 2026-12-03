"""Turn verified, vendor-bound prepass citations into assessment facts."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal

from amber.core.contract import DataClass, Evidence, EvidenceSide
from amber.core.contract.tasks.prequal import CriterionTemplate, EmrIssuer, EvidenceRank, VendorRef
from amber.core.evidence import CiteError
from amber.core.specialist import RunContext
from amber.specialists.prequal.domain.dates import parse_date
from amber.specialists.prequal.domain.money import parse_money
from amber.specialists.prequal.models import Criterion
from amber.specialists.prequal.prepass.anchors import FieldCandidate
from amber.specialists.prequal.prepass.policy_rows import PolicyLine, PolicyRow, insurance_line
from amber.specialists.prequal.prepass.runner import PrepassResult
from amber.specialists.prequal.rules.criteria import CriterionFacts


def _verified_citation(ctx: RunContext, field: FieldCandidate) -> Evidence | None:
    try:
        evidence = ctx.docs.cite(
            field.document_id,
            field.locator,
            field.raw_text,
            side=EvidenceSide.CLAIM,
            claim_supported=field.field,
        )
    except CiteError:
        return None
    if evidence.data_class == DataClass.PRICE or not ctx.verifier.verify(evidence).verified:
        return None
    return evidence.model_copy(update={"verified": True})


def _usd_amount(text: str) -> Decimal | None:
    if not text.strip().upper().startswith(("USD", "$")):
        return None
    amount = parse_money(text, "us")
    if amount.currency == "USD" and amount.value is not None and amount.value >= 0:
        return amount.value
    return None


def _name(text: str) -> str:
    return " ".join(text.casefold().split())


def certificate_facts(
    ctx: RunContext,
    vendor: VendorRef,
    criterion: Criterion,
    prepasses: Sequence[PrepassResult],
    as_of: date,
) -> tuple[CriterionFacts, tuple[Evidence, ...]]:
    empty = CriterionFacts(as_of=as_of)
    if (
        criterion.template
        not in {
            CriterionTemplate.insurance_dates,
            CriterionTemplate.wc_active,
            CriterionTemplate.insurance_limit,
            CriterionTemplate.additional_insured,
        }
        or not vendor.legal_name
    ):
        return empty, ()

    limit = criterion.template == CriterionTemplate.insurance_limit
    additional_insured = criterion.template == CriterionTemplate.additional_insured
    policy_line = criterion.policy_line
    if limit and (criterion.unit != "USD" or policy_line is None):
        return empty, ()
    if criterion.template == CriterionTemplate.wc_active:
        policy_line = "wc_el"
    if additional_insured and (
        policy_line is None
        or criterion.parameter != "insurance.require_ai_endorsement"
        or criterion.threshold is not True
    ):
        return empty, ()
    name = _name(vendor.legal_name)
    values: set[date | Decimal | str] = set()
    citations: dict[str, Evidence] = {}
    endorsements: dict[tuple[date, date, bool], tuple[Evidence, ...]] = {}
    for prepass in prepasses:
        if prepass.quarantined or prepass.form_family != "coi_liability_cert":
            continue
        identities = [field for field in prepass.candidates if field.field == "insured_name"]
        if not identities or any(_name(field.raw_text) != name for field in identities):
            continue
        identity = _verified_citation(ctx, identities[0])
        if identity is None:
            continue
        policy_row = None
        if policy_line is None:
            fields = [
                (field, None, None)
                for field in prepass.candidates
                if field.field == "policy_expiration"
            ]
        else:
            rows = [row for row in prepass.policy_rows if row.policy_line == policy_line]
            if len(rows) > 1:
                return empty.model_copy(update={"unverified": True}), ()
            if limit:
                parameter = criterion.parameter.removeprefix("insurance.")
                fields = [
                    (row.limits[parameter], row.label, None)
                    for row in rows
                    if parameter in row.limits
                ]
            elif additional_insured:
                policy_row = rows[0] if rows else None
                fields = [
                    (row.additional_insured, row.label, None)
                    for row in rows
                    if row.additional_insured is not None
                ]
            else:
                fields = [(row.expiration, row.label, row.date_format) for row in rows]
        for field, label, date_format in fields:
            if additional_insured:
                value = "claimed on certificate"
            elif limit:
                value = _usd_amount(field.raw_text)
            else:
                value = parse_date(field.raw_text, "unknown", date_format).value
            if value is None:
                continue
            evidence = _verified_citation(ctx, field)
            if evidence is None:
                continue
            if label is not None:
                line_evidence = _verified_citation(ctx, label)
                if line_evidence is None:
                    continue
                citations[line_evidence.evidence_id] = line_evidence
            values.add(value)
            citations[identity.evidence_id] = identity
            citations[evidence.evidence_id] = evidence
            if policy_row is not None:
                endorsements.update(
                    _matching_endorsements(ctx, prepass, policy_row, prepasses, name, as_of)
                )

    if len(endorsements) == 1:
        (effective, expiry, conditional), endorsement_evidence = next(iter(endorsements.items()))
        citations.update((item.evidence_id, item) for item in endorsement_evidence)
        return (
            CriterionFacts(
                as_of=as_of,
                observed_value=(
                    "named endorsement has an unresolved condition"
                    if conditional
                    else "named endorsement on file"
                ),
                document_date=effective,
                expires_on=expiry,
                requires_endorsement=True,
                has_endorsement=not conditional,
                evidence_ids=tuple(sorted(citations)),
                evidence_rank=EvidenceRank.self_stated,
            ),
            tuple(citations.values()),
        )
    if not values:
        return empty, ()
    value = next(iter(values)) if len(values) == 1 else None
    return (
        CriterionFacts(
            as_of=as_of,
            observed_value=value if isinstance(value, (Decimal, str)) else None,
            expires_on=value if isinstance(value, date) else None,
            requires_endorsement=additional_insured,
            conflict=len(values) > 1,
            evidence_ids=tuple(sorted(citations)),
            evidence_rank=EvidenceRank.self_stated,
        ),
        tuple(citations.values()),
    )


def _unique_fields(prepass: PrepassResult, names: tuple[str, ...]) -> dict[str, FieldCandidate]:
    found: dict[str, FieldCandidate] = {}
    for name in names:
        candidates = [field for field in prepass.candidates if field.field == name]
        if len({_name(field.raw_text) for field in candidates}) != 1:
            return {}
        found[name] = candidates[0]
    return found


def _matching_endorsements(
    ctx: RunContext,
    certificate: PrepassResult,
    row: PolicyRow,
    prepasses: Sequence[PrepassResult],
    insured: str,
    as_of: date,
) -> dict[tuple[date, date, bool], tuple[Evidence, ...]]:
    holder = _unique_fields(certificate, ("certificate_holder",)).get("certificate_holder")
    end_of_policy = parse_date(row.expiration.raw_text, "unknown", row.date_format).value
    if holder is None or row.number is None or end_of_policy is None or end_of_policy < as_of:
        return {}
    certificate_evidence = tuple(
        _verified_citation(ctx, field) for field in (holder, row.number, row.expiration)
    )
    if any(item is None for item in certificate_evidence):
        return {}
    matches: dict[tuple[date, date, bool], tuple[Evidence, ...]] = {}
    for prepass in prepasses:
        endorsement = prepass.endorsement
        if prepass.quarantined or endorsement is None:
            continue
        if (
            _name(endorsement.insured.raw_text) != insured
            or _name(endorsement.holder.raw_text) != _name(holder.raw_text)
            or endorsement.policy_number.raw_text.strip() != row.number.raw_text.strip()
            or insurance_line(endorsement.policy_type.raw_text) != row.policy_line
        ):
            continue
        effective = parse_date(endorsement.effective.raw_text, "unknown", None).value
        expiration = parse_date(endorsement.expiration.raw_text, "unknown", None).value
        if effective is None or expiration is None or not effective <= as_of <= expiration:
            continue
        cites = tuple(
            _verified_citation(ctx, field)
            for field in (
                endorsement.insured,
                endorsement.policy_number,
                endorsement.policy_type,
                endorsement.holder,
                endorsement.effective,
                endorsement.expiration,
                endorsement.grant,
                *((endorsement.condition,) if endorsement.condition is not None else ()),
            )
        )
        if any(item is None for item in cites):
            continue
        conditional = endorsement.condition is not None
        contract_citations: tuple[Evidence, ...] = ()
        if (
            endorsement.condition is not None
            and _name(endorsement.condition.raw_text)
            == "coverage applies only when a written contract is in effect."
        ):
            contract = _active_contract(ctx, prepasses, insured, holder.raw_text, as_of)
            if contract is not None:
                contract_start, contract_end, contract_citations = contract
                effective = max(effective, contract_start)
                expiration = min(expiration, contract_end)
                conditional = False
        matches[(effective, min(expiration, end_of_policy), conditional)] = tuple(
            item
            for item in (*certificate_evidence, *cites, *contract_citations)
            if item is not None
        )
    return matches


def _active_contract(
    ctx: RunContext,
    prepasses: Sequence[PrepassResult],
    insured: str,
    holder: str,
    as_of: date,
) -> tuple[date, date, tuple[Evidence, ...]] | None:
    matches: dict[tuple[date, date], tuple[Evidence, ...]] = {}
    for prepass in prepasses:
        contract = prepass.executed_contract
        if prepass.quarantined or contract is None:
            continue
        if (
            contract.project_id.raw_text.strip() != ctx.request.project_id
            or _name(contract.contractor.raw_text) != insured
            or _name(contract.owner.raw_text) != _name(holder)
        ):
            continue
        start = parse_date(contract.effective.raw_text, "unknown", None).value
        end = parse_date(contract.expiration.raw_text, "unknown", None).value
        if start is None or end is None or not start <= as_of <= end:
            continue
        citations = tuple(_verified_citation(ctx, field) for field in contract.fields())
        if any(item is None for item in citations):
            continue
        matches[(start, end)] = tuple(item for item in citations if item is not None)
    if len(matches) != 1:
        return None
    (start, end), citations = next(iter(matches.items()))
    return start, end, citations


@dataclass(frozen=True)
class CoverageCandidate:
    policy_line: PolicyLine | Literal["other"]
    trigger: Evidence
    row: Evidence | None
    identity: Evidence
    issue: Literal["claims_made_trigger", "per_project_aggregate_claimed", "description_mismatch"]


def coverage_candidates(
    ctx: RunContext,
    vendor: VendorRef,
    prepass: PrepassResult,
) -> tuple[CoverageCandidate, ...]:
    if prepass.quarantined or prepass.form_family != "coi_liability_cert" or not vendor.legal_name:
        return ()
    fields = _unique_fields(prepass, ("insured_name",))
    if not fields or _name(fields["insured_name"].raw_text) != _name(vendor.legal_name):
        return ()
    identity = _verified_citation(ctx, fields["insured_name"])
    if identity is None:
        return ()
    result: list[CoverageCandidate] = []
    project = _unique_fields(prepass, ("project_id",)).get("project_id")
    if project is not None and _name(project.raw_text) != _name(ctx.request.project_id):
        stated_project = _verified_citation(ctx, project)
        if stated_project is not None:
            result.append(
                CoverageCandidate("other", stated_project, None, identity, "description_mismatch")
            )
    for row in prepass.policy_rows:
        policy = _verified_citation(ctx, row.label)
        if policy is None:
            continue
        if row.coverage_trigger is not None:
            trigger = _verified_citation(ctx, row.coverage_trigger)
            if trigger is not None:
                result.append(
                    CoverageCandidate(
                        row.policy_line, trigger, policy, identity, "claims_made_trigger"
                    )
                )
        if row.per_project_aggregate is not None:
            claim = _verified_citation(ctx, row.per_project_aggregate)
            if claim is not None:
                result.append(
                    CoverageCandidate(
                        row.policy_line, claim, policy, identity, "per_project_aggregate_claimed"
                    )
                )
    return tuple(result)


def _capacity_facts(
    ctx: RunContext,
    vendor: VendorRef,
    criterion: Criterion,
    prepasses: Sequence[PrepassResult],
    as_of: date,
) -> tuple[CriterionFacts, tuple[Evidence, ...]]:
    empty = CriterionFacts(as_of=as_of)
    if vendor.legal_name is None or criterion.unit != "USD":
        return empty, ()
    limit_field = (
        "single_project_limit"
        if criterion.template == CriterionTemplate.bonding_single
        else "aggregate_limit"
    )
    recent: list[tuple[date, Decimal, bool, tuple[Evidence, ...]]] = []
    names = ("contractor_name", "letter_date", "issuer_role", limit_field)
    for prepass in prepasses:
        if prepass.quarantined or prepass.form_family != "surety_letter":
            continue
        fields = _unique_fields(prepass, names)
        if not fields or _name(fields["contractor_name"].raw_text) != _name(vendor.legal_name):
            continue
        observed = _usd_amount(fields[limit_field].raw_text)
        issued = parse_date(fields["letter_date"].raw_text, "unknown", None).value
        role = _name(fields["issuer_role"].raw_text)
        if observed is None or issued is None or issued > as_of or role not in {"broker", "surety"}:
            continue
        evidence = tuple(
            citation
            for field in fields.values()
            if (citation := _verified_citation(ctx, field)) is not None
        )
        if len(evidence) == len(names):
            recent.append((issued, observed, role == "broker", evidence))
    if not recent:
        return empty, ()
    latest = max(row[0] for row in recent)
    current = [row for row in recent if row[0] == latest]
    amounts = {row[1] for row in current}
    citations = {citation.evidence_id: citation for row in current for citation in row[3]}
    return (
        CriterionFacts(
            as_of=as_of,
            observed_value=next(iter(amounts)) if len(amounts) == 1 else None,
            conflict=len(amounts) > 1,
            document_date=latest,
            broker_issued=any(row[2] for row in current),
            evidence_rank=EvidenceRank.self_stated,
            evidence_ids=tuple(sorted(citations)),
        ),
        tuple(citations.values()),
    )


@dataclass(frozen=True)
class VerifiedEmr:
    effective: date
    value: Decimal
    scope: str
    evidence: tuple[Evidence, ...]


def _emr_records(
    ctx: RunContext, vendor: VendorRef, prepasses: Sequence[PrepassResult], as_of: date
) -> tuple[VerifiedEmr, ...]:
    if not vendor.legal_name:
        return ()
    records: list[VerifiedEmr] = []
    names = ("contractor_name", "rating_effective_date", "emr_value", "emr_scope", "emr_issuer")
    issuers = {EmrIssuer.ncci, EmrIssuer.independent_bureau, EmrIssuer.monopolistic_state_fund}
    for prepass in prepasses:
        if prepass.quarantined or prepass.form_family not in {"emr_letter", "emr_worksheet"}:
            continue
        fields = _unique_fields(prepass, names)
        if not fields or _name(fields["contractor_name"].raw_text) != _name(vendor.legal_name):
            continue
        scope = _name(fields["emr_scope"].raw_text)
        issuer = _name(fields["emr_issuer"].raw_text).replace(" ", "_")
        effective = parse_date(fields["rating_effective_date"].raw_text, "unknown", None).value
        if scope not in {"interstate", "intrastate"} or issuer not in issuers:
            continue
        if effective is None or effective > as_of:
            continue
        try:
            value = Decimal(fields["emr_value"].raw_text.strip())
        except InvalidOperation:
            continue
        if not value.is_finite() or value < 0:
            continue
        evidence = tuple(
            citation
            for field in fields.values()
            if (citation := _verified_citation(ctx, field)) is not None
        )
        if len(evidence) == len(names):
            records.append(VerifiedEmr(effective, value, scope, evidence))
    return tuple(records)


def _emr_years(
    ctx: RunContext, vendor: VendorRef, prepasses: Sequence[PrepassResult], as_of: date
) -> tuple[CriterionFacts, tuple[Evidence, ...]]:
    records = _emr_records(ctx, vendor, prepasses, as_of)
    if not records:
        return CriterionFacts(as_of=as_of), ()
    years = sorted({row.effective.year for row in records}, reverse=True)
    consecutive: list[int] = []
    for year in years:
        if consecutive and year != consecutive[-1] - 1:
            break
        consecutive.append(year)
    latest = max(row.effective for row in records)
    citations = {citation.evidence_id: citation for row in records for citation in row.evidence}
    return (
        CriterionFacts(
            as_of=as_of,
            observed_value=Decimal(len(consecutive)),
            evidence_ids=tuple(sorted(citations)),
            evidence_rank=EvidenceRank.self_stated,
            document_date=latest,
        ),
        tuple(citations.values()),
    )


def form_facts(
    ctx: RunContext,
    vendor: VendorRef,
    criterion: Criterion,
    prepasses: Sequence[PrepassResult],
    as_of: date,
) -> tuple[CriterionFacts, tuple[Evidence, ...]]:
    if criterion.template in {
        CriterionTemplate.bonding_single,
        CriterionTemplate.bonding_aggregate,
    }:
        return _capacity_facts(ctx, vendor, criterion, prepasses, as_of)
    if criterion.template == CriterionTemplate.emr_years_present:
        return _emr_years(ctx, vendor, prepasses, as_of)
    return certificate_facts(ctx, vendor, criterion, prepasses, as_of)
