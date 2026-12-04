"""`PipelineRunner` and the `plan_core` unit scheduler (DOC3-overall §3.6; rulings R7, R8).

The pipeline runs a specialist's `PipelineSpec` steps in fixed order over the same `ToolSet` the
agent would use (bet B). The unit scheduler runs a `CorePlan`: phases in order; within the one
`per_unit` phase, one runner per `CoreUnit` with a narrowed context
(`dataclasses.replace(ctx, scope_ids=..., budget=unit.sub_budget)`), in parallel up to
`profile.max_parallel_units`. A unit that exhausts its budget ends `partial` without stopping its
siblings. The scheduler is runner-agnostic: A7's `AgentLoop` plugs in through
`register_agentic_runner` and reuses it.
"""

from __future__ import annotations

import asyncio
import dataclasses
import importlib
import inspect
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol

from pydantic import BaseModel

from amber.core.contract.envelope import (
    Assumption,
    CheckRun,
    ErrorItem,
    HandoffRequest,
    ModelRuntime,
    OpenItem,
)
from amber.core.contract.evidence import Evidence
from amber.core.contract.finding import Finding
from amber.core.contract.ids import digest26
from amber.core.llm.errors import ModelUnavailable
from amber.core.tools.base import BudgetExhausted, ToolSet, evidence_ledger

if TYPE_CHECKING:
    from amber.core.agent.prompts import Prompt
    from amber.core.specialist import CorePlan, CoreUnit, Phase, RunContext

__all__ = [
    "AgenticRunnerUnavailable",
    "CoreOutcome",
    "CoreRunner",
    "GateEffect",
    "PipelineRunner",
    "PipelineSpec",
    "Step",
    "StepFn",
    "UnitResult",
    "UnitScheduler",
    "UnitState",
    "current_phase",
    "register_agentic_runner",
    "select_runner",
]

RUN_UNIT_ID = "run"
"""`unit_id` of a single-unit phase (the default plan and every phase that is not per_unit)."""


# --- state ------------------------------------------------------------------------------------


@dataclass
class UnitState:
    """Mutable memory of one unit in one phase. Steps and tools add to it; the scheduler merges
    the unit states of a phase into the run's `CoreOutcome` in unit order."""

    unit_id: str
    phase: str
    data: Any
    """The specialist's own run state, as returned by `pre_core` (shared by every unit)."""
    prior: CoreOutcome
    """Merged results of the earlier phases (read only)."""
    findings: list[Finding] = field(default_factory=lambda: [])
    evidence: dict[str, Evidence] = field(default_factory=lambda: {})
    open_items: list[OpenItem] = field(default_factory=lambda: [])
    handoff_requests: list[HandoffRequest] = field(default_factory=lambda: [])
    assumptions: list[Assumption] = field(default_factory=lambda: [])
    checks_run: list[CheckRun] = field(default_factory=lambda: [])
    observations: dict[str, Any] = field(default_factory=lambda: {})
    """Step name -> the tool result or code-step return value."""
    prompts: list[Prompt] = field(default_factory=lambda: [])


StepFn = Callable[["RunContext", UnitState], Awaitable[Any] | Any]
"""A code step: `(ctx, state) -> value` (sync or async); the value lands in observations."""


@dataclass(frozen=True)
class Step:
    """One pipeline step: a tool of the ToolSet, or code.

    `target` is a tool name, a callable, or `"code:<module>.<function>"` resolved against the
    specialist's package (`"code:steps.check_profile.load"`). `args` builds a tool step's
    arguments (IDs only) from the unit state.
    """

    name: str
    target: str | StepFn
    args: Callable[[UnitState], Mapping[str, Any] | BaseModel] | None = None


@dataclass(frozen=True)
class PipelineSpec:
    """Fixed step order of one MCP tool (ablation A9, OOD fallback, private fallback).

    `steps` run in a single-phase plan; `phases` maps a `Phase.name` to its steps in a multi-phase
    plan (a phase without an entry runs `steps`).
    """

    steps: tuple[Step, ...] = ()
    phases: Mapping[str, tuple[Step, ...]] = field(default_factory=lambda: {})

    def for_phase(self, phase: str) -> tuple[Step, ...]:
        return self.phases.get(phase, self.steps)


