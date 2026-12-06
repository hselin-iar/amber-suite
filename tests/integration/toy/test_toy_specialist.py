"""The toy specialist through the full shell (DOC4 A6 done-when; DOC3-overall §3.6)."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest

from amber.core.agent.pipeline import (
    CoreOutcome,
    GateEffect,
    PipelineSpec,
    Step,
    UnitResult,
    UnitState,
    current_phase,
)
from amber.core.contract.base import StrictModel
from amber.core.contract.envelope import Envelope
from amber.core.contract.registries import ErrorCode
from amber.core.llm.errors import ModelUnavailable
from amber.core.specialist import DEFAULT_PHASE, BaseSpecialist, CorePlan, Phase, RunContext
from amber.core.tools.base import ToolSet
from tests.integration.toy.toy import (
    DOC_A,
    DOC_B,
    FORBIDDEN_KEY,
    SCOPE_A,
    SCOPE_B,
    TOY_TOOL,
    Harness,
    ToySpecialist,
    UnitToySpecialist,
    make_context,
)


def run(specialist: BaseSpecialist, h: Harness) -> Envelope:
    return asyncio.run(specialist.run(TOY_TOOL, h.ctx.request, h.ctx))


def kinds(h: Harness) -> list[str]:
    return [e.kind for e in h.sink.events]


# --- end to end, pipeline mode (checkpoint 2 on a toy) --------------------------------------------


def test_toy_runs_end_to_end_in_pipeline_mode() -> None:
    h = make_context({"label": "x"})
    toy = ToySpecialist()
    env = run(toy, h)

    assert env.status == "complete", env.errors
    assert env.run.mode == "pipeline"
    assert env.specialist.id == "reviewer_challenger"
    assert [f.type for f in env.findings] == ["toy_value"]
    (finding,) = env.findings
    assert finding.values[0].value == "rated 480 V"
    # the cited evidence verified and is released with the finding
    assert [e.evidence_id for e in env.evidence] == finding.evidence_ids
    assert env.evidence[0].verified is True
    # every hook ran, in shell order
    assert toy.calls == ["pre_validate", "pre_core", "post_core", "assemble"]
    assert toy.rules_pack.seen == [finding.finding_id]
    # tool calls charged the run budget: list_documents, read_page, cite
    assert env.run.budget_used["tools"] == 3
    # step and tool events, every step event tagged with its unit
    assert kinds(h).count("step.started") == 4
    assert kinds(h).count("step.finished") == 4
    assert kinds(h).count("tool.call") == 3
    assert "verifier.result" in kinds(h)
    for e in h.sink.events:
        if e.kind.startswith("step."):
            assert e.payload["unit_id"] == "run"
    assert [e.seq for e in h.sink.events] == list(range(1, len(h.sink.events) + 1))
    # provenance: both documents, the rule pack and the jurisdiction profile
    dep_kinds = sorted((d.kind, d.ref_id) for d in env.depends_on)
    assert ("document", DOC_A) in dep_kinds
    assert ("document", DOC_B) in dep_kinds
    assert ("config", "jurisdiction:private_us_conservative") in dep_kinds
    Envelope.model_validate(env.model_dump(mode="json"))


class CodeOnlyToy(ToySpecialist):
    """No agent-visible tools; every step is code (like private_deployment)."""

    def __init__(self) -> None:
        super().__init__()
        self.empty_toolset = True

    def pipeline(self, tool: str) -> PipelineSpec:
        return PipelineSpec(steps=(Step("noop", lambda ctx, state: None),))


def test_empty_toolset_selects_the_pipeline_runner_even_in_agentic_mode() -> None:
    h = make_context({"label": "x"}, mode="agentic")
    env = run(CodeOnlyToy(), h)
    assert env.status == "complete"
    assert env.run.mode == "pipeline"
    assert [e.payload["step_name"] for e in h.sink.events if e.kind == "step.started"] == ["noop"]


def test_agentic_mode_on_placeholder_cloud_models_is_model_unavailable() -> None:
    # A7 registered the AgentLoop; config/models.yaml cloud names are unsigned placeholders,
    # which the gateway refuses before any call (A5), so nothing reaches a model or a tool.
    h = make_context({"label": "x"}, mode="agentic")
    env = run(ToySpecialist(), h)
    assert env.status == "error"
    assert env.errors[0].code == ErrorCode.MODEL_UNAVAILABLE
    assert "llm.call" not in kinds(h)
    assert "tool.call" not in kinds(h)


# --- pre_validate (R9) ----------------------------------------------------------------------------


def test_pre_validate_blocks_before_pydantic_validation() -> None:
    # the task is also schema-invalid (missing `label`, unknown key): the key scan must win
    h = make_context({FORBIDDEN_KEY: "vendor-1"})
    toy = ToySpecialist()
    env = run(toy, h)

    assert env.status == "blocked"
    assert [e.code for e in env.errors] == [ErrorCode.POLICY_BLOCKED]
    assert env.errors[0].retryable is False
    assert toy.calls == ["pre_validate"]
    assert kinds(h) == []


def test_without_pre_validate_the_same_task_is_schema_invalid() -> None:
    h = make_context({"unexpected": 1})
    env = run(ToySpecialist(), h)
    assert env.status == "error"
    assert env.errors[0].code == ErrorCode.SCHEMA_INVALID
    assert env.errors[0].field == "/task"


# --- plan_core default (R7) -----------------------------------------------------------------------


def test_default_plan_core_is_one_phase_one_unit_on_the_run_scope_and_budget() -> None:
    h = make_context({"label": "x"})
    plan = ToySpecialist().plan_core(h.ctx)
    assert plan == CorePlan(phases=[DEFAULT_PHASE])
    assert plan.units is None
    assert DEFAULT_PHASE.per_unit is False
    assert DEFAULT_PHASE.budget_share == 1

    toy = SpyToy()
    env = run(toy, h)
    assert env.status == "complete"
    # one unit, the run's own context: same scopes, the very same budget handle
    assert toy.seen == [(h.ctx.scope_ids, h.ctx.budget)]


class SpyToy(ToySpecialist):
    def __init__(self) -> None:
        super().__init__()
        self.seen: list[tuple[frozenset[str], object]] = []

    def pipeline(self, tool: str) -> PipelineSpec:
        def spy(ctx: RunContext, state: UnitState) -> None:
            self.seen.append((ctx.scope_ids, ctx.budget))

        base = super().pipeline(tool)
        return PipelineSpec(steps=(*base.steps, Step("spy", spy)))


# --- per-unit budget exhaustion (R8) --------------------------------------------------------------


def test_two_units_one_exhausting_budget_gives_merged_partial_with_sibling_complete() -> None:
    h = make_context({"label": "x"})
    # A has room for all three tool calls; B for two (list, read) and runs out before `cite`
    toy = UnitToySpecialist({SCOPE_A: 3, SCOPE_B: 2})
    env = run(toy, h)

    assert env.status == "partial"
    # A's finding is released; B produced none
    assert [f.values[0].value for f in env.findings] == ["rated 480 V"]
    assert env.evidence[0].document_id == DOC_A
    (budget_error,) = [e for e in env.errors if e.code == ErrorCode.BUDGET_EXHAUSTED]
    assert budget_error.retryable is False
    assert f"{SCOPE_B}[per_scope]: cite, claim" in budget_error.message
    assert SCOPE_A + "[" not in budget_error.message
    # step events carry the unit id; B never started `cite`
    started = [
        (e.payload["unit_id"], e.payload["step_name"])
        for e in h.sink.events
        if e.kind == "step.started"
    ]
    assert (SCOPE_A, "claim") in started
    assert (SCOPE_B, "read") in started
    assert (SCOPE_B, "cite") not in started
    # child budgets rolled their charges up to the run budget: 3 + 2 tool calls
    assert env.run.budget_used["tools"] == 5


def test_all_units_exhausted_with_nothing_verified_is_abstained() -> None:
    h = make_context({"label": "x"})
    env = run(UnitToySpecialist({SCOPE_A: 1, SCOPE_B: 1}), h)
    assert env.status == "abstained"
    assert env.findings == []
    assert any(e.code == ErrorCode.BUDGET_EXHAUSTED for e in env.errors)


def test_units_are_scope_isolated() -> None:
    h = make_context({"label": "x"})
    env = run(UnitToySpecialist({SCOPE_A: 3, SCOPE_B: 3}), h)
    assert env.status == "complete"
    # each unit listed only its own scope's document and cited from it
    assert sorted(e.document_id or "" for e in env.evidence) == [DOC_A, DOC_B]


def test_units_respect_max_parallel_units() -> None:
    h = make_context({"label": "x"}, max_parallel_units=1)
    env = run(UnitToySpecialist({SCOPE_A: 3, SCOPE_B: 3}), h)
    assert env.status == "complete"
    units = [e.payload["unit_id"] for e in h.sink.events if e.kind == "step.started"]
    # with one slot the first unit finishes all four steps before the second starts
    assert units == [SCOPE_A] * 4 + [SCOPE_B] * 4


class DownUnitToy(UnitToySpecialist):
    """Unit SCOPE_B's model is down: its first step raises ModelUnavailable."""

    def __init__(self) -> None:
        super().__init__({SCOPE_A: 3, SCOPE_B: 3})
        self.units: list[UnitResult] = []

    def pipeline(self, tool: str) -> PipelineSpec:
        def down(ctx: RunContext, state: UnitState) -> None:
            if state.unit_id == SCOPE_B:
                raise ModelUnavailable("reviewer: local model is down", retryable=True)

        base = super().pipeline(tool)
        return PipelineSpec(steps=(Step("down", down), *base.steps))

    async def post_core(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
        self.units = list(outcome.units)
        return await super().post_core(tool, outcome, ctx)


class IsolatingDownUnitToy(DownUnitToy):
    isolate_model_unavailable: ClassVar[bool] = True


def test_a_unit_model_unavailable_without_isolation_is_model_unavailable_not_other() -> None:
    h = make_context({"label": "x"})
    env = run(DownUnitToy(), h)
    assert env.status == "error"
    (error,) = env.errors
    assert (error.code, error.retryable) == (ErrorCode.MODEL_UNAVAILABLE, True)
    assert error.message.startswith("ModelUnavailable: reviewer: local model is down")


def test_isolated_model_unavailable_ends_only_that_unit() -> None:
    h = make_context({"label": "x"})
    toy = IsolatingDownUnitToy()
    env = run(toy, h)
    # the sibling ran to the end and its finding is released; the run is partial, never a silent
    # complete, and carries the unit's MODEL_UNAVAILABLE once
    assert env.status == "partial", env.errors
    assert [f.values[0].value for f in env.findings] == ["rated 480 V"]
    (error,) = env.errors
    assert (error.code, error.retryable) == (ErrorCode.MODEL_UNAVAILABLE, True)
    by_unit = {u.unit_id: u for u in toy.units}
    assert by_unit[SCOPE_A].status == "complete"
    down = by_unit[SCOPE_B]
    assert down.status == "unavailable"
    assert down.error is not None
    assert (down.error.code, down.error.retryable) == (ErrorCode.MODEL_UNAVAILABLE, True)


class TwoDownUnitToy(IsolatingDownUnitToy):
    """Both units' model is down with the same message."""

    def pipeline(self, tool: str) -> PipelineSpec:
        def down(ctx: RunContext, state: UnitState) -> None:
            raise ModelUnavailable("reviewer: local model is down", retryable=True)

        base = super().pipeline(tool)
        return PipelineSpec(steps=(Step("down", down), *base.steps[1:]))


def test_every_isolated_unit_unavailable_is_abstained_with_one_error() -> None:
    env = run(TwoDownUnitToy(), make_context({"label": "x"}))
    assert env.status == "abstained"  # partial with nothing verified to release
    assert [e.code for e in env.errors] == [ErrorCode.MODEL_UNAVAILABLE]


class PresetDownUnitToy(IsolatingDownUnitToy):
    """A specialist that handles the outage itself and presets the status (as RC-18 does)."""

    async def post_core(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
        outcome = await super().post_core(tool, outcome, ctx)
        outcome.status = "needs_human"
        return outcome


def test_a_preset_status_still_wins_over_the_unavailable_partial() -> None:
    env = run(PresetDownUnitToy(), make_context({"label": "x"}))
    assert env.status == "needs_human"
    assert [e.code for e in env.errors] == [ErrorCode.MODEL_UNAVAILABLE]


# --- run provenance (R10) -------------------------------------------------------------------------


def test_direct_call_has_no_follow_up_parent_and_depth_zero() -> None:
    h = make_context({"label": "x"})
    assert h.ctx.follow_up_parent is None
    assert h.ctx.depth == 0


# --- gates and status -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("effect", "status"),
    [("needs_human", "needs_human"), ("blocked", "blocked"), ("partial", "partial")],
)
def test_rule_gates_set_the_status_and_fire_events(effect: Any, status: str) -> None:
    h = make_context({"label": "x"})
    toy = ToySpecialist()
    toy.rules_pack.gate = GateEffect(rule_id="TOY-1", effect=effect)
    env = run(toy, h)
    assert env.status == status
    fired = [e for e in h.sink.events if e.kind == "gate.fired"]
    assert [e.payload["rule_id"] for e in fired] == ["TOY-1"]
    assert env.review.status == ("REQUIRED" if status == "needs_human" else "NOT_REQUIRED")


def test_unverified_evidence_drops_the_finding() -> None:
    texts = {DOC_A: (SCOPE_A, "no rating here"), DOC_B: (SCOPE_B, "none")}
    h = make_context({"label": "x"}, texts=texts)
    env = run(ToySpecialist(), h)
    assert env.findings == []
    assert env.status == "abstained"
    assert [c.check_id for c in env.checks_run if c.result == "fail"] == ["VERIFIER"]


class TwoPhaseToy(ToySpecialist):
    """`toolset(ctx)` reads the running phase; a guard skips a phase with no model call."""

    def __init__(self) -> None:
        super().__init__()
        self.toolset_phases: list[str | None] = []

    def toolset(self, ctx: RunContext) -> ToolSet:
        phase = current_phase()
        self.toolset_phases.append(phase.toolset_phase if phase else None)
        return super().toolset(ctx)

    async def pre_core(self, tool: str, task: StrictModel, ctx: RunContext) -> Any:
        return SimpleNamespace(wants_reread=False)

    def plan_core(self, ctx: RunContext) -> CorePlan:
        return CorePlan(
            phases=[
                Phase(
                    name="build",
                    toolset_phase="build_tools",
                    prompt_ids=[],
                    budget_share=Decimal("0.5"),
                ),
                Phase(
                    name="reread",
                    toolset_phase="reread_tools",
                    prompt_ids=[],
                    budget_share=Decimal("0.5"),
                    guard="wants_reread",
                ),
            ]
        )


def test_phases_select_their_toolset_and_guards_skip() -> None:
    h = make_context({"label": "x"})
    toy = TwoPhaseToy()
    env = run(toy, h)
    assert env.status == "complete"
    assert toy.toolset_phases == ["build_tools"]
    assert current_phase() is None
    (skipped,) = [c for c in env.checks_run if c.result == "skipped"]
    assert skipped.check_id == "PHASE_GUARD:wants_reread"
    # the build phase ran on half the run budget (a child handle), charging the run
    assert env.run.budget_used["tools"] == 3
