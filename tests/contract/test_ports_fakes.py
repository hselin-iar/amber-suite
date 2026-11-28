"""Every port has a fake that satisfies its Protocol (DOC3-overall §3.0)."""

from __future__ import annotations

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

    assert FakeFetchProvider().fetch("https://example.test").http_status == 404
