"""core/events: reducer golden fixtures, SSE resume, emitter + store seq, blob gate, otel (§3.9)."""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path
from typing import Any

import pytest

from amber.core.contract.envelope import Access
from amber.core.contract.events import EgressDecisionPayload, RunEvent
from amber.core.contract.registries import DataClass
from amber.core.events import (
    BlobAccessDenied,
    Emitter,
    MemoryEventLog,
    StoreEventLog,
    TraceBlobGate,
    UnknownEventKind,
    fold,
)
from amber.core.events.otel import OTEL_FLAG, exporter_for, genai_attributes
from amber.core.events.sse import BATCH_WINDOW_S, HEARTBEAT, frame, resume_point, stream
from amber.core.store import open_store, sqlite_url
from tests.fakes import FakeBlobStore, FakeClock
from tests.integration.coordinator.harness import profile

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "events"


def emitter(log: Any, run_id: str = "RUN-1") -> Emitter:
    return Emitter.for_run(
        log,
        run_id=run_id,
        request_id="REQ-1",
        correlation_id="COR-1",
        scope_id="S-A",
        clock=FakeClock(),
    )


# --- reducer ------------------------------------------------------------------------------------


@pytest.mark.parametrize("path", sorted(FIXTURES.glob("*.json")), ids=lambda p: p.stem)
def test_reducer_matches_the_shared_fixture(path: Path) -> None:
    body = json.loads(path.read_text())
    events = [RunEvent.model_validate(e) for e in body["events"]]
    assert fold(events) == body["state"]
    # order and duplicates do not matter (resume overlap)
    assert fold(list(reversed(events)) + events[:5]) == body["state"]


def test_fixtures_exist() -> None:
    assert {p.stem for p in FIXTURES.glob("*.json")} >= {"pause_resume", "gated_handoff"}


def test_fold_at_seq_is_the_state_at_that_point() -> None:
    body = json.loads((FIXTURES / "pause_resume.json").read_text())
    events = [RunEvent.model_validate(e) for e in body["events"]]
    paused_at = next(e.seq for e in events if e.kind == "run.paused")
    state = fold(events, at_seq=paused_at)
    assert state["paused"] is True
    assert state["last_seq"] == paused_at
    assert state["status"] == "running"


# --- emitter ------------------------------------------------------------------------------------


def test_emitter_numbers_per_run_and_validates() -> None:
    log = MemoryEventLog()
    em = emitter(log)
    em.emit("run.paused", {})
    em.emit("run.resumed", {})
    emitter(log, "RUN-2").emit("run.paused", {})
    assert [e.seq for e in log.list("RUN-1")] == [1, 2]
    assert [e.seq for e in log.list("RUN-2")] == [1]
    with pytest.raises(UnknownEventKind):
        em.emit("run.exploded", {})
    with pytest.raises(ValueError, match="status"):
        em.emit("run.finished", {"status": "approved"})


@pytest.mark.asyncio
async def test_store_log_takes_seq_from_the_store_writer(tmp_path: Path) -> None:
    store = await open_store(sqlite_url(tmp_path / "amber.db"))
    try:
        log = StoreEventLog(store)
        em = emitter(log)

        async def burst(n: int) -> None:
            for _ in range(n):
                em.emit("run.paused", {})
                await asyncio.sleep(0)

        await asyncio.gather(burst(5), burst(5))
        await asyncio.to_thread(log.flush)
        assert [e.seq for e in log.list("RUN-1")] == list(range(1, 11))
        assert [e.seq for e in log.list("RUN-1", after_seq=7)] == [8, 9, 10]
    finally:
        await store.stop()
        store.close()


@pytest.mark.asyncio
async def test_store_log_takes_writes_from_many_threads(tmp_path: Path) -> None:
    """The egress guard emits from worker threads while the writer settles earlier writes."""
    store = await open_store(sqlite_url(tmp_path / "amber.db"))
    try:
        log = StoreEventLog(store)
        em = emitter(log)
        errors: list[BaseException] = []
        start = threading.Barrier(9)

        def burst() -> None:
            start.wait()
            try:
                for _ in range(50):
                    em.emit("run.paused", {})
            except BaseException as exc:
                errors.append(exc)

        def flusher() -> None:
            start.wait()
            try:
                for _ in range(200):
                    log.flush()
            except BaseException as exc:
                errors.append(exc)

        threads = [threading.Thread(target=burst) for _ in range(8)]
        threads.append(threading.Thread(target=flusher))
        await asyncio.to_thread(lambda: [(t.start(), None) for t in threads])
        await asyncio.to_thread(lambda: [t.join() for t in threads])
        await asyncio.to_thread(log.flush)
        assert errors == []
        assert [e.seq for e in log.list("RUN-1")] == list(range(1, 401))
    finally:
        await store.stop()
        store.close()


