"""Store: SQLite in WAL mode, parallel readers and one asyncio writer queue (DOC3-overall §3.5).

Every write is an operation `op(conn) -> T` that runs inside one transaction on the single
writer thread, in queue order. That order is what makes `RunEvent.seq` gap-free: the writer
assigns it inside the same transaction that inserts the row.

Three ways to submit a write:
- `await store.write(op)` from the event loop;
- `store.enqueue_nowait(op)` from any thread, including the loop thread, without blocking
  (DOC3-private_deployment §P.13 step 4: the EgressLog writer enqueues its DB insert in mirror
  order). It returns a `concurrent.futures.Future`;
- `store.write_sync(op)` while the writer is not running (startup, migrations, scripts).
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import threading
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from sqlalchemy import Connection, Engine, create_engine, event, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from amber.core.store import schema as t
from amber.core.store.errors import AppendOnlyViolation

__all__ = ["Store", "WriteOp", "sqlite_url"]

type WriteOp[T] = Callable[[Connection], T]


def sqlite_url(path: str | Path) -> str:
    return f"sqlite:///{Path(path)}"


@dataclass
class _Job:
    op: WriteOp[Any]
    future: concurrent.futures.Future[Any]


_STOP = object()


def _configure_sqlite(dbapi_conn: Any, _record: Any) -> None:
    # Autocommit at the driver; SQLAlchemy's begin() emits BEGIN itself (pysqlite recipe).
    dbapi_conn.isolation_level = None
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA busy_timeout=5000")
    cur.execute("PRAGMA synchronous=NORMAL")
    cur.close()


def _settle(target: concurrent.futures.Future[Any], done: asyncio.Future[Any]) -> None:
    if not done.cancelled() and done.exception() is not None:
        target.set_exception(cast(BaseException, done.exception()))
    elif not done.cancelled():
        target.set_result(done.result())
    else:
        target.set_exception(RuntimeError("store write cancelled"))


def _begin_immediate(conn: Any) -> None:
    conn.exec_driver_sql("BEGIN IMMEDIATE")


class Store:
    """One database. Readers use `read()`; all writes go through the writer queue."""

    def __init__(self, url: str) -> None:
        if not url.startswith("sqlite"):
            raise ValueError("the store runs on SQLite (DOC3-overall §3.5)")
        self.url = url
        self.engine: Engine = create_engine(url, poolclass=NullPool)
        event.listen(self.engine, "connect", _configure_sqlite)
        event.listen(self.engine, "begin", _begin_immediate)
        self._read_engine: Engine = create_engine(url, poolclass=NullPool)
        event.listen(self._read_engine, "connect", _configure_sqlite)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._queue: asyncio.Queue[_Job | object] | None = None
        self._task: asyncio.Task[None] | None = None
        self._executor: concurrent.futures.ThreadPoolExecutor | None = None
        self._sync_lock = threading.Lock()
        self._closing = False

    # --- lifecycle ---------------------------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def startup_sweep(self) -> int:
        """Mark steps left `running` by a crash as `interrupted` (resume re-claims them)."""
        return self.write_sync(
            lambda conn: (
                conn.execute(
                    update(t.step).where(t.step.c.status == "running").values(status="interrupted")
                ).rowcount
            )
        )

    async def start(self) -> None:
        """Run the startup sweep, then start the single writer on the running loop."""
        if self.running:
            return
        self.startup_sweep()
        self._loop = asyncio.get_running_loop()
        self._queue = asyncio.Queue()
        self._closing = False
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="amber-store-writer"
        )
        self._task = self._loop.create_task(self._writer(), name="amber-store-writer")

    async def stop(self) -> None:
        """Refuse new writes, drain every write already submitted, then stop the writer.

        `_STOP` goes in through `call_soon`, behind any `call_soon_threadsafe` enqueue from
        another thread that was already scheduled; anything still queued after it fails.
        """
        if self._task is None or self._queue is None or self._loop is None:
            return
        self._closing = True
        self._loop.call_soon(self._queue.put_nowait, _STOP)
        await self._task
        self._task = None
        if self._executor is not None:
            self._executor.shutdown(wait=True)
            self._executor = None
        self._queue = None
        self._loop = None

    def close(self) -> None:
        self.engine.dispose()
        self._read_engine.dispose()

    # --- writes ------------------------------------------------------------------------------

    def _run_tx[T](self, op: WriteOp[T]) -> T:
        try:
            with self.engine.begin() as conn:
                return op(conn)
        except DBAPIError as exc:
            if "append-only" in str(exc.orig):
                raise AppendOnlyViolation(str(exc.orig)) from exc
            raise

    async def _writer(self) -> None:
        assert self._queue is not None
        loop = asyncio.get_running_loop()
        while True:
            job = await self._queue.get()
            if job is _STOP:
                self._fail_leftovers()
                return
            job = cast(_Job, job)
            if not job.future.set_running_or_notify_cancel():
                continue
            running = loop.run_in_executor(self._executor, self._run_tx, job.op)
            try:
                value = await asyncio.shield(running)
            except asyncio.CancelledError:
                # The transaction is already on the writer thread: let it finish, report its
                # real outcome to the submitter, then stop as asked.
                await asyncio.wait([running])
                _settle(job.future, running)
                self._fail_leftovers()
                raise
            except Exception as exc:  # handed to the submitter, never swallowed
                job.future.set_exception(exc)
            else:
                job.future.set_result(value)

    def _fail_leftovers(self) -> None:
        assert self._queue is not None
        self._closing = True
        while not self._queue.empty():
            job = self._queue.get_nowait()
            if isinstance(job, _Job) and job.future.set_running_or_notify_cancel():
                job.future.set_exception(RuntimeError("store writer stopped before this write"))

    def enqueue_nowait[T](self, op: WriteOp[T]) -> concurrent.futures.Future[T]:
        """Queue a write without blocking; safe from the loop thread and from any other thread."""
        loop, queue = self._loop, self._queue
        if loop is None or queue is None or not self.running or self._closing:
            raise RuntimeError("store writer is not running; call `await store.start()`")
        job = _Job(op, concurrent.futures.Future())
        try:
            on_loop = asyncio.get_running_loop() is loop
        except RuntimeError:
            on_loop = False
        if on_loop:
            queue.put_nowait(job)
        else:
            loop.call_soon_threadsafe(queue.put_nowait, job)
        return cast(concurrent.futures.Future[T], job.future)

    def accepting(self) -> bool:
        """The writer is running and takes new writes (not stopping)."""
        return self._loop is not None and self.running and not self._closing

    def enqueue_in_order[T](self, op: WriteOp[T]) -> concurrent.futures.Future[T]:
        """Queue a write without blocking, in call order across threads.

        `enqueue_nowait` queues at once on the loop thread but through `call_soon_threadsafe`
        from other threads, so a loop-thread write can overtake an earlier write from a worker.
        This always goes through `call_soon_threadsafe`: writes are queued in the order of the
        calls, whatever the calling thread (the EgressLog chain needs it). Raises RuntimeError
        when the writer is not running; a write that reaches the loop after `stop()` began fails
        through its future.
        """
        loop = self._loop
        if loop is None or not self.accepting():
            raise RuntimeError("store writer is not running; call `await store.start()`")
        job = _Job(op, concurrent.futures.Future())
        loop.call_soon_threadsafe(self._put_in_order, job)
        return cast(concurrent.futures.Future[T], job.future)

    def _put_in_order(self, job: _Job) -> None:
        if self._queue is None or self._closing:
            if job.future.set_running_or_notify_cancel():
                job.future.set_exception(RuntimeError("store writer stopped before this write"))
            return
        self._queue.put_nowait(job)

    async def write[T](self, op: WriteOp[T]) -> T:
        return await asyncio.wrap_future(self.enqueue_nowait(op))

    def write_sync[T](self, op: WriteOp[T]) -> T:
        """A write outside the queue, allowed only while the writer is stopped."""
        if self.running:
            raise RuntimeError("writer is running; use `await store.write(op)`")
        with self._sync_lock:
            return self._run_tx(op)

    # --- reads -------------------------------------------------------------------------------

    @contextmanager
    def read(self) -> Generator[Connection]:
        """A read connection (WAL: readers never block the writer)."""
        with self._read_engine.connect() as conn:
            yield conn
