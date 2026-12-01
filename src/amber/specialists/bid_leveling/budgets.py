"""Phase and per-bidder unit budget allocation (DOC3-bid_leveling §P.3.4, §P.8)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_FLOOR, Decimal

from amber.core.agent import Budget, BudgetHandle
from amber.core.specialist import RunContext
from amber.specialists.bid_leveling.config import BlConfig

__all__ = ["BudgetAllocation", "make_bidder_sub_budget", "split_budget"]


@dataclass(frozen=True)
class BudgetAllocation:
    baseline_share: Decimal
    bidder_share: Decimal
    plug_share: Decimal
    per_bidder_tools: int
    per_bidder_tokens: int
    per_bidder_wall_ms: int
    parallel_limit: int


def split_budget(
    ctx: RunContext,
    cfg: BlConfig,
    *,
    num_bidders: int,
    needs_build: bool,
) -> BudgetAllocation:
    """Split run budget cleanly across baseline, per-bidder units, and plug reserve."""
    plug_share = Decimal("0.10")
    if needs_build:
        baseline_share = Decimal("0.25")
        bidder_share = Decimal("0.65")
    else:
        baseline_share = Decimal("0")
        bidder_share = Decimal("0.90")

    caps = ctx.budget.caps
    pool_tools = max(1, int((Decimal(caps.tools) * bidder_share).to_integral_value(ROUND_FLOOR)))
    pool_tokens = max(1, int((Decimal(caps.tokens) * bidder_share).to_integral_value(ROUND_FLOOR)))
    pool_wall = max(1, int((Decimal(caps.wall_ms) * bidder_share).to_integral_value(ROUND_FLOOR)))

    denom = max(1, num_bidders)
    per_unit_cap = min(cfg.per_unit_tool_cap, max(1, pool_tools // denom))
    per_tokens = max(1, pool_tokens // denom)
    per_wall = max(1, pool_wall // denom)

    parallel_limit = max(1, min(cfg.parallel_bidders, ctx.profile.max_parallel_units))
    return BudgetAllocation(
        baseline_share=baseline_share,
        bidder_share=bidder_share,
        plug_share=plug_share,
        per_bidder_tools=per_unit_cap,
        per_bidder_tokens=per_tokens,
        per_bidder_wall_ms=per_wall,
        parallel_limit=parallel_limit,
    )


def make_bidder_sub_budget(ctx: RunContext, alloc: BudgetAllocation) -> BudgetHandle:
    """Build a child BudgetHandle for one bidder CoreUnit rolling up to `ctx.budget`."""
    cost = None
    if ctx.budget.caps.cost is not None:
        cost = ctx.budget.caps.cost * alloc.bidder_share
    sub_caps = Budget(
        tools=alloc.per_bidder_tools,
        tokens=alloc.per_bidder_tokens,
        cost=cost,
        wall_ms=alloc.per_bidder_wall_ms,
    )
    return ctx.budget.child(caps=sub_caps)
