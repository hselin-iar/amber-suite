"""Single-writer queue: gap-free RunEvent.seq under concurrent writers; enqueue_nowait from
threads and the loop (DOC3-overall §3.5 Concurrency; DOC3-private_deployment §P.13 step 4)."""

from __future__ import annotations

import asyncio
import concurrent.futures
import hashlib
import threading
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from amber.core.contract.events import RunEvent
from amber.core.store import (
    AppendOnlyViolation,
    EgressLogRepo,
    EgressRow,
    RunEventRepo,
    SchemaInvalid,
    ScopeGuard,
    Store,
    open_store,
    sqlite_url,
)
from amber.core.store.repos.events import append_event
from amber.core.store.repos.shared import GENESIS_HASH
from tests.unit.store.conftest import T0, event_ctx

KIND = "domain.bid_leveling.test_tick"
GUARD = ScopeGuard(frozenset({"S-OWNER"}), price_view=False)


@pytest.mark.asyncio
async def test_run_event_seq_is_gap_free_under_concurrent_writers(store: Store) -> None:
    repo = RunEventRepo(store)
    runs = ["RUN-A", "RUN-B"]
    tasks_per_run, per_task, threads_per_run = 6, 25, 3

    async def task_writer(run_id: str, n: int) -> None:
        ctx = event_ctx(run_id=run_id)
        for i in range(per_task):
            await repo.append(GUARD, ctx.event(KIND, {"task": n, "i": i}))

    def thread_writer(run_id: str, n: int) -> None:
        ctx = event_ctx(run_id=run_id)
        futures = [
            repo.enqueue(GUARD, ctx.event(KIND, {"thread": n, "i": i})) for i in range(per_task)
        ]
        for f in futures:
            f.result(timeout=30)

    threads = [
        threading.Thread(target=thread_writer, args=(run_id, n))
        for run_id in runs
        for n in range(threads_per_run)
    ]
    for th in threads:
        th.start()
    await asyncio.gather(*(task_writer(r, n) for r in runs for n in range(tasks_per_run)))
    await asyncio.gather(*(asyncio.to_thread(th.join) for th in threads))

    expected = (tasks_per_run + threads_per_run) * per_task
    for run_id in runs:
        events = repo.list(GUARD, run_id)
        assert [e.seq for e in events] == list(range(1, expected + 1))
        assert len({e.event_id for e in events}) == expected
        # Each writer's own events keep their submission order.
        order: dict[object, list[int]] = defaultdict(list)
        for e in events:
            order[e.payload.get("task", ("thread", e.payload.get("thread")))].append(e.payload["i"])
        assert all(seq == sorted(seq) for seq in order.values())


def _chain(n: int) -> list[EgressRow]:
    rows: list[EgressRow] = []
    prev = GENESIS_HASH
    for seq in range(1, n + 1):
        row_hash = hashlib.sha256(f"{prev}|{seq}".encode()).hexdigest()
        rows.append(
            EgressRow(
                seq=seq,
                prev_hash=prev,
                row_hash=row_hash,
                ts=T0 + timedelta(milliseconds=seq),
                caller="llm",
                destination="local-vllm",
                decision="allow",
                destination_class="local",
            )
        )
        prev = row_hash
    return rows


@pytest.mark.asyncio
async def test_enqueue_nowait_keeps_mirror_order_from_a_writer_thread(store: Store) -> None:
    repo = EgressLogRepo(store)
    rows = _chain(200)

    def mirror_writer() -> None:  # the EgressLog JSONL writer thread, never blocking on the DB
        futures = [repo.enqueue(r) for r in rows]
        for f in futures:
            f.result(timeout=30)

    await asyncio.to_thread(mirror_writer)
    # From the loop thread as well (deadlock-safe there too).
    nxt = _chain(201)[-1]
    await asyncio.wrap_future(repo.enqueue(nxt))
    stored = repo.rows()
    assert [r.seq for r in stored] == list(range(1, 202))
    assert stored[-1].row_hash == nxt.row_hash


@pytest.mark.asyncio
async def test_egress_log_rejects_a_chain_break_and_is_append_only(store: Store) -> None:
    repo = EgressLogRepo(store)
    rows = _chain(3)
    await repo.append(rows[0])
    with pytest.raises(SchemaInvalid):
        await repo.append(rows[2])  # skips seq 2
    await repo.append(rows[1])
    with pytest.raises(AppendOnlyViolation, match="append-only"):
        await store.write(lambda conn: conn.exec_driver_sql("DELETE FROM egress_log"))
    with pytest.raises(AppendOnlyViolation, match="append-only"):
        await store.write(
            lambda conn: conn.exec_driver_sql("UPDATE egress_log SET decision='deny'")
        )
    assert repo.last_seq() == 2


@pytest.mark.asyncio
async def test_write_sync_is_refused_while_the_writer_runs(store: Store) -> None:
    with pytest.raises(RuntimeError):
        store.write_sync(lambda conn: None)


@pytest.mark.asyncio
async def test_stop_drains_submitted_writes_and_refuses_new_ones(tmp_path: Path) -> None:
    store = await open_store(sqlite_url(tmp_path / "amber.db"))
    repo = RunEventRepo(store)
    ctx = event_ctx(run_id="RUN-STOP")
    started = threading.Event()
    futures: list[concurrent.futures.Future[Any]] = []

    def burst() -> None:
        for i in range(300):
            try:
                futures.append(repo.enqueue(GUARD, ctx.event(KIND, {"i": i})))
            except RuntimeError:
                return  # refused once the store is closing
            started.set()

    th = threading.Thread(target=burst)
    th.start()
    await asyncio.to_thread(started.wait, 10)
    await store.stop()
    await asyncio.to_thread(th.join, 10)
    # Every future the thread was handed is settled: none hangs, none is silently dropped.
    done, pending = concurrent.futures.wait(futures, timeout=10)
    assert not pending
    committed = [f for f in done if f.exception() is None]
    assert [e.seq for e in repo.list(GUARD, "RUN-STOP")] == list(range(1, len(committed) + 1))
    with pytest.raises(RuntimeError):
        store.enqueue_nowait(lambda conn: None)
    store.close()


@pytest.mark.asyncio
async def test_cancelling_the_writer_reports_the_in_flight_write_and_stops(tmp_path: Path) -> None:
    store = await open_store(sqlite_url(tmp_path / "amber.db"))
    repo = RunEventRepo(store)
    ctx = event_ctx(run_id="RUN-CANCEL")
    release = threading.Event()

    def slow(conn: Any) -> RunEvent:
        release.wait(10)
        return append_event(conn, ctx.event(KIND, {"slow": True}))

    in_flight = store.enqueue_nowait(slow)
    queued = store.enqueue_nowait(lambda conn: append_event(conn, ctx.event(KIND, {"q": 1})))
    await asyncio.sleep(0.05)
    writer = store._task  # pyright: ignore[reportPrivateUsage]
    assert writer is not None
    writer.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await writer
    assert in_flight.result(timeout=5).seq == 1  # it committed, and the submitter is told so
    with pytest.raises(RuntimeError):
        queued.result(timeout=5)
    assert [e.seq for e in repo.list(GUARD, "RUN-CANCEL")] == [1]
    store.close()
