"""Deployment seams of the coordinator (A12). Core defines every type here and never imports
`amber.deployment`; the private-deployment runtime implements `DeploymentHooks` and the
composition root passes it to `Coordinator(hooks=)`. `NoDeploymentHooks` keeps the A8 behaviour.

Run ids handed to `run_started` / `run_ended` are every id that can appear in an egress
CallIntent: the coordinator's root run, each node run, the reviewer rule-pack context and each
follow-up child run. `run_ended` is always called once for a started id, also when the run fails
or is cancelled.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from amber.core.contract.envelope import Access, Envelope, ErrorItem, ModelRuntime, Request
from amber.core.coordinator.controls import ControlCommand
from amber.core.specialist import EventHandle, ProfileView

__all__ = ["DeploymentHooks", "NoDeploymentHooks", "RunFacts", "SwitchOutcome", "apply_facts"]


@dataclass(frozen=True)
class RunFacts:
    """What the deployment knows about a set of runs; None leaves the envelope's value as is."""

    egress_log_ref: str | None
    """`egresslog:<first_seq>-<last_seq>`, None if the runs wrote no egress rows."""
    weights_sha256: str | None
    """Verified hash of the LOCAL model the runs used, None if none."""
    model_runtime: ModelRuntime | None
    """What the runs used (None = leave as is)."""


@dataclass(frozen=True)
class SwitchOutcome:
    detail: Mapping[str, Any] | None = None
    """Accepted: returned as the control detail (e.g. {"state": "awaiting_host_restart"})."""
    refusal: str | None = None
    """Refused: the coordinator rejects the control with this reason."""


class DeploymentHooks(Protocol):
    def admit_run(
        self,
        request: Request,
        profile: ProfileView,
        run_id: str,
        *,
        entry_specialist: str | None = None,
    ) -> ErrorItem | None:
        """Before a run starts. `entry_specialist` is the specialist of the run's first node
        (a `Request` names none), so a rule can treat a run that enters through a code-only tool
        differently; `admit_node` still sees every node."""
        ...

    def admit_node(
        self, request: Request, profile: ProfileView, specialist: str, tool: str, run_id: str
    ) -> ErrorItem | None:
        """Before each node, handoff, review and follow-up child nodes included; `request`
        carries the node's task. An error means the node does not run."""
        ...

    def narrow_access(self, specialist: str, access: Access) -> Access: ...
    def run_started(self, run_id: str, request: Request, events: EventHandle | None) -> None: ...
    async def run_ended(self, run_id: str) -> None: ...
    def run_facts(self, run_ids: Sequence[str]) -> RunFacts: ...
    def guard_envelope(self, env: Envelope, profile: ProfileView) -> Envelope: ...
    def refuse_control(self, cmd: ControlCommand, actor: str) -> str | None: ...
    async def switch_profile(self, args: Mapping[str, Any], actor: str) -> SwitchOutcome | None: ...


class NoDeploymentHooks:
    """A8 behaviour: admit every run, leave access and envelopes unchanged, overwrite nothing,
    refuse no control, and let the coordinator switch profiles in process."""

    def admit_run(
        self,
        request: Request,
        profile: ProfileView,
        run_id: str,
        *,
        entry_specialist: str | None = None,
    ) -> ErrorItem | None:
        return None

    def admit_node(
        self, request: Request, profile: ProfileView, specialist: str, tool: str, run_id: str
    ) -> ErrorItem | None:
        return None

    def narrow_access(self, specialist: str, access: Access) -> Access:
        return access

    def run_started(self, run_id: str, request: Request, events: EventHandle | None) -> None:
        return None

    async def run_ended(self, run_id: str) -> None:
        return None

    def run_facts(self, run_ids: Sequence[str]) -> RunFacts:
        return RunFacts(egress_log_ref=None, weights_sha256=None, model_runtime=None)

    def guard_envelope(self, env: Envelope, profile: ProfileView) -> Envelope:
        return env

    def refuse_control(self, cmd: ControlCommand, actor: str) -> str | None:
        return None

    async def switch_profile(self, args: Mapping[str, Any], actor: str) -> SwitchOutcome | None:
        return None


def apply_facts(env: Envelope, facts: RunFacts) -> Envelope:
    """The envelope with each non-None fact stamped on it."""
    run: dict[str, Any] = {}
    if facts.egress_log_ref is not None:
        run["egress_log_ref"] = facts.egress_log_ref
    if facts.weights_sha256 is not None:
        run["weights_sha256"] = facts.weights_sha256
    update: dict[str, Any] = {}
    if run:
        update["run"] = env.run.model_copy(update=run)
    if facts.model_runtime is not None:
        update["model_runtime"] = facts.model_runtime
    return env.model_copy(update=update) if update else env
