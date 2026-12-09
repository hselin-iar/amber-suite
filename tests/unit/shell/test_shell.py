"""Specialist protocol, locked RunContext, plans, error boundary, wiring (§3.6, R5-R10)."""

from __future__ import annotations

import asyncio
import dataclasses
import re
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar

import pytest
from pydantic import BaseModel, ValidationError

from amber.core.agent.budget import Budget
from amber.core.contract.events import DOMAIN_EVENT_PAYLOADS
from amber.core.contract.registries import ErrorCode
from amber.core.errors import map_exception, register
from amber.core.llm.errors import EgressDenied, ModelUnavailable
from amber.core.specialist import (
    SPECIALISTS,
    BaseSpecialist,
    CorePlan,
    CoreUnit,
    JurisdictionView,
    Phase,
    RunContext,
    Specialist,
    register_specialist,
)
from amber.core.store.errors import ScopeViolation
from amber.core.wiring import build_run_context, load_jurisdiction
from tests.integration.toy.toy import SCOPE_A, ToySpecialist, make_context

DOC3_OVERALL = Path(__file__).resolve().parents[3] / "docs" / "DOC3-overall.md"
LOCKED_RUN_CONTEXT_FIELDS = [
    "run_id",
    "request",
    "specialist_id",
    "tool",
    "size",
    "mode",
    "access",
    "scope_ids",
    "profile",
    "jurisdiction",
    "rulepack",
    "clock",
    "budget",
    "llm",
    "docs",
    "findings",
    "store",
    "fetch",
    "registries",
    "events",
    "blobs",
    "verifier",
    "follow_up_parent",
    "depth",
]


def _locked_fields() -> list[str]:
    """The RunContext attribute names as written in DOC3-overall §3.6."""
    if not DOC3_OVERALL.is_file():
        return list(LOCKED_RUN_CONTEXT_FIELDS)
    text = DOC3_OVERALL.read_text(encoding="utf-8")
    block = text[text.index("class RunContext:") :]
    block = block[: block.index("```")]
    names: list[str] = []
    for line in block.splitlines()[1:]:
        code = line.split("#", 1)[0]
        names += re.findall(r"(\w+):", code)
    return names


def test_run_context_fields_are_exactly_the_locked_list() -> None:
    fields = [f.name for f in dataclasses.fields(RunContext)]
    assert fields == LOCKED_RUN_CONTEXT_FIELDS
    assert fields == _locked_fields()
    assert len(fields) == 24
    assert fields[-2:] == ["follow_up_parent", "depth"]


def test_run_context_is_frozen() -> None:
    ctx = make_context({"label": "x"}).ctx
    with pytest.raises(dataclasses.FrozenInstanceError):
        ctx.depth = 1  # type: ignore[misc]


def test_run_cannot_be_overridden() -> None:
    with pytest.raises(TypeError, match="never run"):

        class Rogue(BaseSpecialist):  # pyright: ignore[reportUnusedClass]
            async def run(self, tool: str, req: Any, ctx: Any) -> Any:  # type: ignore[override]
                return None


def test_toy_satisfies_the_specialist_protocol() -> None:
    assert isinstance(ToySpecialist(), Specialist)


def test_register_specialist_and_domain_event_namespace() -> None:
    class Payload(BaseModel):
        n: int

    class Registered(ToySpecialist):
        DOMAIN_EVENTS: ClassVar[dict[str, type[BaseModel]]] = {"toy_tick": Payload}

    # The real reviewer may already be registered (importing amber.specialists.reviewer does it):
    # take it out for this test and put it back afterwards.
    previous = SPECIALISTS.pop("reviewer_challenger", None)
    try:
        register_specialist(Registered)
        assert SPECIALISTS["reviewer_challenger"] is Registered
        assert DOMAIN_EVENT_PAYLOADS["domain.reviewer_challenger.toy_tick"] is Payload

        class Other(ToySpecialist):
            pass

        with pytest.raises(ValueError, match="already registered"):
            register_specialist(Other)
    finally:
        SPECIALISTS.pop("reviewer_challenger", None)
        DOMAIN_EVENT_PAYLOADS.pop("domain.reviewer_challenger.toy_tick", None)
        if previous is not None:
            SPECIALISTS["reviewer_challenger"] = previous


