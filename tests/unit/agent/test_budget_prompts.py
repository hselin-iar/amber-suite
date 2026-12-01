"""Budget handles and the prompt registry (DOC3-overall §3.6 budget.py, prompts.py)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from amber.core.agent.budget import Budget, BudgetHandle
from amber.core.agent.prompts import PromptNotFound, PromptRegistry, prompt_version
from tests.fakes import FakeClock

CAPS = Budget(tools=10, tokens=1000, cost=Decimal("1.00"), wall_ms=5000)


def test_charges_roll_up_and_child_exhaustion_does_not_exhaust_the_parent() -> None:
    clock = FakeClock()
    run = BudgetHandle(CAPS, clock=clock)
    unit = run.child(Budget(tools=2, tokens=100, cost=None, wall_ms=5000))
    unit.charge(tools=2, tokens=10, cost=Decimal("0.10"))
    assert unit.exhausted
    assert not run.exhausted
    assert run.used().tools == 2
    assert run.used().tokens == 10
    assert run.remaining().cost == Decimal("0.90")


def test_parent_exhaustion_exhausts_every_child() -> None:
    run = BudgetHandle(CAPS, clock=FakeClock())
    unit = run.child(share=Decimal("0.5"))
    run.charge(tools=10)
    assert unit.exhausted


def test_share_has_a_floor_of_one_tool_call() -> None:
    run = BudgetHandle(Budget(tools=3, tokens=10, cost=None, wall_ms=10), clock=FakeClock())
    unit = run.child(share=Decimal("0.1"))
    assert unit.caps.tools == 1
    with pytest.raises(ValueError, match="outside"):
        run.child(share=Decimal("1.5"))


def test_wall_clock_exhausts_through_the_injected_clock() -> None:
    clock = FakeClock()
    run = BudgetHandle(CAPS, clock=clock)
    clock.advance(timedelta(milliseconds=4999))
    assert not run.exhausted
    clock.advance(timedelta(milliseconds=1))
    assert run.exhausted


def test_cost_cap_and_none_cost() -> None:
    capped = BudgetHandle(CAPS, clock=FakeClock())
    capped.charge(cost=Decimal("1.00"))
    assert capped.exhausted
    free = BudgetHandle(Budget(tools=5, tokens=5, cost=None, wall_ms=5), clock=FakeClock())
    free.charge(cost=Decimal(100))
    assert not free.exhausted


def test_set_budget_keeps_spend_and_fires_the_listener() -> None:
    changed: list[Budget] = []
    run = BudgetHandle(
        Budget(tools=2, tokens=10, cost=None, wall_ms=10),
        clock=FakeClock(),
        on_change=lambda h: changed.append(h.remaining()),
    )
    run.charge(tools=2)
    assert run.exhausted
    run.set_budget(Budget(tools=5, tokens=10, cost=None, wall_ms=10))
    assert not run.exhausted
    assert changed[0].tools == 3


def test_negative_charges_are_refused() -> None:
    run = BudgetHandle(CAPS, clock=FakeClock())
    with pytest.raises(ValueError, match="negative"):
        run.charge(tools=-1)


def test_prompt_registry_versions_and_tags(tmp_path: Path) -> None:
    (tmp_path / "classify.v1.md").write_text("one", encoding="utf-8")
    (tmp_path / "classify.v2.md").write_text("two", encoding="utf-8")
    reg = PromptRegistry(tmp_path)
    assert reg.get("classify").version == 2
    assert reg.get("classify", 1).text == "one"
    with pytest.raises(PromptNotFound):
        reg.get("classify", 3)
    tag = reg.get("classify").tag
    assert tag.startswith("classify@v2#")
    assert prompt_version([reg.get("classify"), reg.get("classify", 1), reg.get("classify")]) == (
        f"{reg.get('classify', 1).tag}+{tag}"
    )
    assert prompt_version([]) == "n/a"


def test_a_prompt_version_is_never_edited_in_place(tmp_path: Path) -> None:
    reg = PromptRegistry()
    reg.register("extract", 1, "a")
    reg.register("extract", 1, "a")
    with pytest.raises(ValueError, match="new version"):
        reg.register("extract", 1, "b")
    (tmp_path / "bad name.md").write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="named"):
        PromptRegistry(tmp_path)
