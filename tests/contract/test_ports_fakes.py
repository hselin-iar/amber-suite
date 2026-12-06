"""Every port has a fake that satisfies its Protocol (DOC3-overall §3.0)."""

from __future__ import annotations

import asyncio
from datetime import timedelta

from amber.core import ports
from amber.core.contract import DataClass
from tests.fakes import (
    FakeBlobStore,
    FakeClock,
    FakeEventSink,
    FakeFetchProvider,
    FakeLLMClient,
    FakeRegistrySource,
    FakeSearchProvider,
)


def test_fakes_satisfy_their_protocols() -> None:
    pairs = [
        (FakeLLMClient(), ports.LLMClient),
        (FakeSearchProvider(), ports.SearchProvider),
        (FakeFetchProvider(), ports.FetchProvider),
        (FakeRegistrySource(), ports.RegistrySource),
        (FakeClock(), ports.Clock),
        (FakeBlobStore(), ports.BlobStore),
        (FakeEventSink(), ports.EventSink),
    ]
    for fake, protocol in pairs:
        assert isinstance(fake, protocol), protocol.__name__


def test_fakes_behave() -> None:
    clock = FakeClock()
    start = clock.now()
    clock.advance(timedelta(days=1))
    assert clock.now() - start == timedelta(days=1)

    llm = FakeLLMClient(replies=["ok"])
    assert llm.chat(model="m", messages=[{"role": "user", "content": "hi"}]).text == "ok"

    blobs = FakeBlobStore()
    ref = blobs.put(b"abc", scope_id="s", data_class=DataClass.PRICE)
    assert blobs.get(ref.ref) == b"abc"
    assert ref.data_class == "price"

    page = asyncio.run(
        FakeFetchProvider().fetch("https://example.test", purpose="fetch.verify_candidate")
    )
    assert page.http_status == 404
    registry = FakeRegistrySource(rows=[{"model": "G-2000", "maker": "m"}, {"model": "X"}])
    assert asyncio.run(registry.query({"model": "G-2000"})) == [{"model": "G-2000", "maker": "m"}]
    assert asyncio.run(FakeSearchProvider().search("generator", max_results=5)) == []
