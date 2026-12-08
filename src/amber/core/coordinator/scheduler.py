"""Runs a plan's nodes with asyncio, honouring depends_on, budgets and operator gates (§3.8).

One `LiveRun` per coordinator run (a call, or a follow-up child run). The loop starts every node
whose dependencies are done, unless the run is paused; when a node finishes it records the node
envelope, routes the node's handoff requests (`handoffs.route`) and gates them:

- gated (profile `handoff_gate: operator`, a Large run, or any follow-up): `handoff.requested`
  and a pending gate, released by `approve_handoff` / stopped by `deny_handoff`;
- otherwise: `handoff.scheduled` and a new node (same run) or a child run (follow-up, depth 1).

Selective orchestration (DOC2-overall §2.4): a Small plan runs one specialist, a Medium plan at
most three; a same-run handoff past that limit becomes an open item instead of a node.

The run ends when nothing is running and nothing runnable is left. Gates still pending then make
the package `needs_human` with one open item each: the operator decides, and re-calling the same
request_id resumes from the node ledger with no completed node repeated (DOC1 F3).

Budgets are per node: each node gets the run size's caps (DOC2 "<= 80 steps each" for Large);
`set_budget` changes them for in-flight and later nodes.

Every node is wrapped in the coordinator's own step (`step_name = "node:<tool>"`) with an
idempotency key over (request_id, specialist, tool, completed task); its envelope is kept in the
request's node ledger, so a re-call or a resume never runs a completed node twice.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any, Literal, Protocol, cast

from amber.core.agent.budget import Budget, BudgetHandle
from amber.core.agent.loop import pause_run as pause_agent_units
from amber.core.contract.base import SpecialistId, Status, TaskSize
from amber.core.contract.envelope import (
    Access,
    CheckRun,
    Envelope,
    ErrorItem,
    HandoffRequest,
    OpenItem,
    Request,
)
from amber.core.contract.events import BudgetRemaining
from amber.core.contract.ids import canonical_json, digest26
from amber.core.contract.registries import ErrorCode, OpenItemReason
from amber.core.coordinator.assemble import CoordinatorNotes
from amber.core.coordinator.handoffs import (
    AsOpenItem,
    CompletionSources,
    Dropped,
    FollowUp,
    HandoffLedger,
    LedgerEntry,
    SameRun,
    Source,
    complete_task,
    route,
)
from amber.core.coordinator.hooks import DeploymentHooks, apply_facts
from amber.core.coordinator.plans import CycleRejected, Node, Plan, node_id_for
from amber.core.coordinator.reviewer_trigger import (
    CHALLENGE_PAIRWISE,
    REVIEW_FINDINGS,
    REVIEWER,
    ProducedFinding,
    ReviewEffects,
    ReviewEffectsStore,
    RoundInfo,
    TriggerHit,
    apply_review_effects,
    clear_by_rerun,
    clears_target,
    complete_review_task,
    consistency_task,
    earlier_flags,
    evaluate_triggers,
    is_flag_finding,
    pairwise_tasks,
    planned_effects,
    readiness_caps,
    reviewer_enabled,
    round_for,
    sample_spot_checks,
)
from amber.core.errors import map_exception
from amber.core.events.emit import Emitter
from amber.core.events.reducer import NODE_STEP_PREFIX
from amber.core.specialist import BaseSpecialist, EventHandle, ProfileView, RunContext
from amber.core.specialist_answers import answer_schema as typed_answer_schema
from amber.core.store import output_hash
from amber.core.store.ledger import StepKey
from amber.core.wiring import RulePackView, RunEvents

if TYPE_CHECKING:
    from amber.core.coordinator.api import RunWiring

__all__ = [
    "MAX_SPECIALISTS",
    "Gate",
    "LiveRun",
    "RequestMemory",
    "Scheduler",
    "error_item",
    "gate_needed",
]

log = logging.getLogger(__name__)

MAX_SPECIALISTS: Mapping[TaskSize, int | None] = {"small": 1, "medium": 3, "large": None}
"""Specialists per plan by size. Basis: DOC2-overall §2.4 task sizing (Small: one specialist;
Medium: 2-3 specialists; Large: full chain)."""


# --- per-request memory (survives re-calls with the same request_id) ------------------------------


@dataclass
class RequestMemory:
    ledger: HandoffLedger = field(default_factory=HandoffLedger)
    nodes: dict[str, Envelope] = field(default_factory=lambda: {})
    """node idempotency key -> envelope of the completed node."""
    verdicts: dict[str, Literal["released", "denied"]] = field(default_factory=lambda: {})
    """handoff id -> the operator's verdict."""
    verdict_sources: dict[str, Literal["operator", "automatic"]] = field(default_factory=lambda: {})
    """handoff id -> whether resolved by an operator or automatic timeout."""
    calls: int = 0
    effects_applied: set[str] = field(default_factory=lambda: set[str]())
    """Reviewer node ids whose review effects were written (a replay re-applies the others)."""


# --- live run state -------------------------------------------------------------------------------


@dataclass
class Gate:
    handoff_id: str
    decision: SameRun | FollowUp
    source_node: str
    handoff: HandoffRequest
    verdict: Literal["released", "denied"] | None = None
    release_at: float | None = None
    deadline_iso: str | None = None
    decision_source: Literal["operator", "automatic"] | None = None


