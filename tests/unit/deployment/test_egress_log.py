"""EgressLog writer (DOC3-private_deployment §P.3.4; 12b L3, L6, L7): hash chain from genesis,
JSONL commit point, fsync policy, one writer lock, mirror-vs-DB verification, chain_broken on
store errors, reentrant appends from the socket hook."""

from __future__ import annotations

import asyncio
import dataclasses
import errno
import itertools
import json
import os
import sys
import tempfile
import threading
from collections.abc import AsyncIterator, Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from hypothesis import given, settings
from hypothesis import strategies as st

from amber.core.contract.tasks.deployment import DecisionReason
from amber.core.store import Store, open_store, sqlite_url
from amber.core.store.repos.shared import EgressLogRepo, EgressRow
from amber.deployment import egress_log
from amber.deployment.config import LogPolicy
from amber.deployment.egress_log import GENESIS_HASH, ChainWriter, row_hash, to_store_row
from amber.deployment.egress_types import AuditUnavailable, ChainReport, Committed, EgressLogRow
from tests.fakes import FakeClock
from tests.unit.deployment.dp_helpers import NOW, SHA


def make_row(i: int = 0, **changes: Any) -> EgressLogRow:
    row = EgressLogRow(
        ts=NOW + timedelta(milliseconds=i),
        caller="bid_leveling",
        channel="core.llm",
        call_kind="model",
        destination="local:llm",
        destination_class="local",
        data_class="internal",
        decision="allow",
        rule_id="ALLOW",
        reason_code=DecisionReason.OK_LOCAL,
        payload_hash=SHA,
        payload_bytes=100 + i,
        profile_hash=SHA,
        run_id="RUN-1",
        request_id=f"REQ-{i}",
        correlation_id="COR-1",
    )
    return dataclasses.replace(row, **changes)


def policy(interval_ms: int = 50) -> LogPolicy:
    return LogPolicy(jsonl_path="/unused", local_fsync_interval_ms=interval_ms)


def mirror_writer(path: Path, clock: FakeClock | None = None, interval_ms: int = 50) -> ChainWriter:
    return ChainWriter(
        jsonl_path=path,
        policy=policy(interval_ms),
        clock=clock or FakeClock(NOW),
        repo=None,
        mirror_only=True,
    )


posix_only = pytest.mark.skipif(
    sys.platform == "win32", reason="the EgressLog writer needs flock (POSIX)"
)


def verify(path: Path, first_seq: int, last_seq: int) -> ChainReport:
    """verify_chain from a fresh mirror-only writer, closed afterwards."""
    w = mirror_writer(path)
    try:
        return w.verify_chain(first_seq, last_seq)
    finally:
        w.close()


def lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


@pytest_asyncio.fixture
async def store(tmp_path: Path) -> AsyncIterator[Store]:
    s = await open_store(sqlite_url(tmp_path / "amber.db"))
    try:
        yield s
    finally:
        await s.stop()
        s.close()


def db_writer(store: Store, path: Path) -> ChainWriter:
    return ChainWriter(
        jsonl_path=path,
        policy=policy(),
        clock=FakeClock(NOW),
        repo=EgressLogRepo(store),
    )


# --- chain --------------------------------------------------------------------------------------


def test_stored_row_fields_are_the_log_row_plus_chain_columns() -> None:
    stored = {f.name for f in dataclasses.fields(EgressRow)}
    logged = {f.name for f in dataclasses.fields(EgressLogRow)}
    assert stored == logged | {"seq", "prev_hash", "row_hash"}


@posix_only
def test_first_row_chains_on_genesis_and_the_mirror_line_is_the_stored_row(
    tmp_path: Path,
) -> None:
    path = tmp_path / "logs" / "egress.jsonl"
    w = mirror_writer(path)
    row = make_row(channel="core.fetch")
    c = w.append(row, durable="every_row")
    assert (c.seq, c.prev_hash) == (1, GENESIS_HASH)
    assert c.row_hash == row_hash(GENESIS_HASH, 1, row)
    (line,) = lines(path)
    assert line["row_hash"] == c.row_hash
    assert line["channel"] == "core.fetch"
    assert line["reason_code"] == "OK_LOCAL"
    stored = to_store_row(row, c)
    assert (stored.seq, stored.prev_hash, stored.row_hash) == (1, GENESIS_HASH, c.row_hash)
    w.close()


