"""Internal (non-contract) types of `amber.deployment` (DOC3-private_deployment §P.1)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal

from amber.core.contract.registries import ErrorCode
from amber.core.contract.tasks.deployment import (
    AllowEntry,
    DecisionReason,
    ManifestEntry,
    ProfileView,
)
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


PostureCode = Literal["pass", "fail", "skipped"]
SkippedReason = Literal[
    "not_private_profile", "docker_desktop", "native_runtime", "tool_absent", "no_gpu_expected"
]
FactKind = Literal["profile", "probe", "hostfact"]
"""The system artefact kind a posture fact is cited as (`artefacts.ArtefactKind` subset)."""


@dataclass(frozen=True)
class PostureInputs:
    """What the RT checks read (§P.3.5). Built by `posture.runner` from the deployment runtime,
    the request and the process environment; tests build it directly over fixture files."""

    profile: LoadedProfile
    now: datetime
    probe_dir: Path
    hostfacts_dir: Path
    config_root: Path
    probe_max_age_s: float
    hostfacts_max_age_s: float
    required_env: Mapping[str, str]
    environ: Mapping[str, str]
    weights_verified: Callable[[str], bool]
    request_mode: str
    snapshot_id: str | None
    api_route_table: str | None = None
    """`/proc/net/route` of `api` itself; None when unavailable (non-Linux): RT-02 fails closed."""
    socket_guard_mode: str | None = None
    """Mode of the in-process socket hook (`strict` | `observe`); None when not installed."""


@dataclass(frozen=True)
class PostureResult:
    """One RT check outcome (`posture/rtNN_*.py`); becomes a `runtime_posture_check` finding.

    `source_text` is the canonical rendering of the facts read (enumerated values only: ids,
    counts, booleans, hostnames, file names), minted as a system artefact of `source_kind` and
    cited as the finding's evidence. `detail` is a machine code for `checks_run`."""

    check_id: str
    result: PostureCode
    detail: str
    source_kind: FactKind
    source_text: str
    evidence_kind: Literal["system_config", "system_log", "host_capture"] = "system_config"
    observed: Mapping[str, str | int | bool] = field(default_factory=dict[str, str | int | bool])
    skipped_reason: SkippedReason | None = None
    fresh_until: datetime | None = None
    stale: bool = False
    """A fact file read was older than its window: the finding's values are `stale` (§P.2.4)."""


# --- admission, envelope guard, profile switch (§P.3.7) -------------------------------------------


@dataclass(frozen=True)
class Admission:
    """`admission.admit_run` outcome."""

    allowed: bool
    rule_id: str | None = None
    """"PD-1" | "PD-9" | "PD-15" | "PD-20" | "PD-21"; None for E11 and the web mode."""
    reason: DecisionReason | None = None
    """None where the closed list has no reason (PD-9, PD-15, PD-21, SYS- ids)."""
    error_code: ErrorCode | None = None
    message: str = ""
    field: str | None = None


@dataclass(frozen=True)
class EnvelopeVerdict:
    """`admission.guard_envelope` outcome: `findings` are (rule_id, machine detail)."""

    findings: tuple[tuple[str, str], ...] = ()

    @property
    def block(self) -> bool:
        return bool(self.findings)


@dataclass(frozen=True)
class CheckResult:
    """The target-profile check a switch needs (PD-22)."""

    green: bool
    profile_hash: str | None
    detail: str


@dataclass(frozen=True)
class SwitchVerdict:
    accepted: bool
    reason: str
    """Why it was refused; "ok" when accepted."""
    target: str | None = None
    profile_hash: str | None = None
