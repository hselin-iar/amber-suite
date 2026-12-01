"""Two-pass extract-then-claim (DOC3-overall §3.6 `two_pass.py`; DOC2-overall §2.3).

Pass 1 collects evidence: the model calls read-only tools and `cite`, and each cited `Evidence`
lands in the unit's evidence ledger. Pass 2 makes claims that reference pass-1 `evidence_id`s
only. A claim without evidence ids, or citing an id the ledger does not hold (an id the model
invented), is dropped here, in code, before the verifier sees it.

This module holds the pass-2 claim models and the screening. `AgentLoop` (loop.py) runs both
passes; a specialist may give its own claim model (a subclass of `AgentClaim`) in its
`AgentSpec`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from amber.core.contract.base import OpenModel
from amber.core.contract.evidence import Evidence
from amber.core.verifier.checks import Claim

__all__ = [
    "AgentClaim",
    "ClaimSet",
    "DroppedClaim",
    "evidence_brief",
    "screen_claim",
    "screen_claims",
    "verifier_claim",
]


class AgentClaim(OpenModel):
    """One pass-2 claim. `value` is the value as the cited quote states it (numbers as text);
    `kind="judgment"` claims also go to the V5 checker hook after V1-V4."""

    claim_id: str
    statement: str
    field: str | None = None
    value: str | None = None
    unit: str | None = None
    kind: Literal["extraction", "judgment"] = "extraction"
    evidence_ids: list[str]


class ClaimSet(OpenModel):
    """The pass-2 response: every claim the model makes from the pass-1 evidence."""

    claims: list[AgentClaim]


@dataclass(frozen=True)
class DroppedClaim:
    claim_id: str
    reason: str


def screen_claim(claim: AgentClaim, ledger: Mapping[str, Evidence]) -> str | None:
    """Why the claim must be dropped before verification, or None to keep it."""
    if not claim.evidence_ids:
        return "the claim cites no evidence"
    unknown = [e for e in claim.evidence_ids if e not in ledger]
    if unknown:
        return f"the claim cites evidence not collected in pass 1: {', '.join(unknown)}"
    return None


def screen_claims(
    claims: Sequence[AgentClaim], ledger: Mapping[str, Evidence]
) -> tuple[list[AgentClaim], list[DroppedClaim]]:
    """Keep claims whose every evidence id was cited in pass 1; drop the rest (and repeats of
    a claim id, which would make repairs ambiguous)."""
    kept: list[AgentClaim] = []
    dropped: list[DroppedClaim] = []
    seen: set[str] = set()
    for claim in claims:
        if claim.claim_id in seen:
            dropped.append(DroppedClaim(claim.claim_id, "the claim id is repeated"))
            continue
        seen.add(claim.claim_id)
        reason = screen_claim(claim, ledger)
        if reason is None:
            kept.append(claim)
        else:
            dropped.append(DroppedClaim(claim.claim_id, reason))
    return kept, dropped


def evidence_brief(ledger: Mapping[str, Evidence]) -> list[dict[str, Any]]:
    """What pass 2 sees of the pass-1 evidence: ids, where, and the verbatim quote."""
    brief: list[dict[str, Any]] = []
    for ev in ledger.values():
        brief.append(
            {
                "evidence_id": ev.evidence_id,
                "document_id": ev.document_id,
                "page": ev.locator.page if ev.locator is not None else None,
                "quote": ev.quote,
                "claim_supported": ev.claim_supported,
            }
        )
    return brief


def verifier_claim(claim: AgentClaim) -> Claim:
    """The verifier's view of a claim: the value V3 compares against the quote."""
    return Claim(value=claim.value, unit=claim.unit, field=claim.field, claim_id=claim.claim_id)