# --- CorePlan rules (R7, R8) ---------------------------------------------------------------------


def _phase(name: str, share: str = "0.5", per_unit: bool = False) -> Phase:
    return Phase(
        name=name, toolset_phase=name, prompt_ids=[], budget_share=Decimal(share), per_unit=per_unit
    )


def test_plan_rules() -> None:
    ctx = make_context({"label": "x"}).ctx
    unit = CoreUnit(
        unit_id="u",
        scope_ids=frozenset({SCOPE_A}),
        sub_budget=ctx.budget.child(share=Decimal("0.5")),
    )
    CorePlan(phases=[_phase("a"), _phase("b", per_unit=True)], units=[unit]).check_narrowing(ctx)
    with pytest.raises(ValidationError, match="at most one"):
        CorePlan(phases=[_phase("a", per_unit=True), _phase("b", per_unit=True)], units=[unit])
    with pytest.raises(ValidationError, match="unique"):
        CorePlan(phases=[_phase("a"), _phase("a")])
    with pytest.raises(ValidationError, match=r"more than 1\.0"):
        CorePlan(phases=[_phase("a", "0.6"), _phase("b", "0.6")])
    with pytest.raises(ValidationError, match="needs units"):
        CorePlan(phases=[_phase("a", per_unit=True)])
    with pytest.raises(ValidationError, match="budget_share"):
        _phase("a", "0")


def test_units_only_narrow() -> None:
    ctx = make_context({"label": "x"}).ctx
    wide = CoreUnit(
        unit_id="u", scope_ids=frozenset({"S-OTHER"}), sub_budget=ctx.budget.child(share=Decimal(1))
    )
    plan = CorePlan(phases=[_phase("a", "1", per_unit=True)], units=[wide])
    with pytest.raises(Exception, match="widens"):
        plan.check_narrowing(ctx)
    stray = CoreUnit(
        unit_id="u",
        scope_ids=frozenset({SCOPE_A}),
        sub_budget=ctx.budget.child(share=Decimal(1)).child(Budget(1, 1, None, 1)),
    )
    with pytest.raises(ValueError, match=r"child of ctx\.budget"):
        CorePlan(phases=[_phase("a", "1", per_unit=True)], units=[stray]).check_narrowing(ctx)


# --- the error boundary ---------------------------------------------------------------------------


def test_error_mapping() -> None:
    m = map_exception(EgressDenied("no"))
    assert (m.code, m.status, m.retryable) == (ErrorCode.EGRESS_DENIED, "blocked", False)
    m = map_exception(ModelUnavailable("down", retryable=True))
    assert (m.code, m.status, m.retryable) == (ErrorCode.MODEL_UNAVAILABLE, "error", True)
    assert map_exception(ScopeViolation("x")).status == "blocked"
    m = map_exception(RuntimeError("boom"))
    assert (m.code, m.status) == ("other", "error")


def test_error_mapping_unwraps_an_exception_group() -> None:
    """A TaskGroup failure (an ExceptionGroup) maps by its leaves, never `other` for the group."""
    one = ExceptionGroup("tg", [ModelUnavailable("reviewer: down", retryable=True)])
    m = map_exception(one)
    assert (m.code, m.status, m.retryable) == (ErrorCode.MODEL_UNAVAILABLE, "error", True)
    nested = ExceptionGroup(
        "tg", [ExceptionGroup("inner", [ModelUnavailable("a"), ModelUnavailable("b")])]
    )
    assert map_exception(nested).code == ErrorCode.MODEL_UNAVAILABLE
    # mixed leaves: a policy stop wins over a system failure, wherever it sits
    mixed = ExceptionGroup("tg", [ModelUnavailable("down"), EgressDenied("no")])
    m = map_exception(mixed)
    assert (m.code, m.status) == (ErrorCode.EGRESS_DENIED, "blocked")
    # mixed with no policy code: the first leaf
    m = map_exception(ExceptionGroup("tg", [RuntimeError("boom"), ModelUnavailable("down")]))
    assert (m.code, m.status) == ("other", "error")
    m = map_exception(ExceptionGroup("tg", [ModelUnavailable("down"), RuntimeError("boom")]))
    assert m.code == ErrorCode.MODEL_UNAVAILABLE


