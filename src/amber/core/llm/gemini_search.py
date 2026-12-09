"""Gemini REST grounding helpers (`google_search` and `url_context`) inside `core/llm`."""

from __future__ import annotations

import asyncio
import html as html_lib
import ipaddress
import re
import socket
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

import httpx
import pypdfium2 as pdfium  # pyright: ignore[reportMissingTypeStubs]

from amber.core.llm.egress_stub import GetHttpClient, egress_refusal
from amber.core.llm.errors import EgressDenied, ModelUnavailable, QuotaExceeded
from amber.core.llm.models import ModelEntry
from amber.core.llm.openai_compat import OpenAICompatAdapter, byok_key
from amber.core.llm.quota import note_quota

__all__ = [
    "GeminiSearchClient",
    "WebSearchOutcome",
    "WebSource",
    "native_gemini_base_url",
    "strip_html",
]

TINYFISH_URL = "https://api.search.tinyfish.ai"
MAX_URLS = 5
MAX_REDIRECTS = 5
MAX_BYTES = 2_000_000
MAX_PDF_BYTES = 15_000_000  # a PDF cut short cannot be opened at all
MAX_PDF_PAGES = 20
TOTAL_TIMEOUT_S = 45.0
_REDIRECTS = frozenset({301, 302, 303, 307, 308})
_HIDDEN_TAG = re.compile(r"(script|style|noscript)\b", re.IGNORECASE)
_HIDDEN_END = {
    name: re.compile(f"</{name}", re.IGNORECASE) for name in ("script", "style", "noscript")
}

Resolve = Callable[[str, int], Awaitable[list[str]]]


class _Refused(ValueError):
    """A URL that is not fetched (scheme, address or redirect limit)."""


async def _resolve_host(host: str, port: int) -> list[str]:
    found = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in found]


def _is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    # is_global covers loopback, link-local, private and shared ranges
    return ip.is_global and not (ip.is_multicast or ip.is_reserved)


def strip_html(raw: str) -> str:
    """Visible text of a page, in one forward pass (hostile input cannot make it quadratic)."""
    out: list[str] = []
    pos = 0
    while (start := raw.find("<", pos)) != -1:
        out.append(raw[pos:start])
        hidden = _HIDDEN_TAG.match(raw, start + 1)
        if hidden is not None:
            end = _HIDDEN_END[hidden.group(1).lower()].search(raw, hidden.end())
            start = end.start() if end is not None else len(raw)
        close = raw.find(">", start)
        pos = len(raw) if close == -1 else close + 1
    out.append(raw[pos:])
    return " ".join(html_lib.unescape(" ".join(out)).split())


@dataclass(frozen=True)
class WebSource:
    title: str
    url: str
    snippet: str | None = None
    text: str = ""
    """The page's own text, when it was fetched here (not by the model provider)."""


@dataclass(frozen=True)
class WebSearchOutcome:
    query: str
    summary: str
    queries: tuple[str, ...]
    sources: tuple[WebSource, ...]
    provider: str
    model_id: str
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: int = 0
    quota_exceeded: bool = False
    error: str | None = None


def native_gemini_base_url(base_url: str) -> str:
    clean = base_url.rstrip("/")
    if clean.endswith("/openai"):
        clean = clean[: -len("/openai")]
    return clean


def _parse_retry_after(raw: str | None) -> float | None:
    if raw is None:
        return None
    try:
        val = float(raw.strip())
    except ValueError:
        return None
    return val if val >= 0 else None


