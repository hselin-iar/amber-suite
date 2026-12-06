"""`core/coordinator/hooks.DeploymentHooks` over the deployment runtime (§P.3.7).

A composition root builds one per process with `deployment_hooks(rt, store=..., requests_dir=...)`,
passes it to `Coordinator(hooks=)` and awaits `refresh_posture()` at start and again within
`posture.hostfacts_max_age_s` (a private run is refused otherwise). Its `RunWiring.profile` must
return `rt.profile.view` for the active id (PD-19 compares `profile_hash`) and its gateway must
come from `core.wiring.build_llm_gateway(..., runtime=rt)` (model uses are recorded there).
"""

from __future__ import annotations

import hashlib
import itertools
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from amber.core.contract.envelope import (
    Access,
    CheckRun,
    Envelope,
    ErrorItem,
    ModelRuntime,
    Request,
    Review,
)
from amber.core.contract.ids import canonical_json, digest26, result_id
from amber.core.contract.registries import ErrorCode
from amber.core.contract.tasks.deployment import DecisionReason
from amber.core.coordinator.controls import ControlCommand
from amber.core.coordinator.hooks import RunFacts, SwitchOutcome
from amber.core.specialist import EventHandle, ProfileView
from amber.core.store.engine import Store
from amber.deployment import admission
from amber.deployment.config import PrivateCapabilities, load_private_capabilities
from amber.deployment.egress_types import SecurityEventRow
from amber.deployment.models import CheckResult
from amber.deployment.posture.runner import run_runtime_checks
from amber.deployment.profile import default_request_mode
from amber.deployment.profile_switch import (
    REQUESTS_DIR,
    ProfileRegistry,
    known_profiles,
    record_switch,
    static_check,
    validate_switch,
)
from amber.deployment.rules import pd
from amber.deployment.runtime import DeploymentRuntime, StoreDecisionSource
from amber.deployment.steps.check_profile import HOSTFACTS_MAX_AGE_KEY, runtime_inputs

__all__ = ["DeploymentCoordinatorHooks", "deployment_hooks"]

ALERT_ROLE = "integration_owner"
"""§P.6: who a withheld envelope is for."""
_SCANNER_FILES = {
    "PD-7": ("secret patterns", "config/deployment/secret_patterns.yaml"),
    "PD-11": ("canaries", "config/deployment/canaries"),
}


