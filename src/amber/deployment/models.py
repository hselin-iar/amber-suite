"""Internal (non-contract) types of `amber.deployment` (DOC3-private_deployment §P.1)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from amber.core.contract.tasks.deployment import AllowEntry, ManifestEntry, ProfileView
from amber.deployment.config import ProfileFile


@dataclass(frozen=True)
class InvariantViolation:
    """One failed static check; becomes a `profile_invalid` finding (codes only, no content)."""

    violation_code: str
    """"INV-1".."INV-8" | "SCHEMA" | "RT-01"."""
    detail_code: str
    field_path: str | None = None
    """JSON pointer into the profile file."""


class ProfileInvalidError(ValueError):
    """The loader refuses a profile: refuse to start (§P.3.1)."""

    def __init__(self, violations: tuple[InvariantViolation, ...]) -> None:
        self.violations = violations
        super().__init__(
            "profile invalid: "
            + ", ".join(f"{v.violation_code}/{v.detail_code}" for v in violations)
        )


DecisionRefIssue = Literal[
    "unresolved",
    "not_policy_change",
    "wrong_change_kind",
    "not_a_named_human",
    "not_affirmed",
    "subject_mismatch",
]


@dataclass(frozen=True)
class DecisionRefResult:
    """RT-01 outcome for one `decision_ref` of the profile, an AllowEntry or a ModelEntry."""

    owner: str
    """"profile:<id>" | "allow:<entry_id>" | "model:<alias>"."""
    decision_ref: str
    issue: DecisionRefIssue | None
    """None: a policy_change decision by a named human, affirmative, about this subject."""


@dataclass(frozen=True)
class LoadedProfile:
    """`profile.load_profile` output: the file, its hash, the ProfileView and the effective
    allowlist (expired entries dropped)."""

    file: ProfileFile
    hash: str
    view: ProfileView
    effective_allowlist: tuple[AllowEntry, ...]
    expired_entries: tuple[str, ...] = ()
    decision_refs: tuple[DecisionRefResult, ...] = field(default=())

    @property
    def decision_refs_resolved(self) -> bool:
        return all(r.issue is None for r in self.decision_refs)


@dataclass(frozen=True)
class ManifestMatch:
    """The manifest entry that permits a CallIntent (PD-2)."""

    caller: str
    entry: ManifestEntry
    manifest_hash: str