def test_error_mapping_same_code_different_retryable_is_mixed() -> None:
    group = ExceptionGroup("tg", [ModelUnavailable("a"), ModelUnavailable("b", retryable=True)])
    m = map_exception(group)
    assert (m.code, m.retryable) == (ErrorCode.MODEL_UNAVAILABLE, False)  # the first leaf


def test_error_mapping_with_a_non_exception_leaf_pins_current_behaviour() -> None:
    """A BaseExceptionGroup leaf that is not an Exception (CancelledError) carries no code:
    alone it maps to `other`; mixed with no policy code the first leaf decides (D1)."""
    m = map_exception(BaseExceptionGroup("tg", [asyncio.CancelledError()]))
    assert (m.code, m.status, m.retryable) == ("other", "error", False)
    first = BaseExceptionGroup("tg", [asyncio.CancelledError(), ModelUnavailable("down")])
    assert map_exception(first).code == "other"
    later = BaseExceptionGroup("tg", [ModelUnavailable("down"), asyncio.CancelledError()])
    assert map_exception(later).code == ErrorCode.MODEL_UNAVAILABLE


def test_register_hook_maps_subclasses_and_refuses_a_conflict() -> None:
    class RequirementSetNotFound(Exception):
        field = "/task/requirement_set_id"

    class Narrower(RequirementSetNotFound):
        pass

    register(RequirementSetNotFound, ErrorCode.SCHEMA_INVALID, False)
    register(RequirementSetNotFound, "SCHEMA_INVALID", False)  # same mapping again is a no-op
    m = map_exception(Narrower())
    assert (m.code, m.field, m.status) == (
        ErrorCode.SCHEMA_INVALID,
        "/task/requirement_set_id",
        "error",
    )
    with pytest.raises(ValueError, match="already mapped"):
        register(RequirementSetNotFound, ErrorCode.SCOPE_VIOLATION, False)


# --- wiring (R10) and views -----------------------------------------------------------------------


def _rebuild(ctx: RunContext, **changes: Any) -> RunContext:
    kwargs: dict[str, Any] = {f.name: getattr(ctx, f.name) for f in dataclasses.fields(RunContext)}
    kwargs.update(changes)
    return build_run_context(**kwargs)


def test_follow_up_provenance_comes_only_from_the_coordinator_arguments() -> None:
    ctx = make_context({"label": "x"}).ctx
    with pytest.raises(ValueError, match="refused"):
        _rebuild(ctx, depth=2)
    with pytest.raises(ValueError, match="exactly when"):
        _rebuild(ctx, depth=1)
    with pytest.raises(ValueError, match="caller"):
        _rebuild(ctx, depth=1, follow_up_parent="bid_leveling")
    child_req = ctx.request.model_copy(update={"caller": "bid_leveling"})
    child = _rebuild(ctx, request=child_req, depth=1, follow_up_parent="bid_leveling")
    assert (child.follow_up_parent, child.depth) == ("bid_leveling", 1)


def test_build_run_context_overwrites_caller_access() -> None:
    ctx = make_context({"label": "x"}).ctx
    assert ctx.request.access == ctx.access


def test_events_refuse_other_namespaces_and_unknown_kinds() -> None:
    h = make_context({"label": "x"})
    with pytest.raises(ValueError, match="cannot emit"):
        h.ctx.events.emit("domain.bid_leveling.x", {})
    with pytest.raises(ValueError, match="unknown event kind"):
        h.ctx.events.emit("made.up", {})
    with pytest.raises(ValidationError):
        h.ctx.events.emit("step.started", {"step_name": "s"})


def test_jurisdiction_profiles_load_with_a_basis_on_every_value(tmp_path: Path) -> None:
    private = load_jurisdiction("private_us_conservative")
    assert private.document_precedence is None
    assert private["prequal.restricted_templates_by_state"] == {"us_va": ["emr_band"]}
    assert private["compliance.allow_disposition_suggestion"] is False
    federal = load_jurisdiction("us_federal_default")
    assert federal.document_precedence is not None
    assert federal.document_precedence["order"] == ["spec", "drawings"]
    bad = tmp_path / "bad.yaml"
    bad.write_text("id: bad\nsettings:\n  x: {value: 1}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="basis"):
        JurisdictionView.load(bad)
