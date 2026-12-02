"""Turn verified, vendor-bound prepass citations into assessment facts."""

from collections.abc import Sequence
from datetime import date

from amber.core.contract import DataClass, Evidence
from amber.core.contract.tasks.prequal import CriterionTemplate, EvidenceRank, VendorRef
from amber.core.specialist import RunContext
from amber.specialists.prequal.domain.dates import parse_date
from amber.specialists.prequal.models import Criterion
from amber.specialists.prequal.prepass.anchors import FieldCandidate
from amber.specialists.prequal.prepass.runner import PrepassResult
from amber.specialists.prequal.rules.criteria import CriterionFacts


def _verified_citation(ctx: RunContext, field: FieldCandidate) -> Evidence | None:
    evidence = ctx.docs.cite(
        field.document_id,
        field.locator,
        field.raw_text,
        claim_supported=field.field,
    )
    if evidence.data_class == DataClass.PRICE or not ctx.verifier.verify(evidence).verified:
        return None
    return evidence.model_copy(update={"verified": True})


def certificate_facts(
    ctx: RunContext,
    vendor: VendorRef,
    criterion: Criterion,
    prepasses: Sequence[PrepassResult],
    as_of: date,
) -> tuple[CriterionFacts, tuple[Evidence, ...]]:
    empty = CriterionFacts(as_of=as_of)
    if (
        criterion.template != CriterionTemplate.insurance_dates
        or criterion.policy_line is not None
        or not vendor.legal_name
    ):
        return empty, ()

    name = " ".join(vendor.legal_name.casefold().split())
    dates: set[date] = set()
    citations: dict[str, Evidence] = {}
    for prepass in prepasses:
        if prepass.quarantined or prepass.form_family != "coi_liability_cert":
            continue
        identities = [field for field in prepass.candidates if field.field == "insured_name"]
        if not identities or any(
            " ".join(field.raw_text.casefold().split()) != name for field in identities
        ):
            continue
        identity = _verified_citation(ctx, identities[0])
        if identity is None:
            continue
        for field in prepass.candidates:
            if field.field != "policy_expiration":
                continue
            parsed = parse_date(field.raw_text, "unknown", None)
            evidence = _verified_citation(ctx, field) if parsed.value is not None else None
            if evidence is None or parsed.value is None:
                continue
            dates.add(parsed.value)
            citations[identity.evidence_id] = identity
            citations[evidence.evidence_id] = evidence

    if not dates:
        return empty, ()
    return (
        CriterionFacts(
            as_of=as_of,
            expires_on=next(iter(dates)) if len(dates) == 1 else None,
            conflict=len(dates) > 1,
            evidence_ids=tuple(sorted(citations)),
            evidence_rank=EvidenceRank.self_stated,
        ),
        tuple(citations.values()),
    )
