from decimal import Decimal

from amber.specialists.compliance.domain.extraction import is_unverified
from amber.specialists.compliance.models import ClaimRecord
from amber.specialists.compliance.rules.ids import SC_8, SC_16


def apply_sc8(claims: list[ClaimRecord], agreement_min: Decimal) -> list[ClaimRecord]:
    return [
        claim.model_copy(update={"unverified": True})
        if is_unverified(claim, agreement_min)
        else claim
        for claim in claims
    ]


def apply_sc16(
    claims: list[ClaimRecord], failed_claim_ids: set[str]
) -> list[ClaimRecord]:
    return [
        claim.model_copy(update={"unverified": True})
        if claim.claim_id in failed_claim_ids
        else claim
        for claim in claims
    ]


def rule_ids() -> tuple[str, str]:
    return SC_8, SC_16