@dataclass
class LiveRun:
    run_id: str
    request: Request
    access: Access
    profile: ProfileView
    size: TaskSize
    caps: Budget
    emitter: Emitter
    memory: RequestMemory
    depth: int = 0
    parent_run_id: str | None = None
    parent_node_id: str | None = None
    follow_up_parent: SpecialistId | None = None
    root_request_id: str = ""
    """The request the caller sent (a follow-up child's gates are resumed by re-calling it)."""
    plan: Plan = field(default_factory=Plan)
    follow_ups: dict[str, FollowUp] = field(default_factory=lambda: {})
    """Node id -> the follow-up decision it runs as a child run."""
    node_handoff: dict[str, str] = field(default_factory=lambda: {})
    """node id -> handoff id that created it."""
    started_nodes: set[str] = field(default_factory=lambda: set())
    envelopes: dict[str, Envelope] = field(default_factory=lambda: {})
    budgets: dict[str, BudgetHandle] = field(default_factory=lambda: {})
    node_runs: dict[str, str] = field(default_factory=lambda: {})
    child_coordinator_runs: list[str] = field(default_factory=lambda: [])
    hook_runs: list[str] = field(default_factory=lambda: [])
    """Run ids of this run passed to `DeploymentHooks.run_started` (root, nodes, review rules)."""
    fact_runs: list[str] = field(default_factory=lambda: [])
    """Every run id whose facts belong to this run's package: `hook_runs`, the (also replayed)
    nodes' run ids and the same of each follow-up child."""
    child_runs: list[str] = field(default_factory=lambda: [])
    """The `fact_runs` of this run's follow-up children."""
    gates: dict[str, Gate] = field(default_factory=lambda: {})
    notes: CoordinatorNotes = field(default_factory=CoordinatorNotes)
    resumed: asyncio.Event = field(default_factory=asyncio.Event)
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    review_scheduled: bool = False
    """The coordinator's reviewer trigger ran for this run (once, after the producers)."""
    review_effects: list[ReviewEffects] = field(default_factory=lambda: [])
    finished: bool = False
    status: Status | None = None
    started_at: datetime | None = None
    entry_route: tuple[str, SpecialistId | None] | None = None
    turn_budget: BudgetHandle | None = None

    def __post_init__(self) -> None:
        self.resumed.set()

    @property
    def paused(self) -> bool:
        return not self.resumed.is_set()


HANDOFF_REVIEW_SECONDS = 5


def gate_needed(live: LiveRun, decision: SameRun | FollowUp) -> bool:
    """Operator gate: the profile says so, the run is Large, or it is a follow-up (§2.14)."""
    if live.profile.handoff_gate == "operator":
        return True
    return isinstance(decision, FollowUp) or live.size == "large"


def _fingerprint(task: Mapping[str, Any]) -> str:
    return digest26(canonical_json(dict(task)))


def _remaining(handle: BudgetHandle) -> dict[str, Any]:
    left = handle.remaining()
    return BudgetRemaining(tools=left.tools, tokens=left.tokens, cost=left.cost).model_dump(
        mode="json"
    )


class SpecialistFactory(Protocol):
    def __call__(self, cls: type[BaseSpecialist], /) -> BaseSpecialist: ...


# --- the scheduler --------------------------------------------------------------------------------


