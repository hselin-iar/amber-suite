"""`watch_quota` collects quota hits made anywhere under it, including in child tasks."""

from __future__ import annotations

import asyncio

from amber.core.llm import QuotaExceeded
from amber.core.llm.quota import note_quota, watch_quota


def _hit(retry_after_s: float | None = None) -> QuotaExceeded:
    return QuotaExceeded("alpha: HTTP 429", role="small", retry_after_s=retry_after_s)


def test_no_watch_active_records_nothing_and_does_not_raise() -> None:
    note_quota(_hit())


def test_a_watch_collects_hits_in_order() -> None:
    with watch_quota() as hits:
        note_quota(_hit(1.0))
        note_quota(_hit(2.0))
    assert [h.retry_after_s for h in hits] == [1.0, 2.0]


def test_hits_made_in_child_tasks_are_seen() -> None:
    async def child() -> None:
        note_quota(_hit(7.0))

    async def parent() -> list[QuotaExceeded]:
        with watch_quota() as hits:
            async with asyncio.TaskGroup() as group:
                group.create_task(child())
                group.create_task(child())
        return hits

    assert [h.retry_after_s for h in asyncio.run(parent())] == [7.0, 7.0]


def test_watches_nest_and_the_inner_one_is_separate() -> None:
    with watch_quota() as outer:
        with watch_quota() as inner:
            note_quota(_hit())
        note_quota(_hit())
    assert len(inner) == 1
    assert len(outer) == 1


def test_a_hit_is_not_recorded_after_the_watch_ends() -> None:
    with watch_quota() as hits:
        pass
    note_quota(_hit())
    assert hits == []
