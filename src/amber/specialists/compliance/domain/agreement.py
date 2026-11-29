from decimal import Decimal

from amber.core.contract.tasks.compliance import RequiredValue


def score(samples: list[RequiredValue], tol: Decimal) -> Decimal:
    if tol < 0:
        raise ValueError("tolerance cannot be negative")
    if not samples:
        raise ValueError("at least one sample is required")
    best = max(sum(_equal(sample, candidate, tol) for sample in samples) for candidate in samples)
    return Decimal(best) / Decimal(len(samples))


def _equal(left: RequiredValue, right: RequiredValue, tol: Decimal) -> bool:
    if isinstance(left, Decimal) and isinstance(right, Decimal):
        return abs(left - right) <= tol
    return left == right
