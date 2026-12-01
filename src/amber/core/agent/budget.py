"""Budgets by task size, child budgets and the `set_budget` control hook (DOC3-overall §3.6).

`Budget` is a set of caps: tool calls, tokens, cost and wall-clock milliseconds. A
`BudgetHandle` (`ctx.budget`) charges against its caps and against every ancestor's, so a unit's
child budget rolls its spend up to the run (§3.6 `CoreUnit.sub_budget`). Exhaustion is a state,
never an exception to the caller of `charge`: the runners stop before the next step and the run
ends `partial` or `abstained`, never `error` (§3.6 AgentLoop guarantees).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import ROUND_FLOOR, Decimal
from typing import Any

from amber.core.contract.base import TaskSize
from amber.core.ports import Clock

__all__ = [
    "Budget",
    "BudgetHandle",
    "budget_for",
]


@dataclass(frozen=True)
class Budget:
    """Caps (or spend) of one budget: `Budget(tools, tokens, cost, wall_ms)`.

    `cost` is in the provider price currency of `config/models.yaml`; `None` means uncapped
    (no price configured, BYOK). Every other cap is a positive integer.
    """

    tools: int
    tokens: int
    cost: Decimal | None
    wall_ms: int

    def scaled(self, share: Decimal) -> Budget:
        """This budget times `share` (0 < share <= 1), with a floor of one tool call (§3.6)."""
        if not Decimal(0) < share <= Decimal(1):
            raise ValueError(f"budget share {share} is outside (0, 1]")

        def part(value: int) -> int:
            return max(1, int((Decimal(value) * share).to_integral_value(ROUND_FLOOR)))

        return Budget(
            tools=part(self.tools),
            tokens=part(self.tokens),
            cost=None if self.cost is None else self.cost * share,
            wall_ms=part(self.wall_ms),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "tools": self.tools,
            "tokens": self.tokens,
            "cost": None if self.cost is None else str(self.cost),
            "wall_ms": self.wall_ms,
        }


def budget_for(size: TaskSize, max_budgets: Any) -> Budget:
    """The caps for a task size from `ProfileView.max_budgets` (`BudgetCaps` per size)."""
    caps = max_budgets[size]
    return Budget(
        tools=int(caps.tools),
        tokens=int(caps.tokens),
        cost=caps.cost_usd,
        wall_ms=int(caps.wall_ms),
    )


@dataclass
class _Spend:
    tools: int = 0
    tokens: int = 0
    cost: Decimal = Decimal(0)


class BudgetHandle:
    """`ctx.budget`: `.remaining()`, `.charge(tools=, tokens=, cost=)`, `.exhausted`.

    One handle per run; `child()` makes a unit's sub-budget whose charges also land on every
    ancestor, and which is exhausted when it or any ancestor is.
    """

    def __init__(
        self,
        caps: Budget,
        *,
        clock: Clock,
        parent: BudgetHandle | None = None,
        on_change: Callable[[BudgetHandle], None] | None = None,
    ) -> None:
        if caps.tools < 1 or caps.tokens < 1 or caps.wall_ms < 1:
            raise ValueError(f"budget caps must be positive: {caps}")
        if caps.cost is not None and caps.cost < 0:
            raise ValueError(f"budget cost cap must not be negative: {caps.cost}")
        self._caps = caps
        self._clock = clock
        self._parent = parent
        self._on_change = on_change
        self._spent = _Spend()
        self._started: datetime = clock.now()

    # --- reads -----------------------------------------------------------------------------

    @property
    def caps(self) -> Budget:
        return self._caps

    @property
    def parent(self) -> BudgetHandle | None:
        return self._parent

    def elapsed_ms(self) -> int:
        delta = self._clock.now() - self._started
        return int(delta.total_seconds() * 1000)

    def used(self) -> Budget:
        """Spend so far, as a `Budget` (wall_ms = elapsed)."""
        return Budget(
            tools=self._spent.tools,
            tokens=self._spent.tokens,
            cost=self._spent.cost,
            wall_ms=self.elapsed_ms(),
        )

    def remaining(self) -> Budget:
        """What is left of this handle's own caps (never below zero)."""
        cost = (
            None if self._caps.cost is None else max(Decimal(0), self._caps.cost - self._spent.cost)
        )
        return Budget(
            tools=max(0, self._caps.tools - self._spent.tools),
            tokens=max(0, self._caps.tokens - self._spent.tokens),
            cost=cost,
            wall_ms=max(0, self._caps.wall_ms - self.elapsed_ms()),
        )

    def _own_exhausted(self) -> bool:
        left = self.remaining()
        return (
            left.tools == 0
            or left.tokens == 0
            or left.wall_ms == 0
            or (left.cost is not None and left.cost == 0)
        )

    @property
    def exhausted(self) -> bool:
        """True when this handle or any ancestor has no tool calls, tokens, cost or time left."""
        node: BudgetHandle | None = self
        while node is not None:
            if node._own_exhausted():
                return True
            node = node._parent
        return False

    # --- writes ----------------------------------------------------------------------------

    def charge(self, *, tools: int = 0, tokens: int = 0, cost: Decimal | None = None) -> None:
        """Record spend here and on every ancestor. Overspend is recorded, never refused."""
        if tools < 0 or tokens < 0 or (cost is not None and cost < 0):
            raise ValueError("budget charges must not be negative")
        node: BudgetHandle | None = self
        while node is not None:
            node._spent.tools += tools
            node._spent.tokens += tokens
            if cost is not None:
                node._spent.cost += cost
            node = node._parent

    def child(self, caps: Budget | None = None, *, share: Decimal | None = None) -> BudgetHandle:
        """A sub-budget: explicit `caps`, or `share` of this handle's caps (floor one tool)."""
        if (caps is None) == (share is None):
            raise ValueError("child() takes exactly one of caps or share")
        sub = caps if caps is not None else self._caps.scaled(share)  # type: ignore[arg-type]
        return BudgetHandle(sub, clock=self._clock, parent=self)

    def set_budget(self, caps: Budget) -> None:
        """The operator's `set_budget` control: replace the caps, keep the spend; fires
        `budget.changed` through the run's listener (CR-overall-30)."""
        self._caps = replace(caps)
        if self._on_change is not None:
            self._on_change(self)
