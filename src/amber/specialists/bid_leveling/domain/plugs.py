"""Plug bands (P2/P3) and deterministic plug basis validation (DOC3 §P.3.2, D18, X16)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

from amber.core.contract.tasks.bid_leveling import OwnerEstimateClass, PlugBasis

__all__ = ["BasisOutcome", "BasisRefs", "p2_band", "p3_peer_band", "validate_basis"]


@dataclass(frozen=True)
class BasisRefs:
    evidence_ids: tuple[str, ...] = ()
    decision_ref: str | None = None
    estimate_present: bool = True
    peer_count: int = 0


@dataclass(frozen=True)
class BasisOutcome:
    ok: bool
    reason: str | None = None


def p2_band(
    point: Decimal,
    est_class: OwnerEstimateClass,
    stated: tuple[Decimal, Decimal] | None,
    bands: Mapping[str, tuple[Decimal, Decimal]],
) -> tuple[Decimal, Decimal]:
    """Return [low, high] owner-estimate plug band; unknown class falls back to class_3."""
    if stated is not None:
        lo, hi = stated
        return (min(lo, hi), max(lo, hi))
    low_pct, high_pct = bands.get(est_class, bands["unknown"])
    return (point * (Decimal("1") + low_pct), point * (Decimal("1") + high_pct))


def p3_peer_band(peer_amounts: Sequence[Decimal]) -> tuple[Decimal, Decimal] | None:
    """Peer-priced band [min, max] when at least 2 peers priced the line; else None."""
    if len(peer_amounts) < 2:
        return None
    return (min(peer_amounts), max(peer_amounts))


def validate_basis(basis: PlugBasis, refs: BasisRefs) -> BasisOutcome:
    """Validate that proposed plug basis meets evidence, estimate, peer, or human requirements."""
    if basis == "P1_stated":
        if not refs.evidence_ids:
            return BasisOutcome(False, "P1_stated requires cited bid evidence")
        return BasisOutcome(True)
    if basis == "P2_owner_estimate":
        if not refs.estimate_present:
            return BasisOutcome(False, "P2_owner_estimate unavailable without estimate (X16)")
        return BasisOutcome(True)
    if basis == "P3_peer_priced":
        if refs.peer_count < 2:
            return BasisOutcome(False, "P3_peer_priced requires >= 2 peer bidders")
        return BasisOutcome(True)
    if not refs.decision_ref:
        return BasisOutcome(False, "P4_human requires a HumanDecision id (D18)")
    return BasisOutcome(True)
