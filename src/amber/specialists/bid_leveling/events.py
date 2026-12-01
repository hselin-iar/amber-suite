"""Domain event emitters for bid leveling (DOC3 §P.2.8, R10b)."""

from __future__ import annotations

from collections.abc import Sequence

from amber.core.contract.tasks.bid_leveling import IsolationCheckPayload
from amber.core.specialist import RunContext

__all__ = ["emit_isolation_check"]


def emit_isolation_check(
    ctx: RunContext,
    *,
    step_id: str,
    bidder_id: str,
    scope_ids_read: Sequence[str],
    violation: bool,
) -> None:
    """Validate and emit `domain.bid_leveling.isolation_check` (DE-4 audit trail)."""
    payload = IsolationCheckPayload(
        step_id=step_id,
        bidder_id=bidder_id,
        scope_ids_read=sorted(set(scope_ids_read)),
        violation=violation,
    )
    ctx.events.emit("domain.bid_leveling.isolation_check", payload.model_dump(mode="json"))