class DeploymentCoordinatorHooks:
    def __init__(
        self,
        rt: DeploymentRuntime,
        *,
        store: Store,
        requests_dir: Path,
        capabilities: PrivateCapabilities,
        posture: admission.PostureCache,
        check: Callable[[str], CheckResult],
    ) -> None:
        self.rt = rt
        self.posture = posture
        self._store = store
        self._requests_dir = requests_dir
        self._caps = capabilities
        self._check = check
        self._scopes: dict[str, str] = {}
        """run_id -> project_id, the home scope of the run's envelope (PD-11): set at admission
        and at `run_started`, taken by `guard_envelope` (after the run's `run_ended`)."""
        self._pd15_deferred: set[str] = set()
        """Runs that entered through a code-only `private_deployment` tool and so skipped the
        run-start PD-15 gate: each of their other nodes is gated by `admit_node`."""
        self._event_seq = itertools.count()

    async def refresh_posture(self) -> None:
        await self.posture.refresh()

    # --- admission -------------------------------------------------------------------------------

    def admit_run(
        self,
        request: Request,
        profile: ProfileView,
        run_id: str,
        *,
        entry_specialist: str | None = None,
    ) -> ErrorItem | None:
        self._scopes[run_id] = request.project_id
        verdict = admission.admit_scope(request, self.rt.guard.quarantined)
        if verdict.allowed:
            verdict = admission.admit_run(
                request, self.rt.profile, self.posture, self._caps, entry_specialist
            )
        if verdict.allowed:
            if (
                entry_specialist == admission.CAPABILITY_EXEMPT
                and self.rt.profile.file.kind == "private"
            ):
                self._pd15_deferred.add(run_id)
            return None
        if (
            verdict.reason is DecisionReason.PROFILE_MISMATCH
            and request.deployment_profile_id != profile.id
        ):
            return None  # the coordinator has already added its error (E11)
        if verdict.rule_id in ("PD-1", "PD-9"):
            self._record(verdict.rule_id, request.caller, "review", run_id)
        return ErrorItem(
            code=verdict.error_code or ErrorCode.POLICY_BLOCKED,
            message=verdict.message,
            field=verdict.field,
            retryable=False,
        )

    def admit_node(
        self, request: Request, profile: ProfileView, specialist: str, tool: str, run_id: str
    ) -> ErrorItem | None:
        verdict = admission.admit_scope(request, self.rt.guard.quarantined)
        if verdict.allowed:
            verdict = admission.admit_node(
                request,
                self.rt.profile,
                self._caps,
                specialist,
                tool,
                self.posture if run_id in self._pd15_deferred else None,
            )
        if verdict.allowed:
            return None
        if verdict.rule_id == "PD-9":
            self._record("PD-9", request.caller, "review", run_id)
        return ErrorItem(
            code=verdict.error_code or ErrorCode.POLICY_BLOCKED,
            message=verdict.message,
            field=verdict.field,
            retryable=False,
        )

    def narrow_access(self, specialist: str, access: Access) -> Access:
        if specialist == "private_deployment":
            return access.model_copy(update={"price_view": False})
        return access

    # --- runs ------------------------------------------------------------------------------------

    def run_started(self, run_id: str, request: Request, events: EventHandle | None) -> None:
        # node runs are never admitted by `admit_run`: their envelopes need a home scope too
        self._scopes[run_id] = request.project_id
        self.rt.runs.start(run_id, request.project_id, events=events)

    async def run_ended(self, run_id: str) -> None:
        self._pd15_deferred.discard(run_id)
        await self.rt.run_ended(run_id)

    def run_facts(self, run_ids: Sequence[str]) -> RunFacts:
        ranges = [r for r in map(self.rt.emitter.seq_range, run_ids) if r is not None]
        ref = (
            f"egresslog:{min(first for first, _ in ranges)}-{max(last for _, last in ranges)}"
            if ranges
            else None
        )
        uses = self.rt.model_uses.of(run_ids)
        if not uses:
            return RunFacts(egress_log_ref=ref, weights_sha256=None, model_runtime=None)
        local = [u.weights_sha256 for u in uses if u.entry.location == "LOCAL"]
        # one hash field: every LOCAL use verified, and all with the same weights
        hashes = set(local)
        sha = next(iter(hashes)) if len(hashes) == 1 else None
        shown = uses[0].entry  # CLOUD sorts first
        return RunFacts(
            egress_log_ref=ref,
            weights_sha256=sha,
            model_runtime=ModelRuntime(
                location=shown.location,
                provider=shown.provider,
                model=shown.model_id,
                version=shown.server_version,
            ),
        )

    # --- envelopes -------------------------------------------------------------------------------

    def guard_envelope(self, env: Envelope, profile: ProfileView) -> Envelope:
        env = self._skipped_scans(self._deliver_open_items(env))
        home_scope = self._scopes.pop(env.run.run_id, "")
        verdict = admission.guard_envelope(
            env,
            self.rt.profile,
            self.rt.scanner,
            # an unknown run has no home scope: every canary counts
            home_scope=home_scope,
        )
        if not verdict.block:
            return env
        rules = list(dict.fromkeys(rule for rule, _ in verdict.findings))
        if "PD-11" in rules:
            self.rt.guard.quarantine(home_scope)
        body = canonical_json(env.model_dump(mode="json"))
        payload_hash = "sha256:" + hashlib.sha256(body.encode()).hexdigest()
        for rule in rules:
            self._record(rule, env.specialist.id, "blocking", env.run.run_id, payload_hash)
        return self._withheld(env, rules, verdict.findings)

    def _deliver_open_items(self, env: Envelope) -> Envelope:
        have = {item.open_item_id for item in env.open_items}
        added = [i for i in self.rt.open_items(env.run.run_id) if i.open_item_id not in have]
        if not added:
            return env
        update: dict[str, Any] = {"open_items": [*env.open_items, *added]}
        if env.status == "complete" and any(i.blocking for i in added):
            update["status"] = "needs_human"
        return env.model_copy(update=update)

    def _skipped_scans(self, env: Envelope) -> Envelope:
        """A scan over placeholder sets proves nothing: say so on the envelope."""
        posture = self.rt.scanner_posture
        placeholder = {"PD-7": posture.secrets_placeholder, "PD-11": posture.canaries_placeholder}
        rows = [
            CheckRun(
                check_id=rule,
                result="skipped",
                location="envelope",
                message=f"{what} are placeholders or empty ({where}): envelope scan not effective",
            )
            for rule, (what, where) in _SCANNER_FILES.items()
            if placeholder[rule]
        ]
        rows = [r for r in rows if r not in env.checks_run]
        if not rows:
            return env
        return env.model_copy(update={"checks_run": [*env.checks_run, *rows]})

    def _withheld(
        self, env: Envelope, rules: list[str], findings: tuple[tuple[str, str], ...]
    ) -> Envelope:
        """A new `blocked` envelope keeping only ids, run facts and the guard's own open items:
        no findings, evidence, text or model claim from the withheld one."""
        named = ", ".join(rules)
        withheld = Envelope(
            schema_version=env.schema_version,
            request_id=env.request_id,
            correlation_id=env.correlation_id,
            result_id=result_id({"status": "blocked", "rules": rules}, {"replaces": env.result_id}),
            specialist=env.specialist,
            model_runtime=None,
            status="blocked",
            summary=f"Result withheld by the envelope guard ({named}).",
            findings=[],
            evidence=[],
            open_items=list(self.rt.open_items(env.run.run_id)),
            handoff_requests=[],
            assumptions=[],
            checks_run=[
                CheckRun(check_id=rule, result="fail", location="envelope", message=detail)
                for rule, detail in findings
            ],
            depends_on=[],
            as_of=None,
            valid_until=None,
            created_at=env.created_at,
            review=Review(status="REQUIRED", reviewer_role=ALERT_ROLE),
            errors=[
                ErrorItem(
                    code=ErrorCode.POLICY_BLOCKED,
                    message=f"{named}: result withheld",
                    field=None,
                    retryable=False,
                )
            ],
            run=env.run.model_copy(update={"budget_used": {}}),
        )
        return self._skipped_scans(withheld)

    # --- controls --------------------------------------------------------------------------------

    def refuse_control(self, cmd: ControlCommand, actor: str) -> str | None:
        key = pd.refuse_policy_edit(cmd.args)
        if key is None:
            return None
        self._record("PD-9", actor, "review", cmd.run_id)
        return f"PD-9: a control cannot carry {key!r}; policy changes are made by a person"

    async def switch_profile(self, args: Mapping[str, Any], actor: str) -> SwitchOutcome | None:
        target, typed = args.get("profile_id"), args.get("confirm")
        if not isinstance(target, str):
            return SwitchOutcome(refusal="OPERATOR_DENIED: switch_profile needs args.profile_id")
        verdict = validate_switch(
            target,
            typed if isinstance(typed, str) else None,
            actor,
            ProfileRegistry(self.rt.profile.file.kind, known_profiles(self.rt.config_root)),
            self._check,
        )
        if not verdict.accepted:
            return SwitchOutcome(refusal=f"OPERATOR_DENIED: {verdict.reason}")
        decision_id, refusal = await record_switch(
            verdict,
            actor=actor,
            now=self.rt.clock.now(),
            store=self._store,
            requests_dir=self._requests_dir,
        )
        if refusal is not None:
            return SwitchOutcome(refusal=refusal)
        return SwitchOutcome(
            detail={
                "state": "awaiting_host_restart",
                "target_profile_id": target,
                "decision_id": decision_id,
            }
        )

    # --- effects ---------------------------------------------------------------------------------

    def _record(
        self,
        rule_id: str,
        caller: str,
        severity: str,
        run_id: str | None,
        payload_hash: str | None = None,
    ) -> None:
        """A lost write raises here or at the next drain (the sink then stays failed, PD-5)."""
        ts = self.rt.clock.now()
        self.rt.security_events.record(
            SecurityEventRow(
                event_id="SE-"
                + digest26(
                    [rule_id, caller, run_id, ts.isoformat(), id(self), next(self._event_seq)]
                ),
                ts=ts,
                rule_id=rule_id,
                caller=caller,
                severity="blocking" if severity == "blocking" else "review",
                run_id=run_id,
                payload_hash=payload_hash,
            )
        )


