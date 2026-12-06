"""Quota hits seen during a block of work, for callers that must pause instead of scoring an outage.

A 429 surfaces as `QuotaExceeded`, which specialists treat like any `ModelUnavailable` and turn
into a `MODEL_UNAVAILABLE` envelope. An eval harness cannot see the exception then, so the adapter
also records it here: `with watch_quota() as hits:` collects every hit made under the block,
including from child tasks (the list is shared through a context variable). Nothing is recorded
when no watch is active.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar

from amber.core.llm.errors import QuotaExceeded

__all__ = ["note_quota", "watch_quota"]

_ACTIVE: ContextVar[list[QuotaExceeded] | None] = ContextVar("amber_quota_watch", default=None)


@contextmanager
def watch_quota() -> Generator[list[QuotaExceeded]]:
    """Collect the quota hits recorded while the block runs."""
    hits: list[QuotaExceeded] = []
    token = _ACTIVE.set(hits)
    try:
        yield hits
    finally:
        _ACTIVE.reset(token)


def note_quota(hit: QuotaExceeded) -> None:
    """Record `hit` for the innermost active watch; a no-op when there is none."""
    hits = _ACTIVE.get()
    if hits is not None:
        hits.append(hit)
