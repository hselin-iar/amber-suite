from contextlib import contextmanager
from dataclasses import dataclass, field


@dataclass
class FakeResponse:
    status_code: int
    content: bytes = b""
    headers: dict = field(default_factory=dict)

    @property
    def text(self):
        return self.content.decode()


# TODO(SP1): Replace the fake transport boundary when the shared spine is available.
class FakeFetchTransport:
    def __init__(self, responses):
        self.responses = responses
        self.requests = []
        self.active = None

    @contextmanager
    def call_context(self, *, caller, purpose, channel, call_kind, field_paths):
        self.active = (caller, purpose)
        try:
            yield
        finally:
            self.active = None

    def get_http_client(self, caller, purpose):
        assert self.active == (caller, purpose)
        return self

    async def get(self, url, *, headers, follow_redirects):
        assert self.active and not follow_redirects
        assert headers["User-Agent"] == "AmberFetch"
        self.requests.append(url)
        return self.responses[url]


# TODO(SP2): Replace with coordinator WEB registration.
async def register_web(url, body, content_type):
    return "WEB-00000000000000000000000000", 1