def _extract_grounding(
    payload: Mapping[str, Any], max_results: int
) -> tuple[str, tuple[str, ...], tuple[WebSource, ...], int, int]:
    candidates = cast(list[Mapping[str, Any]], payload.get("candidates") or [])
    text_parts: list[str] = []
    queries: list[str] = []
    sources: list[WebSource] = []
    seen_urls: set[str] = set()
    if candidates:
        c0 = candidates[0]
        content = cast(Mapping[str, Any], c0.get("content") or {})
        for part in cast(list[Mapping[str, Any]], content.get("parts") or []):
            t = part.get("text")
            if isinstance(t, str) and t:
                text_parts.append(t)
        gm = cast(Mapping[str, Any], c0.get("groundingMetadata") or {})
        for q in cast(list[Any], gm.get("webSearchQueries") or []):
            if isinstance(q, str) and q:
                queries.append(q)
        for chunk in cast(list[Mapping[str, Any]], gm.get("groundingChunks") or []):
            web = chunk.get("web")
            if not isinstance(web, Mapping):
                continue
            web_m = cast(Mapping[str, Any], web)
            url = str(web_m.get("uri") or "").strip()
            title = str(web_m.get("title") or url).strip()
            if url and url not in seen_urls:
                seen_urls.add(url)
                sources.append(WebSource(title=title or url, url=url))
                if len(sources) >= max_results:
                    break
        ucm = cast(Mapping[str, Any], c0.get("urlContextMetadata") or {})
        for entry in cast(list[Mapping[str, Any]], ucm.get("urlMetadata") or []):
            url = str(entry.get("retrievedUrl") or "").strip()
            status = str(entry.get("urlRetrievalStatus") or "").strip() or None
            if url and url not in seen_urls:
                seen_urls.add(url)
                sources.append(WebSource(title=url, url=url, snippet=status))
                if len(sources) >= max_results:
                    break
    usage = cast(Mapping[str, Any], payload.get("usageMetadata") or {})
    tokens_in = int(usage.get("promptTokenCount") or 0)
    tokens_out = int(usage.get("candidatesTokenCount") or 0)
    return "\n".join(text_parts).strip(), tuple(queries), tuple(sources), tokens_in, tokens_out


