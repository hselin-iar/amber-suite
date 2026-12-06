import json
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field


@dataclass
class FakeResponse:
    status_code: int
    content: bytes = b""
    headers: dict[str, str] = field(default_factory=dict[str, str])

    @property
    def text(self) -> str:
        return self.content.decode()

    def json(self) -> object:
        return json.loads(self.content.decode())


# TODO(SP1): Replace the fake transport boundary when the shared spine is available.
class FakeFetchTransport:
    def __init__(self, responses: Mapping[str, FakeResponse]) -> None:
        self.responses = responses
        self.requests: list[str] = []
        self.calls: list[tuple[str, str, str]] = []
        self.active: tuple[str, str] | None = None

    @contextmanager
    def call_context(
        self,
        *,
        caller: str,
        purpose: str,
        channel: str,
        call_kind: str,
        field_paths: tuple[str, ...],
    ) -> Generator[None, None, None]:
        self.calls.append((caller, purpose, call_kind))
        self.active = (caller, purpose)
        try:
            yield
        finally:
            self.active = None

    def get_http_client(self, caller: str, purpose: str) -> "FakeFetchTransport":
        assert self.active == (caller, purpose)
        return self

    async def get(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        follow_redirects: bool,
        params: Mapping[str, str | int] | None = None,
    ) -> FakeResponse:
        assert self.active
        assert not follow_redirects
        assert headers["User-Agent"] == "AmberFetch"
        self.requests.append(url)
        return self.responses[url]


# TODO(SP2): Replace with coordinator WEB registration.
async def register_web(url: str, body: bytes, content_type: str) -> tuple[str, int]:
    return "WEB-00000000000000000000000000", 1
