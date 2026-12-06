"""Envelope status and summary templates (DOC3-private_deployment §P.3.9). Pure.

Precedence: `error` is never decided here (it is raised and mapped at the boundary, e.g.
AUDIT_UNAVAILABLE). Then `blocked` when the request itself is refused or any finding is
`blocking` (check_profile / audit_run: a violation needs the IT/security owner; compare_runs:
only a PD-20 `parity_gap` is blocking). Then `partial` when a requested sub-check could not run
for a reason other than a configured skip. Otherwise `complete`, including when review-severity
findings such as `egress_blocked` or `anomaly_flag` exist. `abstained` and `needs_human` are not
used by these tools.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Final, Literal

from amber.core.contract.finding import Finding

if TYPE_CHECKING:
    from amber.core.agent.pipeline import CoreOutcome
    from amber.core.specialist import RunContext

__all__ = [
    "RULE_PACK_BASE",
    "DeploymentRules",
    "DeploymentStatus",
    "audit_summary",
    "check_summary",
    "compare_summary",
    "decide_envelope_status",
    "rule_pack_version",
]

RULE_PACK_BASE: Final = "PD-1.1"

DeploymentStatus = Literal["complete", "partial", "blocked"]


def decide_envelope_status(
    findings: Iterable[Finding],
    *,
    refused: bool = False,
    incomplete_checks: Sequence[str] = (),
    dropped_blocking: int = 0,
) -> DeploymentStatus:
    """`refused`: the request was refused (profile mismatch, unequal case sets, fingerprint
    mismatch, superseded manifest). `incomplete_checks`: ids of requested sub-checks that could
    not run (capture unreadable, unknown canary set); configured skips are not listed.
    `dropped_blocking`: blocking findings the verifier dropped (their severity still counts)."""
    if refused or dropped_blocking or any(f.severity == "blocking" for f in findings):
        return "blocked"
    if incomplete_checks:
        return "partial"
    return "complete"


def check_summary(blocking_count: int, checks_count: int, dropped_count: int = 0) -> str:
    """check_profile / compare_runs summary template. "No violations" is never used while a
    finding was dropped by the verifier (its result is unknown, not clean)."""
    if dropped_count:
        return (
            f"{blocking_count} blocking findings in {checks_count} checks run; "
            f"{dropped_count} findings dropped by the verifier."
        )
    if blocking_count == 0:
        return f"No violations found in the {checks_count} checks run."
    return f"{blocking_count} blocking findings in {checks_count} checks run."


def audit_summary(
    run_label: str,
    *,
    gated_calls: int,
    external: int,
    blocked: int,
    chain_ok: bool,
    first_bad_seq: int | None = None,
) -> str:
    """audit_run summary template; a broken chain names the first bad seq when known."""
    if chain_ok:
        chain = "Log chain intact."
    elif first_bad_seq is None:
        chain = "Log chain BROKEN."
    else:
        chain = f"Log chain BROKEN at seq {first_bad_seq}."
    return (
        f"Run {run_label} made {gated_calls} gated calls; {external} external, {blocked} blocked. "
        f"{chain}"
    )


def compare_summary(
    *,
    specialists: int,
    cells: int,
    review: int,
    blocking: int,
    pd20_specialists: Sequence[str],
    dropped: int = 0,
) -> str:
    """compare_runs summary template: a measured gap, never a claim that the runs match."""
    pd20 = (
        f"PD-20 fired for {', '.join(pd20_specialists)}."
        if pd20_specialists
        else "PD-20 did not fire."
    )
    text = (
        f"Measured gap over {specialists} specialists: {cells} cells, {review} flagged for "
        f"review, {blocking} blocking. {pd20}"
    )
    if dropped:
        text += f" {dropped} findings dropped by the verifier."
    return text


def rule_pack_version(config_hash: str | None) -> str:
    """`PD-1.1+<hash8>` of the deployment rule-pack config hash (§P.3.9); `PD-1.1` alone when
    no runtime (so no config) is bound."""
    if not config_hash:
        return RULE_PACK_BASE
    return f"{RULE_PACK_BASE}+{config_hash.removeprefix('sha256:')[:8]}"


class DeploymentRules:
    """The shell's rule stage for check tools: presets the status and the summary from the
    verified findings. A finding the verifier dropped keeps its severity: a dropped blocking
    finding (or one whose severity `outcome.data.severities` does not know) blocks the run; any
    other drop, or a requested sub-check that could not run (`outcome.data.incomplete`), keeps
    the run at least `partial`."""

    def __init__(self, version: str) -> None:
        self._version = version

    @property
    def version(self) -> str:
        return self._version

    def apply(self, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
        dropped = list(dict.fromkeys(outcome.verifier_dropped))
        severities: Mapping[str, str] = getattr(outcome.data, "severities", {})
        dropped_blocking = sum(severities.get(fid, "blocking") == "blocking" for fid in dropped)
        incomplete = [*getattr(outcome.data, "incomplete", ()), *dropped]
        outcome.status = decide_envelope_status(
            outcome.findings, incomplete_checks=incomplete, dropped_blocking=dropped_blocking
        )
        blocking = sum(f.severity == "blocking" for f in outcome.findings) + dropped_blocking
        ran = sum(c.result != "skipped" for c in outcome.checks_run)
        outcome.summary = check_summary(blocking, ran, len(dropped))
        return outcome