@posix_only
def test_rows_chain_gap_free_and_verify_clean(tmp_path: Path) -> None:
    path = tmp_path / "egress.jsonl"
    w = mirror_writer(path)
    commits = [w.append(make_row(i), durable="group") for i in range(5)]
    assert [c.seq for c in commits] == [1, 2, 3, 4, 5]
    assert all(b.prev_hash == a.row_hash for a, b in itertools.pairwise(commits))
    report = w.verify_chain(0, 5)
    assert report.ok
    assert report.rows_checked == 5
    anchored = w.verify_chain(2, 5)
    assert anchored.ok
    assert anchored.rows_checked == 3
    w.close()


@posix_only
def test_naive_timestamp_is_refused_without_breaking_the_chain(tmp_path: Path) -> None:
    w = mirror_writer(tmp_path / "egress.jsonl")
    with pytest.raises(ValueError, match="timezone-aware"):
        w.append(make_row(ts=NOW.replace(tzinfo=None)), durable="every_row")
    assert not w.chain_broken
    assert w.append(make_row(), durable="every_row").seq == 1
    w.close()


@posix_only
def test_resume_continues_the_chain_from_the_last_mirror_line(tmp_path: Path) -> None:
    path = tmp_path / "egress.jsonl"
    w = mirror_writer(path)
    last = [w.append(make_row(i), durable="every_row") for i in range(3)][-1]
    w.close()
    again = mirror_writer(path)
    c = again.append(make_row(9), durable="every_row")
    assert (c.seq, c.prev_hash) == (4, last.row_hash)
    assert again.verify_chain(0, 4).ok
    again.close()


@posix_only
def test_a_torn_last_mirror_line_starts_broken(tmp_path: Path) -> None:
    path = tmp_path / "egress.jsonl"
    w = mirror_writer(path)
    w.append(make_row(), durable="every_row")
    w.close()
    with path.open("ab") as f:
        f.write(b'{"seq":2,"prev')
    torn = mirror_writer(path)
    assert torn.chain_broken
    with pytest.raises(AuditUnavailable):
        torn.append(make_row(1), durable="every_row")
    torn.close()


# --- tamper (hypothesis) -----------------------------------------------------------------------

_MUTABLE = (*(f.name for f in dataclasses.fields(EgressRow)),)


def _mutate(value: Any, suffix: str) -> Any:
    if isinstance(value, bool):
        return not value
    if isinstance(value, int):
        return value + 1 + len(suffix)
    if value is None:
        return suffix or "x"
    return str(value) + (suffix or "x")


