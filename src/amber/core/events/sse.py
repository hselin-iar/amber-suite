"""SSE fan-out per run: `id=seq`, `Last-Event-ID` resume, 15 s heartbeat (DOC2-overall §2.15 C).

`stream(log, run_id, after_seq=...)` yields text frames. It subscribes to the log's hub before
reading the backlog, so nothing written between the two is lost, and it drops anything with
`seq <= last sent`, so nothing is sent twice. An idle stream sends a `: heartbeat` comment every
`heartbeat_s` seconds. The stream ends after the run's `run.finished` frame.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

from amber.core.contract.events import RunEvent
from amber.core.events.emit import EventLog

__all__ = ["HEARTBEAT", "HEARTBEAT_S", "frame", "resume_point", "stream"]

HEARTBEAT_S = 15.0
HEARTBEAT = ": heartbeat\n\n"


def frame(event: RunEvent) -> str:
    data = json.dumps(event.model_dump(mode="json"), separators=(",", ":"), sort_keys=True)
    return f"id: {event.seq}\nevent: {event.kind}\ndata: {data}\n\n"


def resume_point(last_event_id: str | None, after_seq: int | None) -> int:
    """`Last-Event-ID` (a reconnecting EventSource) wins over the `after_seq` query parameter."""
    if last_event_id is not None and last_event_id.strip().isdigit():
        return int(last_event_id.strip())
    return max(after_seq or 0, 0)


async def stream(
    log: EventLog,
    run_id: str,
    *,
    after_seq: int = 0,
    heartbeat_s: float = HEARTBEAT_S,
    stop_at_finish: bool = True,
) -> AsyncIterator[str]:
    queue = log.hub.subscribe(run_id)
    last = after_seq
    try:
        backlog = log.list(run_id, after_seq=after_seq)
        # A reconnect after the run's last frame (EventSource retries after a close): nothing
        # more will come, so end instead of sending heartbeats forever.
        if (
            stop_at_finish
            and not backlog
            and after_seq > 0
            and any(e.kind == "run.finished" for e in log.list(run_id))
        ):
            return
        for event in backlog:
            yield frame(event)
            last = event.seq
            if stop_at_finish and event.kind == "run.finished":
                return
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=heartbeat_s)
            except TimeoutError:
                yield HEARTBEAT
                continue
            if event.seq <= last:
                continue
            if event.seq > last + 1:
                # A gap (the hub delivered out of order): fill it from the log.
                for missed in log.list(run_id, after_seq=last):
                    if missed.seq >= event.seq:
                        break
                    yield frame(missed)
                    last = missed.seq
            yield frame(event)
            last = event.seq
            if stop_at_finish and event.kind == "run.finished":
                return
    finally:
        log.hub.unsubscribe(run_id, queue)