@dataclass(frozen=True)
class UnitResult:
    unit_id: str
    phase: str
    status: Literal["complete", "partial", "unavailable"]
    """`unavailable`: the unit's model raised ModelUnavailable and the specialist opted in to
    `isolate_model_unavailable`; `error` holds it and is copied into `CoreOutcome.errors` (once per
    distinct error), and the shell counts the unit as a `partial` candidate unless a status is
    preset (the specialist's own handling, e.g. the reviewer's RC-18 `needs_human`)."""
    unfinished_steps: tuple[str, ...] = ()
    error: ErrorItem | None = None


@dataclass(frozen=True)
class GateEffect:
    """A rule's effect on the run status (emitted as `gate.fired`)."""

    rule_id: str
    effect: Literal["blocked", "needs_human", "partial", "abstained"]
    finding_ids: tuple[str, ...] = ()
    error: ErrorItem | None = None


@dataclass
class CoreOutcome:
    """Everything the core produced, merged across phases and units; the shell's verifier, rules,
    gates and status stages work on it, and `assemble` turns it into the Envelope."""

    data: Any = None
    findings: list[Finding] = field(default_factory=lambda: [])
    evidence: dict[str, Evidence] = field(default_factory=lambda: {})
    open_items: list[OpenItem] = field(default_factory=lambda: [])
    handoff_requests: list[HandoffRequest] = field(default_factory=lambda: [])
    assumptions: list[Assumption] = field(default_factory=lambda: [])
    checks_run: list[CheckRun] = field(default_factory=lambda: [])
    errors: list[ErrorItem] = field(default_factory=lambda: [])
    units: list[UnitResult] = field(default_factory=lambda: [])
    prompts: list[Prompt] = field(default_factory=lambda: [])
    gates: list[GateEffect] = field(default_factory=lambda: [])
    mode: Literal["agentic", "pipeline"] = "pipeline"
    verifier_dropped: list[str] = field(default_factory=lambda: [])
    """Finding ids dropped because their evidence did not verify."""
    status: Literal["complete", "partial", "abstained", "needs_human", "blocked"] | None = None
    """Set by the shell's status stage; a rule pack may preset it to override the default."""
    summary: str | None = None
    model_runtime: ModelRuntime | None = None

    @property
    def budget_exhausted(self) -> bool:
        return any(u.status == "partial" for u in self.units)

    def merge(self, state: UnitState) -> None:
        self.findings.extend(state.findings)
        self.evidence.update(state.evidence)
        self.open_items.extend(state.open_items)
        self.handoff_requests.extend(state.handoff_requests)
        self.assumptions.extend(state.assumptions)
        self.checks_run.extend(state.checks_run)
        self.prompts.extend(state.prompts)


# --- runners ----------------------------------------------------------------------------------


class CoreRunner(Protocol):
    """Runs one unit of one phase. `PipelineRunner` here; `AgentLoop` in A7."""

    mode: Literal["agentic", "pipeline"]

    async def run_unit(
        self,
        *,
        steps: Sequence[Step],
        toolset: ToolSet,
        ctx: RunContext,
        state: UnitState,
        package: str,
    ) -> UnitResult: ...


def _resolve(target: str | StepFn, package: str) -> StepFn | str:
    if callable(target):
        return target
    if target.startswith("code:"):
        dotted = target.removeprefix("code:")
        module_name, _, attr = dotted.rpartition(".")
        module = importlib.import_module(f"{package}.{module_name}" if package else module_name)
        fn = getattr(module, attr)
        if not callable(fn):
            raise TypeError(f"pipeline step target {target!r} is not callable")
        return fn  # type: ignore[no-any-return]
    return target


def _is_tool_step(step: Step) -> bool:
    return isinstance(step.target, str) and not step.target.startswith("code:")


def _step_key(ctx: RunContext, state: UnitState, step: str) -> str:
    return "SK-" + digest26([ctx.run_id, state.phase, state.unit_id, step])


def _remaining(ctx: RunContext) -> dict[str, Any]:
    left = ctx.budget.remaining()
    return {"tools": left.tools, "tokens": left.tokens, "cost": left.cost}


