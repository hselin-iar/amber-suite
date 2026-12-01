"""Record the shared reducer fixtures `fixtures/events/*.json` (DOC3-overall §3.9).

Each file is `{"events": [RunEvent...], "state": fold(events)}` from a deterministic toy run
(fake clock, pipeline mode). The Python reducer test and the UI's TypeScript reducer test (A11)
both fold `events` and compare with `state`. Re-record only when the reducer rules change:

    uv run python -m tests.integration.coordinator.make_event_fixtures
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from amber.core.contract.events import RunEvent
from amber.core.coordinator import ControlCommand
from amber.core.events import MemoryEventLog, fold
from tests.integration.coordinator.harness import (
    OPERATOR,
    coordinator,
    handoff,
    request,
    tool_of,
    toy,
)

ROOT = Path(__file__).resolve().parents[3] / "fixtures" / "events"
OP = ("operator",)


def _root_events(log: MemoryEventLog) -> list[RunEvent]:
    roots = [r for r, evs in log.events.items() if evs and evs[0].parent_run_id is None]
    return log.list(roots[-1])


async def pause_resume() -> list[RunEvent]:
    """bid_leveling -> lead_time (same run, auto gate on Medium); paused while the first node is
    in flight, then resumed; a set_budget and a rejected viewer control on the way."""
    hold = asyncio.Event()
    lt = toy("lead_time_prediction")
    bl = toy(
        "bid_leveling", handoffs=[handoff("lead_time_prediction", reason="BL-HO-2")], hold=hold
    )
    coord, log = coordinator(bl, lt)
    task = asyncio.create_task(
        coord.run(
            request(size_hint="medium"),
            access=OPERATOR,
            specialist="bid_leveling",
            tool=tool_of("bid_leveling"),
        )
    )
    await bl.in_flight.wait()
    (run_id,) = list(log.events)
    await coord.control(
        ControlCommand(command_id="P-1", command="pause_run", run_id=run_id),
        actor="human:op",
        roles=OP,
    )
    await coord.control(
        ControlCommand(
            command_id="B-1", command="set_budget", run_id=run_id, args={"tools": 99, "tokens": 500}
        ),
        actor="human:op",
        roles=OP,
    )
    await coord.control(
        ControlCommand(command_id="V-1", command="resume_run", run_id=run_id),
        actor="human:viewer",
        roles=("viewer",),
    )
    hold.set()
    for _ in range(20):
        await asyncio.sleep(0)
    await coord.control(
        ControlCommand(command_id="R-1", command="resume_run", run_id=run_id),
        actor="human:op",
        roles=OP,
    )
    await task
    return log.list(run_id)


async def gated_handoff() -> list[RunEvent]:
    """A Large run whose handoff waits for the operator: needs_human with an open item."""
    lt = toy("lead_time_prediction")
    bl = toy("bid_leveling", handoffs=[handoff("lead_time_prediction", reason="BL-HO-2")])
    coord, log = coordinator(bl, lt)
    await coord.run(
        request(size_hint="large"),
        access=OPERATOR,
        specialist="bid_leveling",
        tool=tool_of("bid_leveling"),
    )
    return _root_events(log)


SCENARIOS: dict[str, Any] = {"pause_resume": pause_resume, "gated_handoff": gated_handoff}


def record() -> list[Path]:
    ROOT.mkdir(parents=True, exist_ok=True)
    out: list[Path] = []
    for name, scenario in SCENARIOS.items():
        events = asyncio.run(scenario())
        body = {
            "events": [e.model_dump(mode="json") for e in events],
            "state": fold(events),
        }
        path = ROOT / f"{name}.json"
        path.write_text(json.dumps(body, indent=1, sort_keys=True) + "\n")
        out.append(path)
    return out


if __name__ == "__main__":
    for p in record():
        print(p)