# --- SSE ----------------------------------------------------------------------------------------


def _ids(frames: list[str]) -> list[int]:
    return [int(f.split("\n", 1)[0].removeprefix("id: ")) for f in frames if f.startswith("id: ")]


def test_sse_resume_from_last_event_id() -> None:
    async def scenario() -> None:
        log = MemoryEventLog()
        em = emitter(log)
        for _ in range(3):
            em.emit("run.paused", {})
        frames: list[str] = []

        async def reader(after: int) -> None:
            async for f in stream(log, "RUN-1", after_seq=after, heartbeat_s=0.05):
                frames.append(f)

        # first connection reads 1..3 and the live 4, then drops
        first: list[str] = []

        async def first_reader() -> None:
            async for f in stream(log, "RUN-1", heartbeat_s=0.05):
                first.append(f)
                if len(_ids(first)) == 4:
                    return

        t = asyncio.create_task(first_reader())
        await asyncio.sleep(0.01)
        em.emit("run.resumed", {})
        await t
        assert _ids(first) == [1, 2, 3, 4]
        # events written while disconnected
        em.emit("run.paused", {})
        em.emit("run.resumed", {})
        last = resume_point(last_event_id="4", after_seq=None)
        task = asyncio.create_task(reader(last))
        await asyncio.sleep(0.01)
        em.emit("run.finished", {"status": "complete"})
        await asyncio.wait_for(task, 1)
        assert _ids(frames) == [5, 6, 7]  # no gap, no repeat, ends at run.finished
        assert frames[-1].startswith("id: 7\nevent: run.finished\ndata: ")
        data = json.loads(frames[-1].split("data: ", 1)[1])
        assert data["seq"] == 7

    asyncio.run(scenario())


def test_sse_reconnect_after_the_run_finished_ends() -> None:
    async def scenario() -> list[str]:
        log = MemoryEventLog()
        em = emitter(log)
        em.emit("run.paused", {})
        em.emit("run.finished", {"status": "complete"})
        return [f async for f in stream(log, "RUN-1", after_seq=2, heartbeat_s=0.01)]

    assert asyncio.run(asyncio.wait_for(scenario(), 1)) == []


def test_sse_heartbeat_when_idle() -> None:
    async def scenario() -> list[str]:
        log = MemoryEventLog()
        got: list[str] = []

        async def read() -> None:
            async for f in stream(log, "RUN-1", heartbeat_s=0.01):
                got.append(f)
                if len(got) == 2:
                    return

        await asyncio.wait_for(read(), 1)
        return got

    assert asyncio.run(scenario()) == [HEARTBEAT, HEARTBEAT]


def _decision(em: Emitter, seq: int) -> None:
    em.emit(
        "egress.decision",
        EgressDecisionPayload(
            destination_class="external",
            decision="block",
            rule_id="PD-2",
            seq=seq,
            row_hash=f"{seq:064x}",
        ),
    )


class StepClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _writes(writes: list[str]) -> list[list[int]]:
    return [_ids(w.split("\n\n")[:-1]) for w in writes if w != HEARTBEAT]


def test_sse_batches_decisions_and_flushes_before_other_kinds() -> None:
    async def scenario() -> tuple[list[str], list[RunEvent]]:
        log = MemoryEventLog()
        em = emitter(log)
        clock = StepClock()
        writes: list[str] = []

        async def read() -> None:
            async for w in stream(log, "RUN-1", heartbeat_s=5, clock=clock):
                writes.append(w)

        task = asyncio.create_task(read())
        await asyncio.sleep(0.01)
        for n in range(3):  # within one window
            _decision(em, n + 1)
        em.emit("run.paused", {})  # flushes the three first
        _decision(em, 4)
        await asyncio.sleep(0.01)
        clock.now = BATCH_WINDOW_S  # the window of seq 5 is over when seq 6 arrives
        _decision(em, 5)
        await asyncio.sleep(0.01)
        em.emit("run.finished", {"status": "complete"})
        await asyncio.wait_for(task, 1)
        return writes, log.list("RUN-1")

    writes, events = asyncio.run(scenario())
    assert _writes(writes) == [[1, 2, 3], [4], [5], [6], [7]]
    assert writes[0].count("event: egress.decision\n") == 3
    # every frame is byte-identical to the unbatched one: ids and wire format are unchanged
    assert "".join(writes) == "".join(frame(e) for e in events)


def test_sse_window_end_flushes_a_held_batch() -> None:
    async def scenario() -> list[str]:
        log = MemoryEventLog()
        em = emitter(log)
        writes: list[str] = []

        async def read() -> None:
            async for w in stream(log, "RUN-1", heartbeat_s=5, clock=StepClock()):
                writes.append(w)
                return

        task = asyncio.create_task(read())
        await asyncio.sleep(0.01)
        _decision(em, 1)
        _decision(em, 2)
        await asyncio.wait_for(task, 1)  # no other event comes: the window's end sends them
        return writes

    assert _writes(asyncio.run(scenario())) == [[1, 2]]


