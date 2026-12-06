import asyncio
import re
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AbstractContextManager
from time import monotonic
from typing import Protocol
from urllib.parse import urljoin, urlsplit

from protego import Protego
from tldextract import TLDExtract

from .terms import Robots

USER_AGENT = "AmberFetch"
REDIRECTS = {301, 302, 303, 307, 308}
_domains = TLDExtract(cache_dir=None, suffix_list_urls=(), include_psl_private_domains=True)


def domain(host: str) -> str:
    parsed = _domains(host)
    if parsed.top_domain_under_public_suffix:
        return parsed.top_domain_under_public_suffix
    if host.endswith(".example") and parsed.domain == "example" and parsed.subdomain:
        return parsed.subdomain.split(".")[-1] + ".example"
    return host


def redirect_target(url: str, location: str, count: int) -> str | None:
    try:
        target = urljoin(url, location)
        parts = urlsplit(target)
        original = urlsplit(url)
        if (
            count < 3
            and parts.scheme in {"http", "https"}
            and parts.hostname
            and not parts.username
            and not parts.password
            and domain(parts.hostname) == domain(original.hostname or "")
        ):
            return target
    except ValueError:
        pass
    return None


def robots_decision(status: int | None, body: str, url: str) -> Robots:
    if status is not None and 400 <= status < 500:
        return "absent"
    if status is None or not 200 <= status < 300:
        return "disallowed"
    return "allowed" if Protego.parse(body).can_fetch(url, USER_AGENT) else "disallowed"


def unavailable(status: int, text: str) -> bool:
    if not 200 <= status < 300:
        return True
    return bool(
        re.search(
            r"<form\b|type\s*=\s*['\"]?password\b|"
            r"<noscript[^>]*>[^<]*(?:enable|requires?) javascript|domain (?:is |for )?sale",
            text,
            re.IGNORECASE,
        )
    )


class HttpResponse(Protocol):
    @property
    def status_code(self) -> int: ...
    @property
    def content(self) -> bytes: ...
    @property
    def text(self) -> str: ...
    @property
    def headers(self) -> Mapping[str, str]: ...
    def json(self) -> object: ...


class HttpClient(Protocol):
    async def get(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        follow_redirects: bool,
        params: Mapping[str, str | int] | None = None,
    ) -> HttpResponse: ...


class CallContext(Protocol):
    def __call__(
        self,
        *,
        caller: str,
        purpose: str,
        channel: str,
        call_kind: str,
        field_paths: tuple[str, ...],
    ) -> AbstractContextManager[None]: ...


class HostPacer:
    def __init__(
        self,
        interval: float = 1,
        clock: Callable[[], float] = monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if interval < 1:
            raise ValueError("Minimum host interval is one second")
        self.interval = interval
        self.clock = clock
        self.sleep = sleep
        self._next: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def wait(self, host: str) -> None:
        async with self._locks.setdefault(host, asyncio.Lock()):
            delay = self._next.get(host, 0) - self.clock()
            if delay > 0:
                await self.sleep(delay)
            self._next[host] = self.clock() + self.interval


class HttpFetch:
    def __init__(
        self,
        get_http_client: Callable[[str, str], HttpClient],
        call_context: CallContext,
        pacer: HostPacer,
        *,
        caller: str,
        transport_error: type[Exception] = OSError,
    ) -> None:
        self._get_http_client = get_http_client
        self._call_context = call_context
        self._pacer = pacer
        self._caller = caller
        self._transport_error = transport_error
        self._robots: dict[str, tuple[float, int | None, str]] = {}
        self._robots_locks: dict[str, asyncio.Lock] = {}

    async def get(
        self,
        url: str,
        purpose: str,
        *,
        headers: Mapping[str, str] | None = None,
        params: Mapping[str, str | int] | None = None,
    ) -> HttpResponse:
        host = urlsplit(url).hostname
        if host is None:
            raise ValueError("HTTP URL requires a hostname")
        await self._pacer.wait(host)
        call_kind = "search" if (purpose == "search" or purpose.startswith("search.")) else "fetch"
        with self._call_context(
            caller=self._caller,
            purpose=purpose,
            channel="core.fetch",
            call_kind=call_kind,
            field_paths=(),
        ):
            client = self._get_http_client(self._caller, purpose)
            return await client.get(
                url,
                headers={"User-Agent": USER_AGENT, **(headers or {})},
                follow_redirects=False,
                params=params,
            )

    async def robots(self, url: str) -> Robots:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        async with self._robots_locks.setdefault(origin, asyncio.Lock()):
            now = self._pacer.clock()
            expires, status, body = self._robots.get(origin, (0, None, ""))
            if now >= expires:
                try:
                    response = await self.get(origin + "/robots.txt", "fetch.robots")
                    status, body = response.status_code, response.text
                except PermissionError:
                    raise
                except (self._transport_error, TimeoutError):
                    status, body = None, ""
                self._robots[origin] = self._pacer.clock() + 86400, status, body
        return robots_decision(status, body, url)