class PipelineRunner:
    """Fixed-order steps over the ToolSet; selected when `ctx.mode == "pipeline"` or the toolset
    is empty. A tool step on an exhausted budget ends the unit `partial`, listing it and the rest
    of the steps as unfinished; it is never an error. Code steps do not spend budget."""

    mode: Literal["agentic", "pipeline"] = "pipeline"

    async def run_unit(
        self,
        *,
        steps: Sequence[Step],
        toolset: ToolSet,
        ctx: RunContext,
        state: UnitState,
        package: str,
    ) -> UnitResult:
        evidence_ledger(state.evidence)
        for index, step in enumerate(steps):
            unfinished = tuple(s.name for s in steps[index:])
            # Only tool steps spend budget; code steps are deterministic and always run.
            if _is_tool_step(step) and ctx.budget.exhausted:
                return UnitResult(state.unit_id, state.phase, "partial", unfinished)
            key = _step_key(ctx, state, step.name)
            base = {
                "step_name": step.name,
                "idempotency_key": key,
                "attempt": 1,
                "unit_id": state.unit_id,
                "phase": state.phase,
            }
            ctx.events.emit("step.started", base)
            used_before = ctx.budget.used()
            try:
                state.observations[step.name] = await self._run_step(
                    step, toolset, ctx, state, package
                )
            except BudgetExhausted:
                return UnitResult(state.unit_id, state.phase, "partial", unfinished)
            used_after = ctx.budget.used()
            ctx.events.emit(
                "step.finished",
                {
                    **base,
                    "budget_used": {
                        "tools": used_after.tools - used_before.tools,
                        "tokens": used_after.tokens - used_before.tokens,
                    },
                    "budget_remaining": _remaining(ctx),
                },
            )
        return UnitResult(state.unit_id, state.phase, "complete")

    async def _run_step(
        self, step: Step, toolset: ToolSet, ctx: RunContext, state: UnitState, package: str
    ) -> Any:
        target = _resolve(step.target, package)
        if isinstance(target, str):
            if target not in toolset:
                raise KeyError(f"pipeline step {step.name!r} names tool {target!r}, not in ToolSet")
            raw: Mapping[str, Any] | BaseModel = step.args(state) if step.args is not None else {}
            return await toolset.call(target, raw, ctx)
        value = target(ctx, state)
        if inspect.isawaitable(value):
            value = await value
        return value


class AgenticRunnerUnavailable(RuntimeError):
    """`mode="agentic"` with a non-empty ToolSet before an agentic runner is registered (A7)."""


_AGENTIC: list[Callable[[], CoreRunner]] = []


def register_agentic_runner(factory: Callable[[], CoreRunner]) -> None:
    """A7 registers `AgentLoop` here; one agentic runner per process."""
    _AGENTIC.clear()
    _AGENTIC.append(factory)


def select_runner(ctx: RunContext, toolset: ToolSet) -> CoreRunner:
    """PipelineRunner when the run is in pipeline mode or the specialist has no agent-visible
    tools (R-DP-1); else the registered agentic runner."""
    if ctx.mode == "pipeline" or toolset.is_empty():
        return PipelineRunner()
    if not _AGENTIC:
        raise AgenticRunnerUnavailable("agentic mode needs the AgentLoop (DOC4 A7)")
    return _AGENTIC[0]()


# --- the unit scheduler -----------------------------------------------------------------------


ToolsetFor = Callable[["RunContext"], ToolSet]

_PHASE: ContextVar[Phase | None] = ContextVar("amber_core_phase", default=None)


def current_phase() -> Phase | None:
    """The phase whose unit is running (None outside a runner). `Specialist.toolset(ctx)` reads
    `current_phase().toolset_phase` to build a phase's tools (R8 `Phase.toolset_phase`)."""
    return _PHASE.get()


