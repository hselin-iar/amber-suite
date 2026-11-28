"""Ports: one Protocol per outside dependency (DOC3-overall §3.0 ports and adapters).

Adapters live in core/llm, core/fetch, core/store, core/events and are injected by
core/wiring.py; fakes for tests live in tests/fakes/. DOC3 names the seven ports but not their
methods: these are the minimal shapes B and C stub against until SP2-SP5. Search, fetch and
registry ports are async with the parameter names of Track C's C1 `FetchGateway` (PR #3); the
gateway itself is the `ctx.fetch` facade above them. LLMClient is refined in A5 (core/llm).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Protocol, runtime_checkable

from amber.core.contract.events import RunEvent, TraceBlobRef
from amber.core.contract.registries import DataClass

__all__ = [
    "BlobStore",
    "ChatCompletion",
    "Clock",
    "EventSink",
    "FetchProvider",
    "FetchResult",
    "LLMClient",
    "RegistrySource",
    "SearchHit",
    "SearchProvider",
]


@dataclass(frozen=True)
class ChatCompletion:
    """One provider completion (fields as in the llm.call event, §2.14 / §2.15 C)."""

    text: str
    model_id: str
    finish_reason: str | None
    tokens_in: int
    tokens_out: int


@runtime_checkable
class LLMClient(Protocol):
    """A provider adapter behind the gateway (§3.7); specialists use ctx.llm, never this."""

    def chat(
        self,
        *,
        model: str,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None = None,
        response_schema: Mapping[str, Any] | None = None,
    ) -> ChatCompletion: ...


@dataclass(frozen=True)
class SearchHit:
    url: str
    title: str
    snippet: str | None
    rank: int


@runtime_checkable
class SearchProvider(Protocol):
    provider: str

    async def search(self, query: str, *, max_results: int) -> list[SearchHit]: ...


@dataclass(frozen=True)
class FetchResult:
    """Raw fetch outcome; core/fetch turns it into a FetchReceipt (L-4)."""

    url: str
    final_url: str
    http_status: int
    content: bytes
    content_type: str | None
    fetched_at: datetime


@runtime_checkable
class FetchProvider(Protocol):
    provider: str

    async def fetch(self, url: str, *, purpose: str) -> FetchResult: ...


@runtime_checkable
class RegistrySource(Protocol):
    """A registry snapshot loader (SAM extract, licence files, ...) addressed by source_id."""

    source_id: str

    async def query(self, query: Mapping[str, str]) -> list[Mapping[str, Any]]: ...


@runtime_checkable
class Clock(Protocol):
    """Injectable time; specialists read ctx.clock, never datetime.now()."""

    def now(self) -> datetime: ...

    def today(self) -> date: ...


@runtime_checkable
class BlobStore(Protocol):
    """TraceBlob storage with a data_class on every blob (§2.15 A)."""

    def put(self, data: bytes, *, scope_id: str, data_class: DataClass) -> TraceBlobRef: ...

    def get(self, ref: str) -> bytes: ...


@runtime_checkable
class EventSink(Protocol):
    """Append-only RunEvent sink (store writer, SSE fan-out)."""

    def append(self, event: RunEvent) -> None: ...
