"""`make demo` (A8): the coordinator on the toy chain, the Small-vs-Large cost comparison (F3),
and the factories the MCP Inspector smoke and a local HTTP server use.

The toy chain: bid_leveling asks lead_time (BL-HO-2) and schedule_risk (BL-HO-3) in the same
run; lead_time asks schedule_risk (LT-HO-1). A Small plan runs one specialist; a Large plan runs
the chain, each handoff behind the operator gate (approved here through `approve_handoff`, then
the same request_id is re-called: completed nodes are not repeated).

    uv run python -m tests.integration.coordinator.demo            # comparison
    uv run python -m tests.integration.coordinator.demo --serve    # HTTP on 127.0.0.1:8765
"""

from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import dataclass
from typing import Any

from amber.core.contract.base import TaskSize
from amber.core.contract.envelope import Envelope
from amber.core.coordinator import ControlCommand, Coordinator
from amber.core.events import MemoryEventLog
from amber.servers.auth import ApiKeys, Principal
from tests.integration.coordinator.harness import (
    OPERATOR,
    ToyWiring,
    handoff,
    request,
    tool_of,
    toy,
)

DEMO_KEY = "demo-key"
DEMO_PRINCIPAL = Principal(
    caller="amber", roles=("caller", "viewer", "operator"), price_view=False, human="demo"
)
CHAIN = ("bid_leveling", "lead_time_prediction", "schedule_delivery_risk")
LEVEL_BIDS = "bid_leveling.level_bids"
"""The toy bid leveler answers to the real entry tool name, so `suite.assess_package` runs."""


def build() -> tuple[Coordinator, MemoryEventLog]:
    sr = toy("schedule_delivery_risk")
    lt = toy("lead_time_prediction", handoffs=[handoff("schedule_delivery_risk", reason="LT-HO-1")])
    bl = toy(
        "bid_leveling",
        tool=LEVEL_BIDS,
        handoffs=[
            handoff("lead_time_prediction", reason="BL-HO-2"),
            handoff("schedule_delivery_risk", reason="BL-HO-3"),
        ],
    )
    log = MemoryEventLog()
    coord = Coordinator(
        ToyWiring(), log=log, active_profile="cloud", registry={s.id: s for s in (bl, lt, sr)}
    )
    return coord, log


# --- factories (MCP smoke, HTTP) ------------------------------------------------------------


def mcp_factory() -> tuple[Coordinator, Principal]:
    return build()[0], DEMO_PRINCIPAL


def golden_inputs() -> dict[str, dict[str, Any]]:
    """Golden MCP arguments per tool (a Request; `task` per the toy task model)."""
    base = request(task={"label": "demo"}).model_dump(mode="json", exclude={"access"})
    out = {tool_of(s): base for s in CHAIN[1:]}
    out[LEVEL_BIDS] = base
    out["suite.assess_package"] = base
    return out


def http_app() -> Any:
    from amber.servers.http_app import create_app

    return create_app(build()[0], ApiKeys.from_plain({DEMO_KEY: DEMO_PRINCIPAL}))


# --- the comparison ------------------------------------------------------------------------


@dataclass
class Cost:
    size: TaskSize
    status: str
    specialist_runs: int
    tool_calls: int
    tokens: int
    llm_calls: int
    operator_decisions: int
    calls: int


async def _run(coord: Coordinator, log: MemoryEventLog, size: TaskSize) -> Cost:
    req = request(request_id=f"REQ-{size}", task={"label": "demo"}, size_hint=size)
    decisions = calls = 0
    env: Envelope | None = None
    while True:
        calls += 1
        env = await coord.run(req, access=OPERATOR, specialist="bid_leveling", tool=LEVEL_BIDS)
        pending = [o for o in env.open_items if o.reason_code == "POLICY_DECISION_NEEDED"]
        if not pending:
            break
        for item in pending:
            hid = item.needed.rsplit(" ", 1)[-1]
            decisions += 1
            await coord.control(
                ControlCommand(
                    command_id=f"APPROVE-{hid}", command="approve_handoff", args={"handoff_id": hid}
                ),
                actor="human:demo",
                roles=("operator",),
            )
    runs = [r for r, evs in log.events.items() if evs and evs[0].request_id == req.request_id]
    state = [coord.state(r) for r in runs]
    return Cost(
        size=size,
        status=env.status,
        specialist_runs=sum(
            1
            for r in runs
            for e in log.list(r)
            if e.kind == "step.started" and str(e.payload["step_name"]).startswith("node:")
        ),
        tool_calls=sum(s["counts"]["tool_calls"] for s in state),
        tokens=sum(s["counts"]["tokens_in"] + s["counts"]["tokens_out"] for s in state),
        llm_calls=sum(s["counts"]["llm_calls"] for s in state),
        operator_decisions=decisions,
        calls=calls,
    )


async def compare() -> list[Cost]:
    coord, log = build()
    return [await _run(coord, log, "small"), await _run(coord, log, "large")]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--serve", action="store_true")
    args = parser.parse_args()
    if args.serve:
        import uvicorn

        uvicorn.run(http_app(), host="127.0.0.1", port=8765)
        return
    costs = asyncio.run(compare())
    print(json.dumps([c.__dict__ for c in costs], indent=1))
    small, large = costs
    print(
        f"Small: {small.specialist_runs} specialist run(s), {small.tool_calls} tool calls; "
        f"Large: {large.specialist_runs} specialist run(s), {large.tool_calls} tool calls "
        f"({large.operator_decisions} operator decisions, {large.calls} calls)."
    )


if __name__ == "__main__":
    main()