class Scheduler:
    """Executes one LiveRun to its end."""

    def __init__(
        self,
        *,
        registry: Mapping[str, type[BaseSpecialist]],
        wiring: RunWiring,
        completion: CompletionSources,
        factory: SpecialistFactory,
        hooks: DeploymentHooks,
        run_child: Callable[[LiveRun, Node, FollowUp], Any],
        review_store: Callable[[frozenset[str]], ReviewEffectsStore] | None = None,
    ) -> None:
        self._review_store = review_store
        self._registry = registry
        self._wiring = wiring
        self._completion = completion
        self._factory = factory
        self._hooks = hooks
        self._run_child = run_child

    # --- the loop ------------------------------------------------------------------------------

    async def execute(self, live: LiveRun) -> None:
        running: dict[str, asyncio.Task[Envelope]] = {}
        try:
            while True:
                if not live.paused:
                    self._release_gates(live)
                    for node in self._ready(live):
                        live.started_nodes.add(node.node_id)
                        refused = self._hooks.admit_node(
                            live.request.model_copy(update={"task": dict(node.task)}),
                            live.profile,
                            node.specialist,
                            node.tool,
                            live.run_id,
                        )
                        if refused is not None:
                            # no envelope: nodes depending on it never start
                            live.notes.errors.append(refused)
                            continue
                        running[node.node_id] = asyncio.create_task(self._run_node(live, node))
                deadlines = [
                    gate.release_at
                    for gate in live.gates.values()
                    if gate.verdict is None and gate.release_at is not None
                ]
                if not running and not live.paused and not deadlines:
                    if await self._schedule_review(live):
                        continue
                    break
                live.wake.clear()
                waiters: set[asyncio.Future[Any]] = set(running.values())
                wake = asyncio.ensure_future(live.wake.wait())
                waiters.add(wake)
                delay = (
                    max(0.0, min(deadlines) - asyncio.get_running_loop().time())
                    if deadlines and not live.paused
                    else None
                )
                done, _ = await asyncio.wait(
                    waiters, timeout=delay, return_when=asyncio.FIRST_COMPLETED
                )
                if wake not in done:
                    wake.cancel()
                for node_id, task in list(running.items()):
                    if task in done:
                        del running[node_id]
                        try:
                            env = task.result()
                        except Exception as exc:
                            # A coordinator-side failure around one node: recorded, the rest of
                            # the run goes on; nodes depending on it never start.
                            live.notes.errors.append(error_item(exc))
                            continue
                        self._finish_node(live, node_id, env)
                        if live.plan.nodes[node_id].specialist == REVIEWER:
                            # package notes always; store writes once per node (a replay
                            # whose writes landed does not write again)
                            try:
                                await self._apply_review(live, live.plan.nodes[node_id], env)
                            except Exception as exc:
                                # a failed review write is recorded; the run goes on and a
                                # re-call re-applies the replayed node's effects
                                live.notes.errors.append(error_item(exc))
        finally:
            for task in running.values():
                task.cancel()
        if live.turn_budget is not None and live.turn_budget.exhausted:
            for nid, node in live.plan.nodes.items():
                if nid not in live.started_nodes:
                    live.notes.checks.append(
                        CheckRun(
                            check_id="BUDGET_EXHAUSTED",
                            result="skipped",
                            location=nid,
                            message=(
                                f"Shared effort budget exhausted before running "
                                f"{node.specialist}.{node.tool}"
                            ),
                        )
                    )
        self._readiness_rows(live)
        self._close_gates(live)

    # --- reviewer trigger (DOC3-reviewer_challenger §P.3.6) -------------------------------------

    async def _schedule_review(self, live: LiveRun) -> bool:
        """Once per top-level run, after every producer node: evaluate TR-1..TR-5 and the TR-8
        sample over the package's findings and add `review_findings` nodes. Targets a sender
        already handed to the reviewer (TR-6) are not asked again. Returns True if nodes were
        added. With `reviewer.enabled` false (A2) the hits become `needs_human` open items."""
        if live.review_scheduled or live.depth != 0 or REVIEWER not in self._registry:
            return False
        live.review_scheduled = True
        produced = [
            ProducedFinding(live.plan.nodes[nid].specialist, f, env.result_id)
            for nid, env in live.envelopes.items()
            for f in env.findings
            if live.plan.nodes[nid].specialist != REVIEWER
        ]
        hits = evaluate_triggers(produced, live.size, live.profile)
        rules = await self._review_rules(live)
        rate = _spot_check_rate(rules.get("spot_check.rate"))
        if rate is None:
            live.notes.checks.append(
                CheckRun(
                    check_id="TR-8",
                    result="skipped",
                    location="spot_check.rate",
                    message=f"no valid spot_check.rate in the reviewer rule pack "
                    f"({rules.get('spot_check.rate')!r}): no spot checks sampled",
                )
            )
        else:
            # earlier `no_challenge_raised` targets of this run (sender-requested reviews)
            cleared = {
                t
                for nid, env in live.envelopes.items()
                if live.plan.nodes[nid].specialist == REVIEWER
                for f in env.findings
                if f.type == "no_challenge_raised"
                for t in f.target_finding_ids
            }
            sampled = sample_spot_checks(
                produced,
                rate,
                live.request.correlation_id,
                large=live.size == "large",
                min_one=rules.get("spot_check.min_one_large") is True,
                already_reviewed=cleared,
            )
            hits.extend(TriggerHit("TR-8", fid) for fid in sampled)
        asked: set[str] = set()
        for node in live.plan.nodes.values():
            if node.specialist == REVIEWER:
                sent = cast(list[Any], node.task.get("target_finding_ids") or [])
                asked.update(str(t) for t in sent)
        review = [h for h in hits if h.tool == REVIEW_FINDINGS and h.finding_id not in asked]
        extra = self._seam_tasks(live, hits, produced)
        if not review and not extra:
            return False
        if not reviewer_enabled(live.profile):
            # A2: the targets go to a person; the reviewer still runs its code-lane checks
            # (RC-13, RC-4, RC-8) and plans no model unit under the same flag
            for fid in sorted({h.finding_id for h in review}):
                live.notes.open_items.append(
                    _not_reviewed(fid, [h for h in review if h.finding_id == fid])
                )
        rounds: dict[RoundInfo, list[TriggerHit]] = {}
        store = self._store_for(live)
        rounds_max = int(rules["rounds.max"])  # no default in code: a missing value fails
        for h in review:
            info = (
                RoundInfo()
                if store is None
                else round_for(
                    store,
                    h.finding_id,
                    correlation_id=live.request.correlation_id,
                    rounds_max=rounds_max,
                    output_hash=_output_hash(live, h.finding_id),
                )
            )
            if info is None:
                live.notes.checks.append(
                    CheckRun(
                        check_id="RC-6",
                        result="skipped",
                        location=h.finding_id,
                        message="no further review round: the target already had "
                        f"{rounds_max} round(s), or is unchanged since its last round",
                    )
                )
                continue
            rounds.setdefault(info, []).append(h)
        tasks = [
            task
            for info, group in sorted(rounds.items(), key=lambda kv: kv[0].round_no)
            for task in complete_review_task(
                {},
                group,
                producers={},
                current_rubric=str(rules.get("rubric.current")),
                round_info=info,
            )
        ]
        planned = [(REVIEW_FINDINGS, t) for t in tasks] + extra
        if not planned:
            return False
        after = tuple(sorted(live.envelopes))
        for tool, task in planned:
            live.plan.add(Node(node_id_for(REVIEWER, tool, task), REVIEWER, tool, task, after))
        self.plan_event(live)
        return True

    def _seam_tasks(
        self, live: LiveRun, hits: list[TriggerHit], produced: list[ProducedFinding]
    ) -> list[tuple[str, dict[str, Any]]]:
        """TR-4 (`challenge_pairwise`) and TR-5 (`check_consistency`) tasks built from the
        producers' payloads; a comparison or finding a sender already asked about (TR-6) is
        not asked again. TR-4 is a model check, so `reviewer.enabled=false` skips it (A2)."""
        sent: set[str] = set()
        for node in live.plan.nodes.values():
            if node.specialist == REVIEWER and node.tool != REVIEW_FINDINGS:
                for key in ("comparison_finding_id", "finding_ids"):
                    value: Any = node.task.get(key)
                    items = cast(list[Any], value) if isinstance(value, list) else [value]
                    sent.update(str(v) for v in items if v)
        by_id = {p.finding.finding_id: p for p in produced}
        enabled = reviewer_enabled(live.profile)
        out: list[tuple[str, dict[str, Any]]] = []
        for h in hits:
            if h.tool == REVIEW_FINDINGS or h.finding_id in sent:
                continue
            if not enabled:
                # A2: the target goes to a person; RC-13 (code) still runs for TR-5
                live.notes.open_items.append(_not_reviewed(h.finding_id, [h]))
            p = by_id[h.finding_id]
            if h.tool == CHALLENGE_PAIRWISE:
                tasks = pairwise_tasks(p) if enabled else []
                why = "no driving line pair to compare, or the reviewer is disabled (A2)"
            else:
                one = consistency_task(p, produced)
                tasks = [] if one is None else [one]
                why = "no schedule_delivery_risk finding consumed it"
            if not tasks:
                live.notes.checks.append(
                    CheckRun(check_id=h.code, result="skipped", location=h.finding_id, message=why)
                )
                continue
            sent.add(h.finding_id)
            out.extend((h.tool, t) for t in tasks)
        return out

    async def _review_rules(self, live: LiveRun) -> Mapping[str, Any]:
        """The reviewer's rule pack as its run would see it (`ctx.rulepack` from the wiring)."""
        access = self._hooks.narrow_access(REVIEWER, live.access)
        request = live.request.model_copy(update={"task": {}, "access": access})
        emitter = live.emitter.child(specialist=REVIEWER)
        events = RunEvents(emitter.context, emitter.writer())
        run_id = "RUN-" + digest26([live.run_id, "review_rules"])
        self._hooks.run_started(run_id, request, events)
        live.hook_runs.append(run_id)
        try:
            ctx = self._wiring.context(
                request=request,
                specialist_id=REVIEWER,
                tool=REVIEW_FINDINGS,
                size=live.size,
                mode=self._wiring.mode(REVIEWER, live.profile),
                access=access,
                scope_ids=self._wiring.scopes(request, access),
                profile=live.profile,
                run_id=run_id,
                events=events,
                budget=BudgetHandle(live.caps, clock=self._wiring.clock, parent=live.turn_budget),
                follow_up_parent=None,
                depth=0,
            )
            pack: RulePackView = ctx.rulepack
            return pack.values
        finally:
            await end_run(self._hooks, live, run_id)

    def _store_for(self, live: LiveRun) -> ReviewEffectsStore | None:
        if self._review_store is None:
            return None
        return self._review_store(self._wiring.scopes(live.request, live.access))

    async def _apply_review(self, live: LiveRun, node: Node, env: Envelope) -> None:
        """RC-21/RC-5/RC-4/RC-6 and the rerun path after a reviewer envelope. The package notes
        (RC-5/RC-4 rows, summary strike, RC-6 escalation) are derived from the envelope on every
        call, so a re-call's package keeps them; the store writes and their events happen once
        per node (`RequestMemory.effects_applied`)."""
        if env.status == "error":
            return
        info = RoundInfo(
            int(node.task.get("round_no") or 1),
            cast(str | None, node.task.get("parent_correlation_id")),
        )
        # RC-6: a round-2 flag escalates only where an earlier round flagged the target too;
        # without a readable store that is unknown and every round-2 flag escalates
        earlier: set[str] | None = None
        reader = self._store_for(live) if info.round_no >= 2 else None
        if reader is not None:
            try:
                earlier = earlier_flags(env, reader, round_info=info)
            except Exception as exc:
                live.notes.errors.append(error_item(exc))
        fx = planned_effects(env, round_info=info, flagged_before=earlier)
        for t in fx.paused_items:
            live.notes.checks.append(
                CheckRun(
                    check_id="RC-5",
                    result="fail",
                    location=t,
                    message="item paused: a blocking reviewer flag waits for a person",
                )
            )
        for t in fx.struck_equivalence:
            live.notes.checks.append(
                CheckRun(
                    check_id="RC-4",
                    result="fail",
                    location=t,
                    message="equivalence wording struck from the package summary (one side "
                    "uncited)",
                )
            )
            live.notes.summary_notes.append(f"equivalence wording struck for {t}")
        escalations = [_escalation(t) for t in fx.escalated]
        live.notes.open_items.extend(escalations)
        if node.node_id in live.memory.effects_applied:
            live.review_effects.append(fx)
            return
        if self._review_store is None:
            live.notes.checks.append(
                CheckRun(
                    check_id="RC-21",
                    result="skipped",
                    location=env.result_id,
                    message="no review store wired: dispute_state and review links not written",
                )
            )
            return
        store = self._review_store(self._wiring.scopes(live.request, live.access))
        # the same escalation as the package notes above (no second store read)
        live.review_effects.append(
            await apply_review_effects(env, store, round_info=info, flagged_before=fx.escalated)
        )
        emitter = live.emitter.child(node_id=node.node_id, specialist=REVIEWER)
        for item in escalations:
            self._emit_open_item(emitter, item)
        if info.round_no >= 2:
            # a re-run of the producer clears its links only where this round released
            # `no_challenge_raised` for the target and no flag, and only the links of that
            # finding's check kind (an inconclusive round decides nothing and clears nothing)
            flagged = {
                t for f in env.findings if is_flag_finding(f.type) for t in f.target_finding_ids
            }
            cleared: dict[str, set[str]] = {}
            for f in env.findings:
                kind = f.payload.get("check_kind")
                if clears_target(f.type) and kind:
                    for t in f.target_finding_ids:
                        cleared.setdefault(t, set()).add(str(kind))
            reviewed = cast(list[str], node.task.get("target_finding_ids") or [])
            for t in reviewed:
                if t in flagged or t not in cleared:
                    continue
                before = {r.review_finding_id: r for r in store.links(t)}
                for rid in await clear_by_rerun(store, t, check_kinds=cleared[t]):
                    emitter.emit(
                        "finding.recomputed",
                        {
                            "finding_id": t,
                            "output_hash_before": before[rid].target_output_hash,
                            "output_hash_after": _output_hash(live, t) or "unknown",
                            "early_cutoff": False,
                        },
                    )
        live.memory.effects_applied.add(node.node_id)

    def _readiness_rows(self, live: LiveRun) -> None:
        """RC-15, once at assembly: one row per finding of the package with an open review
        link (read from the store; nothing written on the target)."""
        if self._review_store is None or REVIEWER not in self._registry:
            return
        store = self._review_store(self._wiring.scopes(live.request, live.access))
        findings = [f for e in live.envelopes.values() for f in e.findings]
        try:
            capped = readiness_caps(findings, store)
        except Exception as exc:
            live.notes.errors.append(error_item(exc))
            return
        for fid in capped:
            live.notes.checks.append(
                CheckRun(
                    check_id="RC-15",
                    result="fail",
                    location=fid,
                    message="open review link: band Check, not counted towards ready",
                )
            )

    def _ready(self, live: LiveRun) -> list[Node]:
        if live.turn_budget is not None and live.turn_budget.exhausted:
            return []
        out: list[Node] = []
        for node in live.plan.order():
            if node.node_id in live.started_nodes:
                continue
            if all(dep in live.envelopes for dep in node.depends_on):
                out.append(node)
        return out

    # --- one node ------------------------------------------------------------------------------

    async def _run_node(self, live: LiveRun, node: Node) -> Envelope:
        cls = self._registry[node.specialist]
        entry = cls.tools[node.tool]
        task = complete_task(
            node.task,
            entry.task_model,
            target=node.specialist,
            ledger=live.memory.ledger,
            sources=self._completion,
        )
        key = StepKey(
            live.request.request_id,
            node.specialist,
            NODE_STEP_PREFIX + node.tool,
            # The sender's task, not the completed one: completion grows as handoffs finish,
            # and a re-call must not re-run a completed node for that (recompute is staleness).
            _fingerprint(node.task),
        ).idempotency_key
        node_emitter = live.emitter.child(node_id=node.node_id, specialist=node.specialist)
        step = {"step_name": NODE_STEP_PREFIX + node.tool, "idempotency_key": key, "attempt": 1}
        done = live.memory.nodes.get(key)
        if done is not None:
            # Completed by an earlier call or before a pause: never run twice (F3).
            node_emitter.emit(
                "step.finished",
                {
                    **step,
                    "budget_used": {"tools": 0, "tokens": 0},
                    "budget_remaining": BudgetRemaining(
                        tools=live.caps.tools, tokens=live.caps.tokens, cost=live.caps.cost
                    ).model_dump(mode="json"),
                    "status": done.status,
                    "replayed": True,
                },
            )
            return done
        follow_up = live.follow_ups.get(node.node_id)
        if follow_up is not None:
            node_emitter.emit("step.started", step)
            env = await self._run_child(live, node, follow_up)
        else:
            node_emitter.emit("step.started", step)
            env = await self._run_specialist(live, node, task, node_emitter)
        # A follow-up child keeps its own node ledger (its gates may be released later), so the
        # parent never caches the child's package: a re-call re-enters the child, which replays.
        if env.status != "error" and follow_up is None:
            live.memory.nodes[key] = env
        used = env.run.budget_used
        node_emitter.emit(
            "step.finished",
            {
                **step,
                "budget_used": {
                    "tools": int(used.get("tools", 0) or 0),
                    "tokens": int(used.get("tokens", 0) or 0),
                },
                "budget_remaining": _remaining(live.budgets[node.node_id])
                if node.node_id in live.budgets
                else BudgetRemaining(
                    tools=live.caps.tools, tokens=live.caps.tokens, cost=live.caps.cost
                ).model_dump(mode="json"),
                "status": env.status,
            },
        )
        return env

    async def _run_specialist(
        self, live: LiveRun, node: Node, task: dict[str, Any], node_emitter: Emitter
    ) -> Envelope:
        cls = self._registry[node.specialist]
        access = self._hooks.narrow_access(node.specialist, live.access)
        node_request = live.request.model_copy(update={"task": task, "access": access})
        run_id = "RUN-" + digest26([live.run_id, node.node_id])
        live.node_runs[node.node_id] = run_id

        def changed(handle: BudgetHandle) -> None:
            node_emitter.emit("budget.changed", {"budget_remaining": _remaining(handle)})

        budget = BudgetHandle(
            live.caps, clock=self._wiring.clock, parent=live.turn_budget, on_change=changed
        )
        live.budgets[node.node_id] = budget
        agent_emitter = node_emitter.child(node_id=node.node_id, actor="agent", span=run_id)
        events: EventHandle = RunEvents(agent_emitter.context, agent_emitter.writer())
        self._hooks.run_started(run_id, node_request, events)
        live.hook_runs.append(run_id)
        try:
            scope_ids = self._wiring.scopes(node_request, access)
            ctx: RunContext = self._wiring.context(
                request=node_request,
                specialist_id=node.specialist,
                tool=node.tool,
                size=live.size,
                mode=self._wiring.mode(node.specialist, live.profile),
                access=access,
                scope_ids=scope_ids,
                profile=live.profile,
                run_id=run_id,
                events=events,
                budget=budget,
                follow_up_parent=live.follow_up_parent,
                depth=live.depth,
            )
            if live.paused:
                pause_agent_units(run_id)
            env = await self._factory(cls).run(node.tool, ctx.request, ctx)
        finally:
            live.budgets.pop(node.node_id, None)
            await end_run(self._hooks, live, run_id)
        env = apply_facts(env, self._hooks.run_facts([run_id]))
        env = self._hooks.guard_envelope(env, live.profile)
        recorder = getattr(self._wiring, "record_envelope", None)
        if recorder is not None:
            await recorder(node_request, access, env)
        return env

    # --- after a node --------------------------------------------------------------------------

    def _finish_node(self, live: LiveRun, node_id: str, env: Envelope) -> None:
        node = live.plan.nodes[node_id]
        live.envelopes[node_id] = env
        emitter = live.emitter.child(node_id=node_id, specialist=node.specialist)
        hid = live.node_handoff.get(node_id)
        if hid is not None:
            entry = live.memory.ledger.get(hid)
            if entry is not None and env.status != "error":
                entry.state, entry.result_id = "done", env.result_id
        for finding in env.findings:
            emitter.emit(
                "finding.emitted",
                {
                    "finding_id": finding.finding_id,
                    "finding_ref": f"{env.result_id}#{finding.finding_id}",
                    "producing_step_ids": [node_id],
                    "evidence_ids": list(finding.evidence_ids),
                },
            )
        for item in env.open_items:
            self._emit_open_item(emitter, item)
        source = Source(
            live.run_id,
            node_id,
            node.specialist,
            live.depth,
            env.result_id,
        )
        for handoff in env.handoff_requests:
            self._handoff(live, source, handoff, emitter)

    def _emit_open_item(self, emitter: Emitter, item: OpenItem) -> None:
        emitter.emit(
            "open_item.created",
            {
                "open_item_id": item.open_item_id,
                "reason_code": item.reason_code,
                "deadline": item.deadline,
                "answer_schema": item.answer_schema,
                "owner_role": item.owner_role,
                "blocking": item.blocking,
                "finding_ids": list(item.finding_ids),
            },
        )

    def _handoff(
        self, live: LiveRun, source: Source, handoff: HandoffRequest, emitter: Emitter
    ) -> None:
        decision = route(
            handoff,
            source=source,
            registry=self._registry,
            ledger=live.memory.ledger,
            sources=self._completion,
        )
        entry = live.memory.ledger.record(
            LedgerEntry(
                handoff_id=decision.handoff_id,
                source_specialist=source.specialist,
                source_node=source.node_id,
                reason_code=handoff.reason_code,
                target=handoff.target_specialist,
                tool=handoff.tool,
                mode=handoff.mode,
                caller_finding_ids=list(handoff.finding_ids),
            )
        )
        payload: dict[str, Any] = {
            "target_specialist": handoff.target_specialist,
            "tool": handoff.tool,
            "reason_code": handoff.reason_code,
            "mode": handoff.mode,
        }
        edge_id = "E-" + digest26([source.node_id, decision.handoff_id])
        if live.turn_budget is not None and live.turn_budget.exhausted:
            entry.state = "dropped"
            live.notes.checks.append(
                CheckRun(
                    check_id="BUDGET_EXHAUSTED",
                    result="skipped",
                    location=decision.handoff_id,
                    message=(
                        f"Shared effort budget exhausted before handoff to "
                        f"{handoff.target_specialist}.{handoff.tool}"
                    ),
                )
            )
            return
        timely = (
            live.turn_budget is not None
            and isinstance(decision, (SameRun, FollowUp))
            and (not isinstance(decision, SameRun) or self._fits_size(live, decision))
            and decision.handoff_id not in live.memory.verdicts
        )
        deadline_iso: str | None = None
        if timely:
            deadline_iso = (
                self._wiring.clock.now() + timedelta(seconds=HANDOFF_REVIEW_SECONDS)
            ).isoformat()
        emitter.emit(
            "handoff.requested",
            {
                **payload,
                "handoff_id": decision.handoff_id,
                "source_specialist": source.specialist,
                "parent_node_id": source.node_id,
                "parent_run_id": live.run_id,
                "review_seconds": HANDOFF_REVIEW_SECONDS,
                "deadline_at": deadline_iso,
            }
            if timely
            else payload,
            edge_id=edge_id,
        )
        if isinstance(decision, Dropped):
            entry.state = "dropped"
            live.notes.checks.append(
                CheckRun(
                    check_id="HANDOFF_DROPPED",
                    result="skipped",
                    location=decision.handoff_id,
                    message=decision.reason,
                )
            )
            return
        if isinstance(decision, AsOpenItem):
            entry.state = "open_item"
            live.notes.open_items.append(decision.open_item)
            self._emit_open_item(emitter, decision.open_item)
            return
        if isinstance(decision, SameRun) and not self._fits_size(live, decision):
            entry.state = "open_item"
            item = _size_open_item(live, source, handoff, decision.handoff_id)
            live.notes.open_items.append(item)
            self._emit_open_item(emitter, item)
            return
        gate = Gate(
            decision.handoff_id,
            decision,
            source.node_id,
            handoff,
            deadline_iso=deadline_iso,
        )
        verdict = live.memory.verdicts.get(decision.handoff_id)
        if timely:
            gate.release_at = asyncio.get_running_loop().time() + HANDOFF_REVIEW_SECONDS
        if verdict is not None:
            gate.decision_source = live.memory.verdict_sources.get(decision.handoff_id, "operator")
        elif not timely and not gate_needed(live, decision):
            verdict = "released"
            gate.decision_source = "operator"
        gate.verdict = verdict
        live.gates[decision.handoff_id] = gate
        if verdict is None:
            entry.state = "pending"
        live.wake.set()

    def _fits_size(self, live: LiveRun, decision: SameRun) -> bool:
        limit = MAX_SPECIALISTS[live.size]
        if limit is None:
            return True
        specialists = {n.specialist for n in live.plan.nodes.values()}
        return decision.node.specialist in specialists or len(specialists) < limit

    # --- gates ---------------------------------------------------------------------------------

    def _release_gates(self, live: LiveRun) -> None:
        now = asyncio.get_running_loop().time()
        for gate in list(live.gates.values()):
            if gate.verdict is None and gate.release_at is not None and now >= gate.release_at:
                gate.verdict = "released"
                gate.decision_source = "automatic"
                live.memory.verdicts[gate.handoff_id] = "released"
                live.memory.verdict_sources[gate.handoff_id] = "automatic"
            if gate.verdict is None:
                continue
            del live.gates[gate.handoff_id]
            self._apply_gate(live, gate)

    def _apply_gate(self, live: LiveRun, gate: Gate) -> None:
        source_node = live.plan.nodes[gate.source_node]
        emitter = live.emitter.child(node_id=gate.source_node, specialist=source_node.specialist)
        entry = live.memory.ledger.get(gate.handoff_id)
        decision_source = gate.decision_source or live.memory.verdict_sources.get(
            gate.handoff_id, "operator"
        )
        payload: dict[str, Any] = {
            "target_specialist": gate.handoff.target_specialist,
            "tool": gate.handoff.tool,
            "reason_code": gate.handoff.reason_code,
            "mode": gate.handoff.mode,
        }
        if (
            live.turn_budget is not None
            or gate.deadline_iso is not None
            or decision_source == "automatic"
        ):
            payload.update(
                {
                    "handoff_id": gate.handoff_id,
                    "source_specialist": source_node.specialist,
                    "parent_node_id": gate.source_node,
                    "decision_source": decision_source,
                }
            )
        edge_id = "E-" + digest26([gate.source_node, gate.handoff_id])
        if gate.verdict == "denied":
            if entry is not None:
                entry.state = "denied"
            emitter.emit("handoff.denied", payload, edge_id=edge_id)
            live.notes.checks.append(
                CheckRun(
                    check_id="HANDOFF_DENIED",
                    result="skipped",
                    location=gate.handoff_id,
                    message=f"{ErrorCode.OPERATOR_DENIED}: operator denied "
                    f"{gate.handoff.target_specialist}.{gate.handoff.tool}",
                )
            )
            return
        if live.turn_budget is not None and live.turn_budget.exhausted:
            if entry is not None:
                entry.state = "dropped"
            live.notes.checks.append(
                CheckRun(
                    check_id="BUDGET_EXHAUSTED",
                    result="skipped",
                    location=gate.handoff_id,
                    message=(
                        f"Shared effort budget exhausted before running "
                        f"{gate.handoff.target_specialist}.{gate.handoff.tool}"
                    ),
                )
            )
            return
        decision = gate.decision
        if isinstance(decision, SameRun):
            node, kind = decision.node, "handoff"
        else:
            node = Node(
                "N-" + digest26([gate.handoff_id, "follow_up"]),
                decision.target,
                decision.tool,
                decision.task,
            )
            kind = "follow_up"
        try:
            live.plan.add(node, parent=gate.source_node, kind=kind)
        except CycleRejected as exc:
            if entry is not None:
                entry.state = "open_item"
            source = Source(
                live.run_id,
                gate.source_node,
                source_node.specialist,
                live.depth,
                "",
            )
            item = _open_item(live, source, gate.handoff, gate.handoff_id, str(exc))
            live.notes.open_items.append(item)
            live.notes.checks.append(
                CheckRun(
                    check_id=str(ErrorCode.CYCLE_REJECTED),
                    result="fail",
                    location=gate.handoff_id,
                    message=str(exc),
                )
            )
            self._emit_open_item(emitter, item)
            return
        if isinstance(decision, FollowUp):
            live.follow_ups[node.node_id] = decision
        live.node_handoff[node.node_id] = gate.handoff_id
        if entry is not None:
            entry.state = "scheduled"
        if "handoff_id" in payload:
            payload["target_node_id"] = node.node_id
        emitter.emit("handoff.scheduled", payload, edge_id=edge_id)
        self.plan_event(live)

    def _close_gates(self, live: LiveRun) -> None:
        """Gates still pending at the end: one open item each; the package is needs_human."""
        for gate in live.gates.values():
            if gate.verdict is not None:
                continue
            live.notes.pending_gates += 1
            node = live.plan.nodes[gate.source_node]
            emitter = live.emitter.child(node_id=gate.source_node, specialist=node.specialist)
            item = OpenItem(
                open_item_id="OI-" + digest26([gate.handoff_id, "gate"]),
                reason_code=OpenItemReason.POLICY_DECISION_NEEDED,
                needed=f"operator decision on handoff {gate.handoff_id}",
                from_role=node.specialist,
                question=(
                    f"{node.specialist} asks {gate.handoff.target_specialist} "
                    f"({gate.handoff.tool}, {gate.handoff.reason_code}, {gate.handoff.mode}). "
                    f"approve_handoff or deny_handoff {gate.handoff_id}, then re-call "
                    f"request {live.root_request_id or live.request.request_id}."
                ),
                answer_schema={"enum": ["approve_handoff", "deny_handoff"]},
                blocking=False,
                deadline=None,
                finding_ids=list(gate.handoff.finding_ids),
                owner_role="operator",
            )
            live.notes.open_items.append(item)
            self._emit_open_item(emitter, item)

    # --- plan event ----------------------------------------------------------------------------

    def plan_event(self, live: LiveRun) -> None:
        caps = live.caps.as_dict()
        live.emitter.emit(
            "run.planned",
            {
                "nodes": [n.event(caps).model_dump(mode="json") for n in live.plan.nodes.values()],
                "edges": [
                    e.event().model_dump(mode="json", by_alias=True) for e in live.plan.edges
                ],
                "size": live.size,
                "budgets": {live.size: caps},
            },
        )