def deployment_hooks(
    rt: DeploymentRuntime,
    *,
    store: Store,
    requests_dir: Path = REQUESTS_DIR,
    capabilities: PrivateCapabilities | None = None,
    posture: admission.PostureCache | None = None,
    check: Callable[[str], CheckResult] | None = None,
) -> DeploymentCoordinatorHooks:
    """The hooks of `rt` (module docstring). Defaults: the shipped capability list, a posture
    cache over RT-01..RT-12 and the static target-profile check."""
    if capabilities is None:
        capabilities = load_private_capabilities(
            rt.config_root / "deployment" / "private_capabilities.yaml"
        )
    if posture is None:
        posture = admission.PostureCache(
            lambda: run_runtime_checks(
                runtime_inputs(
                    rt,
                    now=rt.clock.now(),
                    request_mode=default_request_mode(rt.profile.file.web_mode),
                    snapshot_id=None,
                )
            ),
            rt.clock,
            float(rt.rulepack[HOSTFACTS_MAX_AGE_KEY]),
        )
    if check is None:
        check = static_check(rt.config_root, StoreDecisionSource(store), rt.clock.now)
    return DeploymentCoordinatorHooks(
        rt,
        store=store,
        requests_dir=requests_dir,
        capabilities=capabilities,
        posture=posture,
        check=check,
    )
