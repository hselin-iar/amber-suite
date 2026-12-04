"""`Store.enqueue_in_order`: writes are queued in call order whatever the calling thread, unlike
`enqueue_nowait`, where a loop-thread write overtakes a worker write still in flight."""

from __future__ import annotations

import asyncio
import concurrent.futures
import threading
from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import Connection

from amber.core.store import Store


def _recorder(order: list[str]) -> Callable[[str], Callable[[Connection], None]]:
    def op(tag: str) -> Callable[[Connection], None]:
        def run(conn: Connection) -> None:
            order.append(tag)

        return run

    return op


async def _worker_then_loop(store: Store, submit: Callable[..., Any]) -> list[str]:
    order: list[str] = []
    op = _recorder(order)
    futures: list[concurrent.futures.Future[None]] = []
    worker = threading.Thread(target=lambda: futures.append(submit(op("worker"))))
    worker.start()
    worker.join()  # blocks the loop: the worker's submission has not reached the queue yet
    futures.append(submit(op("loop")))
    await asyncio.wait([asyncio.wrap_future(f) for f in futures])
    return order


@pytest.mark.asyncio
async def test_enqueue_nowait_lets_a_loop_write_overtake_a_worker_write(store: Store) -> None:
    assert await _worker_then_loop(store, store.enqueue_nowait) == ["loop", "worker"]


@pytest.mark.asyncio
async def test_enqueue_in_order_keeps_call_order_across_threads(store: Store) -> None:
    assert await _worker_then_loop(store, store.enqueue_in_order) == ["worker", "loop"]


@pytest.mark.asyncio
async def test_enqueue_in_order_under_concurrent_threads_and_loop(store: Store) -> None:
    order: list[str] = []
    calls: list[str] = []
    lock = threading.Lock()
    op = _recorder(order)
    futures: list[concurrent.futures.Future[None]] = []

    def submit(tag: str) -> None:
        with lock:  # the call order is the order under this lock
            calls.append(tag)
            futures.append(store.enqueue_in_order(op(tag)))

    def worker(n: int) -> None:
        for i in range(50):
            submit(f"w{n}-{i}")

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for i in range(50):
        submit(f"loop-{i}")
        if i % 5 == 0:
            await asyncio.sleep(0)
    await asyncio.to_thread(lambda: [t.join() for t in threads])
    await asyncio.wait([asyncio.wrap_future(f) for f in futures])
    assert order == calls
    assert len(order) == 250


@pytest.mark.asyncio
async def test_enqueue_in_order_refuses_when_the_writer_is_not_running(store: Store) -> None:
    assert store.accepting()
    await store.stop()
    assert not store.accepting()
    with pytest.raises(RuntimeError, match="not running"):
        store.enqueue_in_order(lambda conn: None)


@pytest.mark.asyncio
async def test_a_write_reaching_the_loop_after_stop_began_fails_through_its_future(
    store: Store,
) -> None:
    future = store.enqueue_in_order(lambda conn: None)  # scheduled, not yet queued
    await store.stop()
    with pytest.raises(RuntimeError, match="stopped before this write"):
        future.result(timeout=5)
