from decimal import Decimal

from amber.specialists.compliance.models import ClaimRecord


def is_unverified(claim: ClaimRecord, agreement_min: Decimal) -> bool:
    if not Decimal(0) <= agreement_min <= Decimal(1):
        raise ValueError("agreement_min must be between zero and one")
    return (
        claim.unverified
        or claim.extraction_route in ("ocr", "vlm") and claim.agreement < agreement_min
    )


def rank_is_admissible(rank: int) -> bool:
    return 1 <= rank <= 6
