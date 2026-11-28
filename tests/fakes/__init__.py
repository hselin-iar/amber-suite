"""In-memory fakes for every port in amber.core.ports (DOC3-overall §3.0).

These are the stubs Tracks B and C run on until SP2-SP5 (published with SP1). They never touch
the network, the real clock or the disk.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from amber.core.contract.events import RunEvent, TraceBlobRef
from amber.core.contract.registries import DataClass
from amber.core.ports import ChatCompletion, FetchResult, SearchHit

__all__ = [
    "FakeBlobStore",
    "FakeClock",
    "FakeEventSink",
    "FakeFetchProvider",
    "FakeLLMClient",
    "FakeRegistrySource",
    "FakeSearchProvider",
]

_EPOCH = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


@dataclass
class FakeClock:
    """Fixed time that only moves when a test calls advance()."""

    current: datetime = _EPOCH

    def now(self) -> datetime:
        return self.current

    def today(self) -> date:
        return self.current.date()

    def advance(self, delta: timedelta) -> None:
        self.current += delta


@dataclass
class FakeLLMClient:
    """Returns queued replies in order and records every call."""

    replies: list[str] = field(default_factory=lambda: [])
    calls: list[dict[str, Any]] = field(default_factory=lambda: [])

    def chat(
        self,
        *,
        model: str,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None = None,
        response_schema: Mapping[str, Any] | None = None,
    ) -> ChatCompletion:
        self.calls.append(
            {
                "model": model,
                "messages": list(messages),
                "tools": tools,
                "response_schema": response_schema,
            }
        )
        if not self.replies:
            raise AssertionError("FakeLLMClient has no queued reply")
        text = self.replies.pop(0)
        return ChatCompletion(
            text=text,
            model_id=model,
            finish_reason="stop",
            tokens_in=sum(len(str(m.get("content", ""))) for m in messages),
            tokens_out=len(text),
        )


@dataclass
class FakeSearchProvider:
    """Canned hits per query; an unknown query returns no hits."""

    hits: dict[str, list[SearchHit]] = field(default_factory=lambda: {})
    provider: str = "fake-search"
    queries: list[str] = field(default_factory=lambda: [])

    async def search(self, query: str, *, max_results: int) -> list[SearchHit]:
        self.queries.append(query)
        return self.hits.get(query, [])[:max_results]


@dataclass
class FakeFetchProvider:
    """Canned pages per URL; an unknown URL returns 404."""

    pages: dict[str, bytes] = field(default_factory=lambda: {})
    clock: FakeClock = field(default_factory=FakeClock)
    provider: str = "fake-fetch"

    async def fetch(self, url: str, *, purpose: str) -> FetchResult:
        content = self.pages.get(url)
        return FetchResult(
            url=url,
            final_url=url,
            http_status=200 if content is not None else 404,
            content=content or b"",
            content_type="text/html" if content is not None else None,
            fetched_at=self.clock.now(),
        )


@dataclass
class FakeRegistrySource:
    """Canned registry rows; a row matches when it holds every query field with that value."""

    source_id: str = "fake-registry"
    rows: list[Mapping[str, Any]] = field(default_factory=lambda: [])

    async def query(self, query: Mapping[str, str]) -> list[Mapping[str, Any]]:
        return [r for r in self.rows if all(r.get(k) == v for k, v in query.items())]


@dataclass
class FakeBlobStore:
    """Content-addressed in-memory blob store."""

    blobs: dict[str, bytes] = field(default_factory=lambda: {})
    classes: dict[str, DataClass] = field(default_factory=lambda: {})

    def put(self, data: bytes, *, scope_id: str, data_class: DataClass) -> TraceBlobRef:
        sha = hashlib.sha256(data).hexdigest()
        ref = f"blob:{scope_id}:{sha}"
        self.blobs[ref] = data
        self.classes[ref] = data_class
        return TraceBlobRef(ref=ref, sha256=sha, bytes=len(data), data_class=data_class)

    def get(self, ref: str) -> bytes:
        return self.blobs[ref]


@dataclass
class FakeEventSink:
    """Collects events in order."""

    events: list[RunEvent] = field(default_factory=lambda: [])

    def append(self, event: RunEvent) -> None:
        self.events.append(event)