@posix_only
@settings(max_examples=60, deadline=None)
@given(
    index=st.integers(min_value=0, max_value=2),
    field=st.sampled_from(_MUTABLE),
    suffix=st.text(alphabet="abcXYZ09:.-", max_size=4),
)
def test_any_single_field_edit_of_a_mirror_line_is_detected(
    index: int, field: str, suffix: str
) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "egress.jsonl"
        w = mirror_writer(path)
        for i in range(3):
            w.append(make_row(i), durable="group")
        w.close()
        rows = lines(path)
        rows[index][field] = _mutate(rows[index][field], suffix)
        path.write_text(
            "".join(json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n" for r in rows),
            encoding="utf-8",
        )
        report = verify(path, 0, 10**9)
        assert not report.ok, (field, rows[index][field])


@settings(max_examples=60, deadline=None)
@given(field=st.sampled_from(tuple(f.name for f in dataclasses.fields(EgressLogRow))))
def test_any_single_field_change_changes_the_row_hash(field: str) -> None:
    row = make_row()
    value = getattr(row, field)
    if field == "ts":
        changed = value + timedelta(microseconds=1)
    elif field == "reason_code":
        changed = DecisionReason.OK_ALLOWLISTED
    elif field in ("caller", "channel", "call_kind", "destination_class", "data_class"):
        changed = {
            "caller": "coordinator",
            "channel": "core.fetch",
            "call_kind": "fetch",
            "destination_class": "external",
            "data_class": "public",
        }[field]
    elif field == "decision":
        changed = "block"
    else:
        changed = _mutate(value, "")
    other = dataclasses.replace(row, **{field: changed})
    assert row_hash(GENESIS_HASH, 1, other) != row_hash(GENESIS_HASH, 1, row)


# --- fsync policy ------------------------------------------------------------------------------


@pytest.fixture
def fsyncs(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    calls: list[int] = []

    def fake_fsync(fd: int) -> None:
        calls.append(fd)

    monkeypatch.setattr(egress_log.os, "fsync", fake_fsync)
    return calls


@posix_only
def test_every_row_fsyncs_each_row(tmp_path: Path, fsyncs: list[int]) -> None:
    w = mirror_writer(tmp_path / "egress.jsonl")
    fsyncs.clear()  # the new mirror's directory entry
    for i in range(3):
        w.append(make_row(i, destination_class="external"), durable="every_row")
    assert len(fsyncs) == 3
    w.close()


@posix_only
@pytest.mark.asyncio
async def test_group_rows_fsync_once_per_interval_and_on_flush(
    tmp_path: Path, fsyncs: list[int]
) -> None:
    clock = FakeClock(NOW)
    path = tmp_path / "egress.jsonl"
    w = mirror_writer(path, clock, interval_ms=50)
    fsyncs.clear()  # the new mirror's directory entry
    w.append(make_row(0), durable="group")
    clock.advance(timedelta(milliseconds=49))
    w.append(make_row(1), durable="group")
    assert fsyncs == []
    assert len(lines(path)) == 2  # committed to the mirror before any fsync
    clock.advance(timedelta(milliseconds=1))
    w.append(make_row(2), durable="group")
    assert len(fsyncs) == 1
    w.append(make_row(3), durable="group")
    assert len(fsyncs) == 1
    await w.flush()
    assert len(fsyncs) == 2
    await w.flush()  # nothing dirty
    assert len(fsyncs) == 2
    w.append(make_row(4), durable="every_row")  # also covers the pending group rows
    assert len(fsyncs) == 3
    w.close()


@posix_only
def test_zero_interval_fsyncs_every_group_row(tmp_path: Path, fsyncs: list[int]) -> None:
    w = mirror_writer(tmp_path / "egress.jsonl", interval_ms=0)
    fsyncs.clear()  # the new mirror's directory entry
    w.append(make_row(0), durable="group")
    w.append(make_row(1), durable="group")
    assert len(fsyncs) == 2
    w.close()


@posix_only
def test_mirror_write_error_breaks_the_chain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = mirror_writer(tmp_path / "egress.jsonl")
    w.append(make_row(0), durable="every_row")

    def fail(fd: int) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(egress_log.os, "fsync", fail)
    with pytest.raises(AuditUnavailable):
        w.append(make_row(1), durable="every_row")
    monkeypatch.undo()
    assert w.chain_broken
    with pytest.raises(AuditUnavailable):
        w.append(make_row(2), durable="every_row")
    w.close()


# --- reentrancy (socket hook during the writer's own I/O) -------------------------------------


@posix_only
def test_a_nested_append_on_the_lock_holding_thread_does_not_deadlock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "egress.jsonl"
    w = mirror_writer(path)
    real_fsync = os.fsync
    nested: list[Any] = []

    def hook_fires(fd: int) -> None:
        if not nested:
            nested.append(None)
            nested[0] = w.append(
                make_row(7, call_kind="socket", channel="socket_hook"), durable="every_row"
            )
        real_fsync(fd)

    monkeypatch.setattr(egress_log.os, "fsync", hook_fires)
    result: list[Any] = []
    t = threading.Thread(target=lambda: result.append(w.append(make_row(0), durable="every_row")))
    t.start()
    t.join(timeout=5)
    assert not t.is_alive(), "nested append deadlocked"
    (outer,) = result
    inner = nested[0]
    assert (outer.seq, inner.seq) == (1, 2)
    assert inner.prev_hash == outer.row_hash
    assert [r["seq"] for r in lines(path)] == [1, 2]
    assert lines(path)[1]["call_kind"] == "socket"
    assert w.verify_chain(0, 2).ok
    w.close()


# --- with the store ---------------------------------------------------------------------------


@posix_only
@pytest.mark.asyncio
async def test_db_rows_follow_the_mirror_and_verify_clean(store: Store, tmp_path: Path) -> None:
    w = db_writer(store, tmp_path / "egress.jsonl")
    for i in range(4):
        w.append(make_row(i, channel="guarded_client"), durable="group")
    await w.flush()
    rows = EgressLogRepo(store).rows()
    assert [r.seq for r in rows] == [1, 2, 3, 4]
    assert rows[0].channel == "guarded_client"
    assert w.verify_chain(0, 4).ok
    w.close()


@posix_only
@pytest.mark.asyncio
async def test_threads_keep_seq_gap_free_in_mirror_and_db(store: Store, tmp_path: Path) -> None:
    w = db_writer(store, tmp_path / "egress.jsonl")
    seqs: list[int] = []
    seqs_lock = threading.Lock()

    def worker(n: int) -> None:
        for i in range(25):
            c = w.append(make_row(n * 100 + i), durable="group")
            with seqs_lock:
                seqs.append(c.seq)

    def run_all() -> None:
        threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    await asyncio.to_thread(run_all)
    await w.flush()
    assert sorted(seqs) == list(range(1, 201))
    assert [r.seq for r in EgressLogRepo(store).rows()] == list(range(1, 201))
    assert [r["seq"] for r in lines(tmp_path / "egress.jsonl")] == list(range(1, 201))
    assert w.verify_chain(0, 200).ok
    w.close()


async def _three_rows(store: Store, path: Path) -> ChainWriter:
    w = db_writer(store, path)
    for i in range(3):
        w.append(make_row(i), durable="every_row")
    await w.flush()
    return w


def _rewrite(path: Path, edit: Callable[[list[dict[str, Any]]], list[dict[str, Any]]]) -> None:
    rows = edit(lines(path))
    path.write_text(
        "".join(
            json.dumps(r, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
            for r in rows
        ),
        encoding="utf-8",
    )


@posix_only
@pytest.mark.asyncio
async def test_a_mirror_line_that_differs_from_its_db_row_is_mirror_mismatch(
    store: Store, tmp_path: Path
) -> None:
    path = tmp_path / "egress.jsonl"
    w = await _three_rows(store, path)

    def edit(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        rows[1]["destination"] = "evil.example:443"
        return rows

    _rewrite(path, edit)
    report = w.verify_chain(0, 3)
    assert [(i.seq, i.kind) for i in report.issues] == [(2, "mirror_mismatch")]
    w.close()


@posix_only
@pytest.mark.asyncio
async def test_db_rows_without_a_mirror_line_are_mirror_missing(
    store: Store, tmp_path: Path
) -> None:
    path = tmp_path / "egress.jsonl"
    w = await _three_rows(store, path)
    _rewrite(path, lambda rows: rows[:1])
    report = w.verify_chain(0, 3)
    assert [(i.seq, i.kind) for i in report.issues] == [
        (2, "mirror_missing"),
        (3, "mirror_missing"),
    ]
    w.close()


@posix_only
@pytest.mark.asyncio
async def test_store_not_running_breaks_the_chain_before_the_row_reaches_the_mirror(
    store: Store, tmp_path: Path
) -> None:
    path = tmp_path / "egress.jsonl"
    w = await _three_rows(store, path)
    await store.stop()
    with pytest.raises(AuditUnavailable):
        w.append(make_row(3, destination_class="external"), durable="every_row")
    assert w.chain_broken
    assert [r["seq"] for r in lines(path)] == [1, 2, 3]  # the refused row never lands
    with pytest.raises(AuditUnavailable):
        w.append(make_row(4), durable="every_row")
    report = w.verify_chain(0, 10)
    assert report.ok
    assert report.rows_checked == 3
    w.close()


@posix_only
@pytest.mark.asyncio
async def test_a_failed_db_insert_breaks_the_chain(store: Store, tmp_path: Path) -> None:
    w = db_writer(store, tmp_path / "egress.jsonl")
    # Another writer takes seq 1 in the DB, so this writer's insert of seq 1 is refused.
    await EgressLogRepo(store).append(
        to_store_row(
            make_row(99), Committed(1, GENESIS_HASH, row_hash(GENESIS_HASH, 1, make_row(99)))
        )
    )
    w.append(make_row(0), durable="every_row")
    with pytest.raises(AuditUnavailable):
        await w.flush()
    assert w.chain_broken
    with pytest.raises(AuditUnavailable):
        w.append(make_row(1), durable="every_row")
    w.close()


@posix_only
@pytest.mark.asyncio
async def test_resume_with_the_db_behind_the_mirror_starts_broken(
    store: Store, tmp_path: Path
) -> None:
    path = tmp_path / "egress.jsonl"
    w = mirror_writer(path)
    w.append(make_row(), durable="every_row")
    w.close()
    resumed = db_writer(store, path)  # mirror at seq 1, DB empty (L7: no replay)
    assert resumed.chain_broken
    report = resumed.verify_chain(0, 1)
    assert [(i.seq, i.kind) for i in report.issues] == [(1, "db_behind")]
    resumed.close()


@posix_only
@pytest.mark.asyncio
async def test_resume_with_db_and_mirror_in_step_continues(store: Store, tmp_path: Path) -> None:
    path = tmp_path / "egress.jsonl"
    w = await _three_rows(store, path)
    w.close()
    again = db_writer(store, path)
    assert not again.chain_broken
    assert again.append(make_row(5), durable="every_row").seq == 4
    await again.flush()
    assert again.verify_chain(0, 4).ok
    again.close()


@posix_only
def test_a_repo_is_required_unless_mirror_only(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="mirror_only"):
        ChainWriter(
            jsonl_path=tmp_path / "e.jsonl", policy=policy(), clock=FakeClock(NOW), repo=None
        )


# --- review fixes -------------------------------------------------------------------------------


@posix_only
@pytest.mark.asyncio
async def test_worker_append_then_loop_append_reach_the_db_in_mirror_order(
    store: Store, tmp_path: Path
) -> None:
    """B1: a worker-thread append (check_sync) followed by a loop-thread append that waited on
    the writer lock: the DB must see them in mirror order."""
    path = tmp_path / "egress.jsonl"
    w = db_writer(store, path)
    worker = threading.Thread(target=lambda: w.append(make_row(0), durable="every_row"))
    worker.start()
    worker.join()  # blocks the loop: the worker's insert is scheduled but not yet queued
    w.append(make_row(1), durable="every_row")  # on the loop thread
    await w.flush()
    assert not w.chain_broken
    assert [r.seq for r in EgressLogRepo(store).rows()] == [1, 2]
    assert w.verify_chain(0, 2).ok
    w.close()


@posix_only
@pytest.mark.asyncio
async def test_worker_and_loop_appends_interleaved_keep_db_order(
    store: Store, tmp_path: Path
) -> None:
    path = tmp_path / "egress.jsonl"
    w = db_writer(store, path)
    stop = threading.Event()

    def worker() -> None:
        i = 0
        while not stop.is_set() and i < 200:
            w.append(make_row(1000 + i), durable="group")
            i += 1

    t = threading.Thread(target=worker)
    t.start()
    for i in range(100):
        w.append(make_row(i), durable="group")  # loop thread, may block on the lock
        if i % 10 == 0:
            await asyncio.sleep(0)
    stop.set()
    await asyncio.to_thread(t.join)
    await w.flush()
    assert not w.chain_broken
    db = [r.seq for r in EgressLogRepo(store).rows()]
    assert db == [r["seq"] for r in lines(path)]
    assert db == list(range(1, len(db) + 1))
    w.close()


@posix_only
def test_single_writer_lock(tmp_path: Path) -> None:
    """DOC3 §P.11: a second writer on the same mirror is refused (starts broken)."""
    path = tmp_path / "egress.jsonl"
    first = mirror_writer(path)
    second = mirror_writer(path)
    assert second.chain_broken
    with pytest.raises(AuditUnavailable):
        second.append(make_row(), durable="every_row")
    second.close()
    assert first.append(make_row(), durable="every_row").seq == 1
    first.close()
    third = mirror_writer(path)  # the lock is released on close
    assert not third.chain_broken
    assert third.append(make_row(1), durable="every_row").seq == 2
    third.close()


@posix_only
def test_a_duplicate_seq_in_the_mirror_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "egress.jsonl"
    w = mirror_writer(path)
    for i in range(3):
        w.append(make_row(i), durable="every_row")
    w.close()
    _rewrite(path, lambda rows: [*rows, rows[1]])
    report = verify(path, 0, 3)
    assert (2, "mirror_mismatch") in [(i.seq, i.kind) for i in report.issues]


@posix_only
def test_undecodable_mirror_lines_are_reported_not_raised(tmp_path: Path) -> None:
    path = tmp_path / "egress.jsonl"
    w = mirror_writer(path)
    for i in range(2):
        w.append(make_row(i), durable="every_row")
    w.close()
    raw = path.read_bytes().splitlines(keepends=True)
    path.write_bytes(raw[0] + b"\xff\xfe not json\n" + raw[1])
    report = verify(path, 0, 2)
    assert (2, "mirror_mismatch") in [(i.seq, i.kind) for i in report.issues]


@posix_only
@pytest.mark.parametrize("bad_seq", [0, -1])
def test_non_positive_seq_in_mirror_is_reported(tmp_path: Path, bad_seq: int) -> None:
    path = tmp_path / "egress.jsonl"
    w = mirror_writer(path)
    w.append(make_row(0), durable="every_row")
    w.close()
    bad_line = json.dumps({"seq": bad_seq, "row_hash": "0" * 64}).encode("utf-8") + b"\n"
    path.write_bytes(bad_line + path.read_bytes())
    report = verify(path, 0, 1)
    assert not report.ok
    assert any(i.kind == "mirror_mismatch" for i in report.issues)


@posix_only
def test_an_undecodable_last_mirror_line_starts_broken(tmp_path: Path) -> None:
    path = tmp_path / "egress.jsonl"
    path.write_bytes(b"\xff\xfe\n")
    w = mirror_writer(path)
    assert w.chain_broken
    w.close()


@posix_only
def test_mirror_only_verify_reports_missing_hash_keys(tmp_path: Path) -> None:
    path = tmp_path / "egress.jsonl"
    w = mirror_writer(path)
    for i in range(2):
        w.append(make_row(i), durable="every_row")
    w.close()

    def edit(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        del rows[0]["row_hash"]
        del rows[1]["prev_hash"]
        return rows

    _rewrite(path, edit)
    kinds = {(i.seq, i.kind) for i in verify(path, 0, 2).issues}
    assert (1, "row_hash_mismatch") in kinds
    assert (2, "prev_hash_mismatch") in kinds


@posix_only
def test_a_nested_append_during_flush_fsync_is_written_before_the_lock_is_released(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "egress.jsonl"
    clock = FakeClock(NOW)
    w = mirror_writer(path, clock, interval_ms=50)
    w.append(make_row(0), durable="group")  # dirty, no fsync yet
    real_fsync = os.fsync
    nested: list[Committed] = []

    def hook_fires(fd: int) -> None:
        if not nested:
            nested.append(w.append(make_row(5, call_kind="socket"), durable="every_row"))
        real_fsync(fd)

    monkeypatch.setattr(egress_log.os, "fsync", hook_fires)
    done = threading.Event()

    def run() -> None:
        asyncio.run(w.flush())
        done.set()

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout=5)
    assert done.is_set(), "nested append during flush deadlocked"
    assert nested[0].seq == 2
    assert [r["seq"] for r in lines(path)] == [1, 2]
    w.close()


@posix_only
def test_creating_the_mirror_fsyncs_its_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    synced: list[int] = []
    real_fsync = os.fsync

    def spy(fd: int) -> None:
        synced.append(fd)
        real_fsync(fd)

    monkeypatch.setattr(egress_log.os, "fsync", spy)
    w = mirror_writer(tmp_path / "logs" / "egress.jsonl")
    assert len(synced) == 1  # the new directory entry, before any row
    w.close()


@posix_only
@posix_only
def test_a_lock_error_other_than_contention_starts_broken_with_its_cause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_locks(fd: int, operation: int) -> None:
        raise OSError(errno.ENOLCK, "No locks available")

    monkeypatch.setattr(egress_log.fcntl, "flock", no_locks)
    w = mirror_writer(tmp_path / "egress.jsonl")
    monkeypatch.undo()
    assert w.chain_broken
    with pytest.raises(AuditUnavailable, match="ENOLCK"):
        w.append(make_row(), durable="every_row")
    w.close()


@posix_only
@posix_only
def test_contention_names_the_other_writer(tmp_path: Path) -> None:
    path = tmp_path / "egress.jsonl"
    first = mirror_writer(path)
    second = mirror_writer(path)
    with pytest.raises(AuditUnavailable, match="another ChainWriter holds the mirror"):
        second.append(make_row(), durable="every_row")
    second.close()
    first.close()
