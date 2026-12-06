"""SSE fan-out per run: `id=seq`, `Last-Event-ID` resume, 15 s heartbeat (DOC2-overall §2.15 C).

`stream(log, run_id, after_seq=...)` yields text frames. It subscribes to the log's hub before
reading the backlog, so nothing written between the two is lost, and it drops anything with
`seq <= last sent`, so nothing is sent twice. An idle stream sends a `: heartbeat` comment every
`heartbeat_s` seconds. The stream ends after the run's `run.finished` frame.

`egress.decision` is high volume (hundreds per run), so consecutive decision frames that arrive
within `BATCH_WINDOW_S` of the first are sent as one write (A-DP-6). Each frame in it is a normal
frame with its own `id: <seq>`, so the wire format and `Last-Event-ID` resume are unchanged. Any
other kind, the window's end and the end of the backlog flush the batch first, so order is kept.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable

from amber.core.contract.events import RunEvent
from amber.core.events.emit import EventLog

__all__ = [
    "BATCHED_KIND",
    "BATCH_WINDOW_S",
    "HEARTBEAT",
    "HEARTBEAT_S",
    "frame",
    "resume_point",
    "stream",
]

HEARTBEAT_S = 15.0
HEARTBEAT = ": heartbeat\n\n"
BATCHED_KIND = "egress.decision"
BATCH_WINDOW_S = 0.25
"""A-DP-6 (DOC3-private_deployment §P.9): `egress.decision` frames may be batched per 250 ms."""


def frame(event: RunEvent) -> str:
    data = json.dumps(event.model_dump(mode="json"), separators=(",", ":"), sort_keys=True)
    return f"id: {event.seq}\nevent: {event.kind}\ndata: {data}\n\n"


class _Batch:
    """Holds consecutive `egress.decision` frames until the window ends or another kind comes."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._frames: list[str] = []
        self._deadline = 0.0

    def remaining(self) -> float | None:
        """Seconds left in the open window, None when nothing is held."""
        if not self._frames:
            return None
        return max(self._deadline - self._clock(), 0.0)

    def flush(self) -> list[str]:
        out, self._frames = (["".join(self._frames)] if self._frames else []), []
        return out

    def take(self, event: RunEvent) -> list[str]:
        """The writes to send now for `event`; a decision frame may be held instead."""
        now = self._clock()
        out = self.flush() if event.kind != BATCHED_KIND or now >= self._deadline else []
        if event.kind != BATCHED_KIND:
            return [*out, frame(event)]
        if not self._frames:
            self._deadline = now + BATCH_WINDOW_S
        self._frames.append(frame(event))
        return out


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
    clock: Callable[[], float] = time.monotonic,
) -> AsyncIterator[str]:
    queue = log.hub.subscribe(run_id)
    last = after_seq
    batch = _Batch(clock)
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
            for out in batch.take(event):
                yield out
            last = event.seq
            if stop_at_finish and event.kind == "run.finished":
                return
        for out in batch.flush():
            yield out
        while True:
            held = batch.remaining()
            try:
                event = await asyncio.wait_for(
                    queue.get(), timeout=heartbeat_s if held is None else min(held, heartbeat_s)
                )
            except TimeoutError:
                flushed = batch.flush()
                for out in flushed or [HEARTBEAT]:
                    yield out
                continue
            if event.seq <= last:
                continue
            if event.seq > last + 1:
                # A gap (the hub delivered out of order): fill it from the log.
                for missed in log.list(run_id, after_seq=last):
                    if missed.seq >= event.seq:
                        break
                    for out in batch.take(missed):
                        yield out
                    last = missed.seq
            for out in batch.take(event):
                yield out
            last = event.seq
            if stop_at_finish and event.kind == "run.finished":
                return
    finally:
        log.hub.unsubscribe(run_id, queue)
