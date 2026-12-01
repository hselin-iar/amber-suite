"""Control commands (DOC2-overall §2.14; DOC3-overall §3.8) -> control.requested/applied/rejected.

Each command is idempotent by `command_id` (a repeat returns the first result and writes no new
event) and authorised by the caller's role (`operator`). `pause_run` stops scheduling new nodes
and pauses in-flight agentic units between steps; `resume_run` continues from the ledger with no
repeated completed step. `approve_handoff` / `deny_handoff` release or stop a gated handoff.
`set_budget` changes the run's remaining tool and token caps, capped at the profile maximum for
the run's size. `switch_profile` changes the profile for NEW runs only; leaving `private` needs a
typed confirmation (the target profile id in `args.confirm`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import Field

from amber.core.agent.budget import Budget
from amber.core.contract.base import StrictModel, TaskSize
from amber.core.specialist import ProfileView

__all__ = [
    "CONTROL_ROLE",
    "CONTROL_STREAM",
    "ControlBook",
    "ControlCommand",
    "ControlName",
    "ControlRejected",
    "ControlResult",
    "capped_budget",
]

ControlName = Literal[
    "pause_run", "resume_run", "approve_handoff", "deny_handoff", "set_budget", "switch_profile"
]

CONTROL_ROLE = "operator"
"""Role every control command needs (§2.14: a console command is authorised)."""

CONTROL_STREAM = "RUN-CONTROLS"
"""Event stream for controls that belong to no run (`switch_profile`)."""


class ControlCommand(StrictModel):
    command_id: str = Field(min_length=1, max_length=128)
    command: ControlName
    run_id: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)


class ControlResult(StrictModel):
    command_id: str
    command: ControlName
    state: Literal["applied", "rejected"]
    reason: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)


class ControlRejected(Exception):
    """Raised inside a handler; becomes `control.rejected` with the message as reason."""


@dataclass
class ControlBook:
    """command_id -> first result (idempotency)."""

    results: dict[str, ControlResult] = field(default_factory=lambda: {})

    def seen(self, command_id: str) -> ControlResult | None:
        return self.results.get(command_id)

    def record(self, result: ControlResult) -> ControlResult:
        return self.results.setdefault(result.command_id, result)


def capped_budget(
    args: dict[str, Any], *, current: Budget, profile: ProfileView, size: TaskSize
) -> tuple[Budget, bool]:
    """The new caps for `set_budget`: requested tools/tokens, never above the profile maximum
    for the run's size. Returns (caps, capped?)."""
    caps = profile.max_budgets[size]
    try:
        tools = int(args.get("tools", current.tools))
        tokens = int(args.get("tokens", current.tokens))
    except (TypeError, ValueError) as exc:
        raise ControlRejected("set_budget needs integer tools and tokens") from exc
    if tools < 1 or tokens < 1:
        raise ControlRejected("set_budget needs positive tools and tokens")
    new_tools, new_tokens = min(tools, caps.tools), min(tokens, caps.tokens)
    capped = (new_tools, new_tokens) != (tools, tokens)
    return (
        Budget(tools=new_tools, tokens=new_tokens, cost=current.cost, wall_ms=current.wall_ms),
        capped,
    )