def _open_item(
    live: LiveRun, source: Source, handoff: HandoffRequest, hid: str, needed: str
) -> OpenItem:
    return OpenItem(
        open_item_id="OI-" + digest26([hid, needed]),
        reason_code=OpenItemReason.EVIDENCE_INSUFFICIENT,
        needed=needed,
        from_role=source.specialist,
        question=(
            f"{source.specialist} asked {handoff.target_specialist} ({handoff.tool}); "
            f"not scheduled: {needed}"
        ),
        answer_schema={"note": "string"},
        blocking=False,
        deadline=None,
        finding_ids=list(handoff.finding_ids),
        owner_role="operator",
    )


def _size_open_item(live: LiveRun, source: Source, handoff: HandoffRequest, hid: str) -> OpenItem:
    limit = MAX_SPECIALISTS[live.size]
    return _open_item(
        live,
        source,
        handoff,
        hid,
        f"a {live.size} plan runs at most {limit} specialist(s); re-run with a larger size_hint",
    )


def _not_reviewed(finding_id: str, hits: list[TriggerHit]) -> OpenItem:
    """A2 (`reviewer.enabled=false`): a triggered target goes to a person instead."""
    codes = ", ".join(h.code for h in hits)
    return OpenItem(
        open_item_id="OI-" + digest26(["reviewer_disabled", finding_id]),
        reason_code=OpenItemReason.REVIEW_CHALLENGE,
        needed=f"A person to check {finding_id} against its evidence ({codes}).",
        from_role="coordinator",
        question="Not reviewed by the model (reviewer disabled): does this finding hold?",
        answer_schema=typed_answer_schema("REVIEW_CHALLENGE"),
        blocking=False,
        deadline=None,
        finding_ids=[finding_id],
        owner_role="procurement_manager",
    )