class GeminiSearchClient:
    """Calls Gemini native `generateContent` with `google_search` or `url_context`."""

    def __init__(
        self,
        get_http_client: GetHttpClient,
        *,
        environ: Mapping[str, str] | None = None,
        primary_hosts: frozenset[str] = frozenset(),
        resolve: Resolve | None = None,
    ) -> None:
        self._get_http_client = get_http_client
        self._environ = environ
        self._primary_hosts = primary_hosts
        self._resolve = resolve

    def _api_key(self, entry: ModelEntry, environ: Mapping[str, str]) -> str:
        if entry.api_key_env is None:
            raise ModelUnavailable(f"{entry.alias}: search requires an API key", role=entry.alias)
        key = byok_key(entry, environ, self._primary_hosts)
        if not key:
            raise ModelUnavailable(
                f"{entry.alias}: BYOK key env {entry.api_key_env} is not set", role=entry.alias
            )
        return key

    @staticmethod
    def _is_openai_endpoint(entry: ModelEntry) -> bool:
        return entry.provider == "byok:openai" or "api.openai.com" in entry.base_url

    async def _check_url(self, url: httpx.URL) -> None:
        if url.scheme not in ("http", "https") or not url.host:
            raise _Refused("refused: only http and https URLs are read")
        port = url.port or (443 if url.scheme == "https" else 80)
        resolve = self._resolve or _resolve_host
        addresses = await resolve(url.raw_host.decode("ascii"), port)
        if not addresses or not all(_is_public(a) for a in addresses):
            raise _Refused("refused: the host is not a public address")

    async def _get_public(
        self, http: httpx.AsyncClient, raw_url: str
    ) -> tuple[int, str, str, bytes]:
        """`(status, content_type, encoding, body)`, following redirects by hand so every hop
        is checked; the body is cut at `MAX_BYTES` (`MAX_PDF_BYTES` for a PDF)."""
        url = httpx.URL(raw_url)
        for _ in range(MAX_REDIRECTS + 1):
            await self._check_url(url)
            async with http.stream(
                "GET",
                url,
                timeout=120.0,
                follow_redirects=False,
                headers={"User-Agent": "AmberProcurementBot/1.0", "Accept-Encoding": "identity"},
            ) as resp:
                location = resp.headers.get("location")
                if resp.status_code in _REDIRECTS and location:
                    url = url.join(location)
                    continue
                is_pdf = "pdf" in resp.headers.get("content-type", "").lower() or str(
                    url.path
                ).lower().endswith(".pdf")
                limit = MAX_PDF_BYTES if is_pdf else MAX_BYTES
                body = bytearray()
                if resp.status_code < 400:
                    async for chunk in resp.aiter_bytes():
                        body += chunk
                        if len(body) >= limit:
                            break
                return (
                    resp.status_code,
                    resp.headers.get("content-type", "").lower(),
                    resp.charset_encoding or "utf-8",
                    bytes(body[:limit]),
                )
        raise _Refused(f"refused: more than {MAX_REDIRECTS} redirects")

    @staticmethod
    def _page_text(url: str, ctype: str, encoding: str, body: bytes) -> str:
        """The readable text; empty when there is none. Not thread-safe for PDFs (pdfium)."""
        if "pdf" in ctype or body.startswith(b"%PDF"):
            try:
                document = pdfium.PdfDocument(body)
                try:
                    count = min(len(document), MAX_PDF_PAGES)
                    pages = [document[i].get_textpage().get_text_range() for i in range(count)]
                finally:
                    document.close()
            except pdfium.PdfiumError:
                return ""
            return "\n".join(pages).strip()
        try:
            text = body.decode(encoding, errors="replace")
        except LookupError:
            text = body.decode("utf-8", errors="replace")
        if "html" in ctype or "<html" in text[:512].lower():
            return strip_html(text)
        return text.strip()

    async def _read_urls_http(
        self,
        entry: ModelEntry,
        urls: Sequence[str],
        prompt: str,
        *,
        environ: Mapping[str, str],
        caller: str,
        purpose: str,
        source_only: bool = False,
    ) -> WebSearchOutcome:
        """Fetch URLs directly over HTTP and summarize via OpenAI-compatible chat endpoint."""
        started = time.monotonic()
        sources: list[WebSource] = []
        excerpts: list[str] = []
        errors: list[str] = []
        if len(urls) > MAX_URLS:
            errors.append(f"{len(urls) - MAX_URLS} URL(s) over the limit of {MAX_URLS} not read")
        deadline = asyncio.get_running_loop().time() + TOTAL_TIMEOUT_S
        async with self._get_http_client(caller, purpose) as http:
            for u in urls[:MAX_URLS]:
                try:
                    async with asyncio.timeout_at(deadline):
                        status, ctype, encoding, body = await self._get_public(http, u)
                    if status >= 400:
                        errors.append(f"{u} (HTTP {status})")
                        sources.append(WebSource(title=u, url=u, snippet=f"HTTP_{status}"))
                        continue
                    if "pdf" in ctype or body.startswith(b"%PDF"):
                        text = self._page_text(u, ctype, encoding, body)  # pdfium: this thread
                    else:
                        text = await asyncio.to_thread(self._page_text, u, ctype, encoding, body)
                    if not text:
                        errors.append(f"{u} (no readable text in it)")
                        sources.append(WebSource(title=u, url=u, snippet="NO_READABLE_TEXT"))
                        continue
                    sources.append(
                        WebSource(
                            title=u,
                            url=u,
                            snippet="URL_RETRIEVAL_STATUS_SUCCESS",
                            text=text[:40_000],
                        )
                    )
                    excerpts.append(f"URL: {u}\n{text[:12000]}")
                except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError) as exc:
                    blocked = egress_refusal(exc)
                    if blocked is not None:
                        raise EgressDenied(str(blocked), role=entry.alias) from exc
                    errors.append(f"{u} ({type(exc).__name__}: {exc})")
                    sources.append(WebSource(title=u, url=u, snippet=f"ERROR: {exc}"))

        if not excerpts:
            return WebSearchOutcome(
                query=prompt,
                summary="",
                queries=(prompt,),
                sources=tuple(sources),
                provider=entry.provider,
                model_id=entry.model_id,
                latency_ms=round((time.monotonic() - started) * 1000),
                error="URL retrieval failed: " + "; ".join(errors)
                if errors
                else "No readable URL content",
            )

        if source_only:
            return WebSearchOutcome(
                query=prompt,
                summary="",
                queries=(prompt,),
                sources=tuple(sources),
                provider=entry.provider,
                model_id=entry.model_id,
                latency_ms=round((time.monotonic() - started) * 1000),
                error="Partial URL failures: " + "; ".join(errors) if errors else None,
            )

        adapter = OpenAICompatAdapter(
            self._get_http_client, environ=environ, primary_hosts=self._primary_hosts
        )
        comp = await adapter.complete(
            entry,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Extract exact technical ratings, model numbers, certifications, and "
                        "discrepancies from the fetched web pages. Quote numbers verbatim."
                    ),
                },
                {
                    "role": "user",
                    "content": f"Question: {prompt}\n\nFetched content:\n"
                    + "\n\n---\n\n".join(excerpts),
                },
            ],
            caller=caller,
            purpose=purpose,
        )
        return WebSearchOutcome(
            query=prompt,
            summary=(comp.text or "").strip(),
            queries=(prompt,),
            sources=tuple(sources),
            provider=entry.provider,
            model_id=comp.model_id,
            tokens_in=comp.tokens_in,
            tokens_out=comp.tokens_out,
            latency_ms=round((time.monotonic() - started) * 1000),
            error="Partial URL failures: " + "; ".join(errors) if errors else None,
        )

    async def search_tinyfish(
        self,
        query: str,
        api_key: str,
        *,
        caller: str = "core",
        purpose: str = "llm.chat",
        max_results: int = 5,
    ) -> WebSearchOutcome:
        """One TinyFish search. A failure is an outcome with `error`, never an exception, except a
        refusal by the egress guard."""

        def failed(error: str, *, quota: bool = False) -> WebSearchOutcome:
            return WebSearchOutcome(
                query=query,
                summary="",
                queries=(query,),
                sources=(),
                provider="tinyfish",
                model_id="search",
                quota_exceeded=quota,
                error=error,
            )

        try:
            async with self._get_http_client(caller, purpose) as http:
                resp = await http.get(
                    TINYFISH_URL,
                    params={"query": query},
                    headers={"X-API-Key": api_key},
                    timeout=120.0,
                )
        except httpx.HTTPError as exc:
            blocked = egress_refusal(exc)
            if blocked is not None:
                raise EgressDenied(str(blocked)) from exc
            return failed("the search service could not be reached")
        if resp.status_code != 200:
            return failed(
                f"the search service answered HTTP {resp.status_code}",
                quota=resp.status_code in (402, 429),
            )
        try:
            rows = cast(list[Mapping[str, Any]], resp.json()["results"])
            sources = tuple(
                WebSource(
                    title=str(row.get("title") or row["url"]),
                    url=str(row["url"]),
                    snippet=str(row.get("snippet") or ""),
                )
                for row in rows
                if str(row.get("url") or "").startswith("https://")
            )[:max_results]
        except (ValueError, KeyError, TypeError, AttributeError):
            return failed("the search service answered in an unreadable form")
        return WebSearchOutcome(
            query=query,
            summary="",
            queries=(query,),
            sources=sources,
            provider="tinyfish",
            model_id="search",
        )

    async def generate_grounded(
        self,
        entry: ModelEntry,
        *,
        prompt: str,
        tool_spec: Mapping[str, Any],
        environ: Mapping[str, str],
        caller: str = "core",
        purpose: str = "llm.chat",
        max_results: int = 5,
    ) -> WebSearchOutcome:
        api_key = self._api_key(entry, environ)
        url = f"{native_gemini_base_url(entry.base_url)}/models/{entry.model_id}:generateContent"
        started = time.monotonic()
        try:
            async with self._get_http_client(caller, purpose) as http:
                resp = await http.post(
                    url,
                    headers={"x-goog-api-key": api_key},
                    json={"contents": [{"parts": [{"text": prompt}]}], "tools": [dict(tool_spec)]},
                    timeout=120.0,
                )
        except httpx.HTTPError as exc:
            blocked = egress_refusal(exc)
            if blocked is not None:
                raise EgressDenied(str(blocked), role=entry.alias) from exc
            raise ModelUnavailable(
                f"{entry.alias}: {entry.provider} unreachable", role=entry.alias, retryable=True
            ) from exc
        except PermissionError as exc:
            if egress_refusal(exc) is None:
                raise
            raise EgressDenied(str(exc), role=entry.alias) from exc

        latency_ms = round((time.monotonic() - started) * 1000)
        if resp.status_code == 429:
            hit = QuotaExceeded(
                f"{entry.alias}: {entry.provider} answered HTTP 429 on google_search",
                role=entry.alias,
                retry_after_s=_parse_retry_after(resp.headers.get("retry-after")),
            )
            note_quota(hit)
            raise hit
        if resp.status_code >= 400:
            raise ModelUnavailable(
                f"{entry.alias}: {entry.provider} answered HTTP {resp.status_code}",
                role=entry.alias,
                retryable=resp.status_code in {408, 409, 500, 502, 503, 504},
            )
        data = cast(Mapping[str, Any], resp.json())
        summary, queries, sources, tok_in, tok_out = _extract_grounding(data, max_results)
        err: str | None = None
        if "url_context" in tool_spec and sources:
            failed_urls = [
                f"{s.url} ({s.snippet})"
                for s in sources
                if s.snippet and s.snippet != "URL_RETRIEVAL_STATUS_SUCCESS"
            ]
            if len(failed_urls) == len(sources):
                err = "URL retrieval failed: " + "; ".join(failed_urls)
        return WebSearchOutcome(
            query=prompt,
            summary=summary,
            queries=queries or (prompt,),
            sources=sources,
            provider=entry.provider,
            model_id=entry.model_id,
            tokens_in=tok_in,
            tokens_out=tok_out,
            latency_ms=latency_ms,
            error=err,
        )

    async def search(
        self,
        entry: ModelEntry,
        query: str,
        *,
        environ: Mapping[str, str],
        caller: str = "core",
        purpose: str = "llm.chat",
        max_results: int = 5,
    ) -> WebSearchOutcome:
        if self._is_openai_endpoint(entry):
            return WebSearchOutcome(
                query=query,
                summary="",
                queries=(query,),
                sources=(),
                provider=entry.provider,
                model_id=entry.model_id,
                error=(
                    f"google_search grounding requires a Google Gemini endpoint (current provider "
                    f"is {entry.provider}); use read_web_urls for explicit URLs"
                ),
            )
        return await self.generate_grounded(
            entry,
            prompt=query,
            tool_spec={"google_search": {}},
            environ=environ,
            caller=caller,
            purpose=purpose,
            max_results=max_results,
        )

    async def read_urls(
        self,
        entry: ModelEntry,
        urls: Sequence[str],
        prompt: str,
        *,
        environ: Mapping[str, str],
        caller: str = "core",
        purpose: str = "llm.chat",
        source_only: bool = False,
    ) -> WebSearchOutcome:
        if source_only or self._is_openai_endpoint(entry):
            return await self._read_urls_http(
                entry,
                urls,
                prompt,
                environ=environ,
                caller=caller,
                purpose=purpose,
                source_only=source_only,
            )
        joined = "\n".join(urls)
        full_prompt = f"{prompt}\n\nURLs to inspect:\n{joined}".strip()
        return await self.generate_grounded(
            entry,
            prompt=full_prompt,
            tool_spec={"url_context": {}},
            environ=environ,
            caller=caller,
            purpose=purpose,
            max_results=max(len(urls), 1),
        )
