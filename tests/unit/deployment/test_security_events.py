"""SecurityEvent sink over the store (PD-7/8/11/12; L8 rebuilds restricted callers from open
PD-8 events)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import update

from amber.core.store import Store, open_store, sqlite_url
from amber.core.store.repos.deployment import SecurityEventRepo
from amber.core.store.schema_deployment import security_event
from amber.deployment.egress_types import SecurityEventRow
from amber.deployment.security_events import StoreSecurityEventSink
from tests.unit.deployment.dp_helpers import NOW, SHA


@pytest_asyncio.fixture
async def store(tmp_path: Path) -> AsyncIterator[Store]:
    s = await open_store(sqlite_url(tmp_path / "amber.db"))
    try:
        yield s
    finally:
        await s.stop()
        s.close()


def event(n: int, rule_id: str = "PD-8") -> SecurityEventRow:
    return SecurityEventRow(
        event_id=f"SEC-{n}",
        ts=NOW + timedelta(seconds=n),
        rule_id=rule_id,
        caller="bid_leveling",
        severity="blocking",
        run_id="RUN-1",
        payload_hash=SHA if rule_id != "PD-8" else None,
    )


@pytest.mark.asyncio
async def test_recorded_events_read_back_as_open_and_filter_by_rule(store: Store) -> None:
    sink = StoreSecurityEventSink(SecurityEventRepo(store))
    sink.record(event(1))
    sink.record(event(2, "PD-7"))
    sink.record(event(3))
    await sink.drain()
    assert [e.event_id for e in sink.open_events()] == ["SEC-1", "SEC-2", "SEC-3"]
    pd8 = sink.open_events(rule_id="PD-8")
    assert [e.event_id for e in pd8] == ["SEC-1", "SEC-3"]
    assert pd8[0] == event(1)


@pytest.mark.asyncio
async def test_cleared_events_are_not_open(store: Store) -> None:
    sink = StoreSecurityEventSink(SecurityEventRepo(store))
    sink.record(event(1))
    sink.record(event(2))
    await sink.drain()
    await store.write(
        lambda conn: conn.execute(
            update(security_event)
            .where(security_event.c.event_id == "SEC-1")
            .values(state="cleared", cleared_by="human:sohan", cleared_at=NOW)
        )
    )
    assert [e.event_id for e in sink.open_events(rule_id="PD-8")] == ["SEC-2"]


@pytest.mark.asyncio
async def test_record_does_not_block_and_works_from_a_worker_thread(store: Store) -> None:
    sink = StoreSecurityEventSink(SecurityEventRepo(store))
    await asyncio.to_thread(lambda: [sink.record(event(n)) for n in range(20)])
    await sink.drain()
    assert len(sink.open_events()) == 20


@pytest.mark.asyncio
async def test_a_failed_write_is_raised_by_drain(store: Store) -> None:
    sink = StoreSecurityEventSink(SecurityEventRepo(store))
    sink.record(event(1))
    sink.record(event(1))  # duplicate primary key
    with pytest.raises(Exception, match="UNIQUE"):
        await sink.drain()
    await sink.drain()  # reported once
    assert [e.event_id for e in sink.open_events()] == ["SEC-1"]


@pytest.mark.asyncio
async def test_record_with_the_store_stopped_raises(store: Store) -> None:
    sink = StoreSecurityEventSink(SecurityEventRepo(store))
    await store.stop()
    with pytest.raises(RuntimeError, match="not running"):
        sink.record(event(1))


@pytest.mark.asyncio
async def test_a_failed_write_leaves_the_sink_failed_and_bounded(store: Store) -> None:
    """A lost event (a PD-8 restriction above all) must not vanish: the sink stays failed after
    `drain()` reported it, so the guard halts (PD-5); the failure list is bounded."""
    sink = StoreSecurityEventSink(SecurityEventRepo(store))
    assert not sink.failed
    for _ in range(40):
        sink.record(event(1))  # 39 duplicates of one primary key
    with pytest.raises(Exception, match="UNIQUE"):
        await sink.drain()
    assert sink.failed
    assert 0 < len(sink.failures) <= 16
    assert all(name == "IntegrityError" for name in sink.failures)


@pytest.mark.asyncio
async def test_record_with_the_store_stopped_marks_the_sink_failed(store: Store) -> None:
    sink = StoreSecurityEventSink(SecurityEventRepo(store))
    await store.stop()
    with pytest.raises(RuntimeError):
        sink.record(event(1))
    assert sink.failed