def _escalation(finding_id: str) -> OpenItem:
    """RC-6: flagged again in round 2 -> a person decides; no third round."""
    return OpenItem(
        open_item_id="OI-" + digest26(["review_escalated", finding_id]),
        reason_code=OpenItemReason.REVIEW_CHALLENGE,
        needed=f"A decision on {finding_id}: the reviewer flagged it again in review round 2, "
        "after the producer re-ran it.",
        from_role="coordinator",
        question="Flagged again after the re-run (no third review round): does it hold?",
        answer_schema={
            "type": "object",
            "properties": {
                "decision": {
                    "type": "string",
                    "oneOf": [
                        {"const": "upheld", "title": "The finding holds"},
                        {"const": "rejected", "title": "The finding does not hold"},
                    ],
                }
            },
            "required": ["decision"],
        },
        blocking=True,
        deadline=None,
        finding_ids=[finding_id],
        owner_role="procurement_manager",
    )


def _output_hash(live: LiveRun, finding_id: str) -> str | None:
    """The target finding's current `output_hash` (core's, as the reviewer stores it on its
    links), or None when the finding is not in this run's package."""
    for env in live.envelopes.values():
        for f in env.findings:
            if f.finding_id == finding_id:
                return output_hash(f)
    return None


def _spot_check_rate(value: Any) -> Decimal | None:
    """`spot_check.rate` as a share in [0, 1], or None when it is missing or not a number."""
    if value is None or isinstance(value, bool):
        return None
    try:
        rate = Decimal(str(value))
    except InvalidOperation:
        return None
    return rate if rate.is_finite() and Decimal(0) <= rate <= Decimal(1) else None


async def end_run(hooks: DeploymentHooks, live: LiveRun, run_id: str) -> None:
    """`run_ended` for one run id. A failure there (e.g. a lost egress.decision event) is
    recorded on the package; it never replaces the node's result or breaks the request."""
    try:
        await hooks.run_ended(run_id)
    except Exception as exc:
        live.notes.errors.append(error_item(exc))


def error_item(exc: BaseException) -> ErrorItem:
    mapping = map_exception(exc)
    return ErrorItem(
        code=mapping.code,
        message=f"{type(exc).__name__}: {exc}"[:500],
        field=mapping.field,
        retryable=mapping.retryable,
    )