def test_sse_resume_with_batched_decisions() -> None:
    async def scenario() -> tuple[list[str], list[RunEvent]]:
        log = MemoryEventLog()
        em = emitter(log)
        em.emit("run.paused", {})
        for n in range(3):
            _decision(em, n + 1)
        em.emit("run.resumed", {})
        writes: list[str] = []

        async def read() -> None:
            after = resume_point(last_event_id="2", after_seq=None)
            async for w in stream(log, "RUN-1", after_seq=after, heartbeat_s=5, clock=StepClock()):
                writes.append(w)

        task = asyncio.create_task(read())
        await asyncio.sleep(0.01)
        em.emit("run.finished", {"status": "complete"})
        await asyncio.wait_for(task, 1)
        return writes, log.list("RUN-1", after_seq=2)

    writes, events = asyncio.run(scenario())
    assert _writes(writes) == [[3, 4], [5], [6]]
    assert "".join(writes) == "".join(frame(e) for e in events)


def test_resume_point_prefers_last_event_id() -> None:
    assert resume_point("12", 3) == 12
    assert resume_point(None, 3) == 3
    assert resume_point("junk", None) == 0


# --- TraceBlob gate -----------------------------------------------------------------------------


class DescribingBlobs(FakeBlobStore):
    """A store that knows each blob's scope and data_class (as `TraceBlobRepo` does)."""

    def describe(self, ref: str) -> tuple[str, str]:
        return ref.split(":")[1], str(self.classes[ref])


def test_price_blobs_need_price_view() -> None:
    store = DescribingBlobs()
    writer = TraceBlobGate(store, Access(roles=["estimator"], price_view=True), frozenset({"S-A"}))
    price = writer.put(b"$1,000", scope_id="S-A", data_class=DataClass.PRICE)
    plain = writer.put(b"prompt", scope_id="S-A", data_class=DataClass.INTERNAL)
    assert writer.get(price) == b"$1,000"
    reader = TraceBlobGate(store, Access(roles=["viewer"], price_view=False), frozenset({"S-A"}))
    assert reader.get(plain) == b"prompt"
    with pytest.raises(BlobAccessDenied, match="price_view"):
        reader.get(price)
    # a forged data_class on the ref changes nothing: the store's class is used
    with pytest.raises(BlobAccessDenied, match="price_view"):
        reader.get(price.model_copy(update={"data_class": DataClass.INTERNAL}))
    other = TraceBlobGate(store, Access(roles=["viewer"], price_view=True), frozenset({"S-B"}))
    with pytest.raises(BlobAccessDenied, match="outside"):
        other.get(plain)
    with pytest.raises(BlobAccessDenied):
        other.put(b"x", scope_id="S-A", data_class=DataClass.INTERNAL)
    # a store that cannot describe a ref: unknown refs are refused
    blind = TraceBlobGate(
        FakeBlobStore(), Access(roles=["viewer"], price_view=True), frozenset({"S-A"})
    )
    with pytest.raises(BlobAccessDenied, match="unknown"):
        blind.get(plain)


# --- otel ---------------------------------------------------------------------------------------


def _llm_event() -> RunEvent:
    log = MemoryEventLog()
    emitter(log).emit(
        "llm.call",
        {
            "call_id": "C-1",
            "role": "small",
            "provider": "local",
            "model_id": "m-7b",
            "location": "LOCAL",
            "tokens_in": 10,
            "tokens_out": 5,
            "latency_ms": 3,
            "cost_estimate": None,
            "prompt_ref": "TB-1",
            "completion_ref": None,
            "finish_reason": "stop",
            "prompt_version": "p1",
            "response_model": None,
        },
    )
    return log.list("RUN-1")[0]


def test_otel_mapping_and_private_never_exports() -> None:
    event = _llm_event()
    attrs = genai_attributes(event)
    assert attrs is not None
    assert attrs["gen_ai.request.model"] == "m-7b"
    assert attrs["gen_ai.usage.input_tokens"] == 10
    assert not any("text" in k or "prompt" in k for k in attrs)
    sink: list[tuple[str, Any]] = []
    on = profile().model_copy(update={"flags": {OTEL_FLAG: True}})
    export = exporter_for(on, lambda name, a: sink.append((name, a)))
    assert export is not None
    export(event)
    assert sink
    assert sink[0][0] == "chat m-7b"
    private = profile(pid="private", kind="private").model_copy(update={"flags": {OTEL_FLAG: True}})
    assert exporter_for(private, lambda n, a: None) is None
    assert exporter_for(profile(), lambda n, a: None) is None  # off by default
