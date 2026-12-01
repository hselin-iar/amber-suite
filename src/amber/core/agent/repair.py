"""Located repair for pass-2 claims (DOC3-overall §3.4, §3.6 `repair.py`).

A claim whose evidence fails V1-V4 gets the verifier's located message back ("V3 failed: quote
says 15 s, claim says 10 s at D-1 p.14 bbox(...)") and may restate the claim. At most
`MAX_REPAIRS` repairs per claim; after that, or when no failed check is repairable, the loop
abstains for that claim. A repair never adds evidence: the restated claim may cite only pass-1
evidence ids.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from amber.core.contract.evidence import Evidence
from amber.core.verifier.repair import located, repair_message

__all__ = [
    "MAX_REPAIRS",
    "Failure",
    "RepairLedger",
    "failure_of",
    "repair_prompt",
]

MAX_REPAIRS = 2
"""Located repairs per claim (DOC3-overall §3.4); fixed by the contract, not a rule-pack value."""


@dataclass(frozen=True)
class Failure:
    """Why one cited evidence did not verify for a claim."""

    evidence_id: str
    message: str
    repairable: bool


def _check_items(checks: Mapping[str, Any]) -> list[tuple[str, str, str, bool]]:
    """(name, status, reason, repairable) per check, from model or dict check results."""
    items: list[tuple[str, str, str, bool]] = []
    for name, check in checks.items():
        if isinstance(check, Mapping):
            status = str(check.get("status", ""))  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
            reason = str(check.get("reason", ""))  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
            fixable = bool(check.get("repairable", False))  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
        else:
            status = str(getattr(check, "status", ""))
            reason = str(getattr(check, "reason", ""))
            fixable = bool(getattr(check, "repairable", False))
        items.append((str(name), status, reason, fixable))
    return items


def failure_of(result: Any, evidence: Evidence | None) -> Failure:
    """A located failure message for a verifier result that did not verify.

    Uses the first failed check (`V3 failed: <reason> at <where>`); falls back to the result's
    own message. `repairable` comes from the result, else from its failed checks.
    """
    evidence_id = str(getattr(result, "evidence_id", "") or "")
    checks: Mapping[str, Any] = getattr(result, "checks", None) or {}
    failed = [c for c in _check_items(checks) if c[1].lower().endswith("fail")]
    if failed and evidence is not None:
        name, _, reason, fixable = failed[0]
        message = repair_message(name, reason or "check failed", evidence)
    else:
        where = f" at {located(evidence)}" if evidence is not None else ""
        message = f"{getattr(result, 'message', 'verification failed')}{where}"
        fixable = True
    repairable = getattr(result, "repairable", None)
    if repairable is None:
        repairable = any(c[3] for c in failed) if failed else fixable
    return Failure(evidence_id, message, bool(repairable))


@dataclass
class RepairLedger:
    """Repairs spent per claim id; `can_repair` is false after `MAX_REPAIRS`."""

    spent: dict[str, int] = field(default_factory=lambda: {})

    def used(self, claim_id: str) -> int:
        return self.spent.get(claim_id, 0)

    def can_repair(self, claim_id: str) -> bool:
        return self.used(claim_id) < MAX_REPAIRS

    def charge(self, claim_id: str) -> int:
        self.spent[claim_id] = self.used(claim_id) + 1
        return self.spent[claim_id]


def repair_prompt(claim_json: str, failures: Sequence[Failure]) -> str:
    """The user turn of one repair: the located failures and what may change."""
    lines = "\n".join(f"- {f.message}" for f in failures)
    return (
        "The claim below did not verify against its cited evidence:\n"
        f"{claim_json}\n"
        f"Verifier:\n{lines}\n"
        "Restate this one claim (same claim_id) so that it says exactly what the cited quote "
        "says, citing only evidence ids from the pass-1 list. If no pass-1 evidence supports "
        "it, return it with an empty evidence_ids list."
    )