class UnitScheduler:
    """Runs a CorePlan with one runner kind; shared by PipelineRunner and AgentLoop (A7)."""

    def __init__(
        self,
        *,
        toolset_for: ToolsetFor,
        spec: PipelineSpec,
        package: str,
        max_parallel_units: int | None = None,
        isolate_model_unavailable: bool = False,
    ) -> None:
        self._toolset_for = toolset_for
        self._spec = spec
        self._package = package
        self._max_parallel = max_parallel_units
        self._isolate = isolate_model_unavailable
        self._modes: set[str] = set()

    def _limit(self, ctx: RunContext) -> int:
        limit = ctx.profile.max_parallel_units
        if self._max_parallel is not None:
            limit = min(limit, self._max_parallel)  # a specialist may lower it, never raise it
        return max(1, limit)

    async def run(self, plan: CorePlan, ctx: RunContext, data: Any) -> CoreOutcome:
        outcome = CoreOutcome(data=data)
        for phase in plan.phases:
            if phase.guard is not None and not _guard(data, phase.guard):
                outcome.checks_run.append(
                    CheckRun(
                        check_id=f"PHASE_GUARD:{phase.guard}",
                        result="skipped",
                        location=phase.name,
                        message=f"phase {phase.name} skipped: guard {phase.guard} is false",
                    )
                )
                continue
            if phase.per_unit:
                units = list(plan.units or [])
                states, results = await self._run_units(phase, units, ctx, data, outcome)
            else:
                state, result = await self._run_single(phase, ctx, data, outcome)
                states, results = [state], [result]
            for state, result in zip(states, results, strict=True):
                outcome.merge(state)
                outcome.units.append(result)
                if result.error is not None and result.error not in outcome.errors:
                    outcome.errors.append(result.error)  # once per distinct error
        outcome.mode = "agentic" if "agentic" in self._modes else "pipeline"
        return outcome

    async def _run_single(
        self, phase: Phase, ctx: RunContext, data: Any, prior: CoreOutcome
    ) -> tuple[UnitState, UnitResult]:
        if phase.budget_share == 1:
            phase_ctx = ctx  # exactly the old single-phase behaviour: the run's own budget
        else:
            phase_ctx = dataclasses.replace(ctx, budget=ctx.budget.child(share=phase.budget_share))
        state = UnitState(unit_id=RUN_UNIT_ID, phase=phase.name, data=data, prior=prior)
        result = await self._run_in_task(phase, phase_ctx, state)
        return state, result

    async def _run_units(
        self, phase: Phase, units: list[CoreUnit], ctx: RunContext, data: Any, prior: CoreOutcome
    ) -> tuple[list[UnitState], list[UnitResult]]:
        gate = asyncio.Semaphore(self._limit(ctx))
        states = [
            UnitState(unit_id=u.unit_id, phase=phase.name, data=data, prior=prior) for u in units
        ]
        results: list[UnitResult | None] = [None] * len(units)

        async def one(i: int, unit: CoreUnit) -> None:
            unit_ctx = dataclasses.replace(ctx, scope_ids=unit.scope_ids, budget=unit.sub_budget)
            async with gate:
                try:
                    results[i] = await self._run_in_task(phase, unit_ctx, states[i])
                except ModelUnavailable as exc:
                    if not self._isolate:
                        raise
                    # this unit ends; the TaskGroup does not cancel its siblings
                    results[i] = UnitResult(
                        unit.unit_id,
                        phase.name,
                        "unavailable",
                        error=ErrorItem(
                            code=exc.code,
                            message=f"{type(exc).__name__}: {exc}"[:500],
                            retryable=exc.retryable,
                        ),
                    )

        async with asyncio.TaskGroup() as group:
            for i, unit in enumerate(units):
                group.create_task(one(i, unit))
        return states, [r for r in results if r is not None]

    async def _run_in_task(self, phase: Phase, ctx: RunContext, state: UnitState) -> UnitResult:
        """Run one unit in its own task: its evidence ledger and current phase (context
        variables) are private to it, and the specialist's `toolset(ctx)` sees the phase."""

        async def unit() -> UnitResult:
            _PHASE.set(phase)
            toolset = self._toolset_for(ctx)
            runner = select_runner(ctx, toolset)
            self._modes.add(runner.mode)
            return await runner.run_unit(
                steps=self._spec.for_phase(phase.name),
                toolset=toolset,
                ctx=ctx,
                state=state,
                package=self._package,
            )

        return await asyncio.create_task(unit())


def _guard(data: Any, name: str) -> bool:
    predicate = getattr(data, name, None)
    if predicate is None:
        raise AttributeError(f"phase guard {name!r} is not a predicate on the run state")
    value = predicate() if callable(predicate) else predicate
    return bool(value)
