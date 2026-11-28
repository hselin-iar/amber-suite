import asyncio
from collections.abc import Mapping, Sequence
from datetime import datetime
from hashlib import sha256
from typing import Literal
from urllib.parse import urlsplit

from html.parser import HTMLParser
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .fetch_http import REDIRECTS, domain, redirect_target, unavailable
from .fetch_snapshot import read_response
from .receipts import FetchReceipt, ReceiptCheck, content_hash
from .registry_energystar import RegistryRecordView, query_snapshot
from .search_brave import BRAVE_HOST, brave_policy, search_brave
from .search_snapshot import search_pages
from .terms import SourcePolicy

Mode = Literal["ONLINE", "OFFLINE_SNAPSHOT"]  # TODO(SP1)
Refusal = Literal["TERMS_RESTRICTED", "EGRESS_DENIED", "SOURCE_UNAVAILABLE", "OFFLINE_NO_SNAPSHOT"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Hit(StrictModel):
    hit_id: str
    snapshot_page_id: str | None
    title: str
    url: str


class SearchResponse(StrictModel):
    query_hash: str
    provider: str
    result_count: int
    hits: list[Hit]


class FetchTarget(StrictModel):
    hit_id: str | None = None
    snapshot_page_id: str | None = None
    link_id: str | None = None

    @model_validator(mode="after")
    def exactly_one_id(self):
        if sum(bool(value) for value in (self.hit_id, self.snapshot_page_id, self.link_id)) != 1:
            raise ValueError("Provide exactly one target ID")
        return self


class Link(StrictModel):
    link_id: str
    anchor_text: str = Field(max_length=80)
    same_registrable_domain: bool


class FetchedPage(StrictModel):
    receipt: FetchReceipt
    document_id: str
    content_type: str
    page_count: int
    links: list[Link]
    robots: Literal["allowed", "absent"]


class FetchRefused(StrictModel):
    code: Refusal
    rule_id: Literal["PD-S2", "PD-S6", "EGRESS", "SOURCE"]
    host: str
    detail: str


class ChannelPage(StrictModel):
    link_id: str
    source_id: str
    label: str
    terms_ok: bool


def _host(url: str) -> str:
    return urlsplit(url).hostname or ""


def _id(text: str) -> str:
    return sha256(text.encode()).hexdigest()


def _refuse(code: Refusal, url: str, detail: str) -> FetchRefused:
    rule = {"TERMS_RESTRICTED": "PD-S2", "EGRESS_DENIED": "EGRESS"}.get(code, "SOURCE")
    return FetchRefused(code=code, rule_id=rule, host=_host(url), detail=detail)


class _Anchors(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.links = []
        self._href = None
        self._text = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.links.append((self._href, " ".join(" ".join(self._text).split())))
            self._href = None


class FetchGateway:
    def __init__(self, *, mode: Mode, policies, snapshots, ledger, register_web, clock,
                 http=None, evaluation=False, brave_api_key=None, registries=(), sleep=asyncio.sleep,
                 egress_error=PermissionError, transport_error=OSError):
        self.mode = mode
        self._policies = policies
        self._snapshots = snapshots
        self._ledger = ledger
        self._register_web = register_web
        self._clock = clock
        self._http = http
        self._evaluation = evaluation
        self._brave_api_key = brave_api_key
        self._registries = tuple(registries)
        self._sleep = sleep
        self._egress_error = egress_error
        self._transport_error = transport_error
        self._hits: dict[str, Hit] = {}
        self._links: dict[str, str] = {}

    def source_policy(self, host: str) -> SourcePolicy:
        host = host.lower().rstrip(".")
        policy = self._policies.get(host) or SourcePolicy(host=host)
        return brave_policy(policy) if host == BRAVE_HOST else policy

    def maker_domains(self, equipment_class: str) -> frozenset[str]:
        return frozenset(domain(row.host) for row in self._policies.values()
                         if row.terms_ok and equipment_class in row.equipment_classes)

    async def search(self, q: str, *, class_hint: str | None, max_results: int) -> SearchResponse:
        if self.mode != "ONLINE" or self._evaluation or self._http is None:
            raise PermissionError("EGRESS_DENIED")
        if not self.source_policy(BRAVE_HOST).terms_ok or not self._brave_api_key:
            raise PermissionError("TERMS_RESTRICTED")
        rows = await search_brave(self._http, q, max_results, self._brave_api_key, self._sleep) if max_results > 0 else []
        return self._search_response(q, "brave", [(None, row["title"], row["url"]) for row in rows])

    async def search_snapshot(self, q: str, *, source_ids: Sequence[str] | None, max_results: int) -> SearchResponse:
        eligible = (page for page in self._snapshots.pages.values() if self._snapshot_allowed(page))
        rows = search_pages(eligible, q, source_ids, max_results)
        return self._search_response(q, "snapshot", rows)

    def _search_response(self, query, provider, rows):
        hits = [Hit(hit_id=_id(f"{provider}:{page_id}:{url}"), snapshot_page_id=page_id,
                    title=title, url=url) for page_id, title, url in rows]
        self._hits.update((hit.hit_id, hit) for hit in hits)
        return SearchResponse(query_hash=_id(query), provider=provider, result_count=len(hits), hits=hits)

    def channel_pages(self, source_id: str, region_key: str) -> list[ChannelPage]:
        pages = []
        for row in self._policies.values():
            if row.source_id != source_id:
                continue
            for page in row.channel_pages:
                if page.region_key != region_key:
                    continue
                link_id = _id(page.url)
                self._links[link_id] = page.url
                pages.append(ChannelPage(link_id=link_id, source_id=source_id, label=page.label,
                                         terms_ok=self.source_policy(_host(page.url)).terms_ok))
        return pages

    async def fetch(self, target: FetchTarget, *, purpose: Literal["verify_candidate"]) -> FetchedPage | FetchRefused:
        hit = self._hits.get(target.hit_id)
        page_id = target.snapshot_page_id or (hit.snapshot_page_id if hit else None)
        page = self._snapshots.pages.get(page_id)
        url = page.url if page else hit.url if hit else self._links.get(target.link_id, "")
        if not url:
            code = "OFFLINE_NO_SNAPSHOT" if self.mode == "OFFLINE_SNAPSHOT" else "SOURCE_UNAVAILABLE"
            return _refuse(code, url, "target ID is unknown")
        if page is None and self.mode == "OFFLINE_SNAPSHOT":
            page = next((item for item in self._snapshots.pages.values() if item.url == url), None)
        if page is not None and (self.mode == "OFFLINE_SNAPSHOT" or page_id):
            return await self._replay(page)
        if self.mode != "ONLINE":
            return _refuse("OFFLINE_NO_SNAPSHOT", url, "target has no active snapshot")
        if self._evaluation or self._http is None:
            return _refuse("EGRESS_DENIED", url, "online transport is disabled")
        return await self._online(url, purpose)

    def _snapshot_allowed(self, page):
        policy = self.source_policy(_host(page.url))
        return (policy.terms_ok and policy.storage_allowed is True
                and (not self._evaluation or policy.benchmark_allowed)
                and page.robots != "disallowed")

    async def _replay(self, page):
        policy = self.source_policy(_host(page.url))
        if not policy.terms_ok or policy.storage_allowed is not True:
            return _refuse("TERMS_RESTRICTED", page.url, "snapshot terms do not permit use")
        if self._evaluation and not policy.benchmark_allowed:
            return _refuse("TERMS_RESTRICTED", page.url, "snapshot terms do not permit benchmarking")
        if page.robots == "disallowed":
            return _refuse("SOURCE_UNAVAILABLE", page.url, "robots denied the snapshot")
        try:
            response = read_response(page)
        except (OSError, ValueError):
            response = None
        if response is None or content_hash(response[2]) != page.content_hash:
            return _refuse("SOURCE_UNAVAILABLE", page.url, "WARC content hash mismatch or record missing")
        status, content_type, body = response
        return await self._materialize(page.url, page.url, status, content_type, body, page.robots,
                                       "snapshot", page.fetched_at, page.warc_record_id)

    async def _online(self, url, purpose, *, liveness_only=False):
        final_url = url
        for count in range(4):
            policy = self.source_policy(_host(final_url))
            if not policy.terms_ok:
                return _refuse("TERMS_RESTRICTED", final_url, "automation terms are missing or restricted")
            try:
                robots = await self._http.robots(final_url)
                if robots == "disallowed":
                    return _refuse("SOURCE_UNAVAILABLE", final_url, "robots denied the request")
                response = await self._http.get(final_url, purpose)
            except self._egress_error:
                return _refuse("EGRESS_DENIED", final_url, "egress guard denied the request")
            except (self._transport_error, TimeoutError):
                return _refuse("SOURCE_UNAVAILABLE", final_url, "source could not be reached")
            if response.status_code not in REDIRECTS:
                if liveness_only:
                    if unavailable(response.status_code, response.text if "text/html" in response.headers.get("content-type", "") else ""):
                        return _refuse("SOURCE_UNAVAILABLE", final_url, "source is unavailable")
                    return None
                return await self._materialize(
                    url, final_url, response.status_code, response.headers.get("content-type"),
                    response.content, robots, "http", self._clock(), None,
                )
            location = response.headers.get("location")
            following = redirect_target(final_url, location, count) if location else None
            if not following:
                return _refuse("SOURCE_UNAVAILABLE", final_url, "redirect domain or limit check failed")
            final_url = following
        raise AssertionError("redirect limit was not enforced")

    async def _materialize(self, url, final_url, status, content_type, body, robots,
                           provider, fetched_at: datetime, warc_record_id):
        content_type = (content_type or "").split(";", 1)[0].strip().lower()
        text = body.decode("utf-8", errors="replace") if content_type == "text/html" else ""
        if unavailable(status, text) or content_type not in {"text/html", "application/pdf", "text/plain"}:
            return _refuse("SOURCE_UNAVAILABLE", final_url, "unsupported or gated source response")
        document_id, page_count = await self._register_web(final_url, body, content_type)
        links = []
        if text and self.source_policy(_host(final_url)).terms_ok:
            for href, label in _Anchors(text).links:
                target = redirect_target(final_url, href, 0)
                if target:
                    link_id = _id(target)
                    self._links[link_id] = target
                    links.append(Link(link_id=link_id, anchor_text=label[:80],
                                      same_registrable_domain=True))
        policy = self.source_policy(_host(final_url))
        receipt = self._ledger.write(
            url=url, final_url=final_url, http_status=status, fetched_at=fetched_at,
            content_hash=content_hash(body), warc_record_id=warc_record_id, provider=provider,
            terms_decision="allowed" if policy.storage_allowed is True else "transient_only",
            liveness_checked_at=None,
        )
        return FetchedPage(receipt=receipt, document_id=document_id, content_type=content_type,
                           page_count=page_count, links=links, robots=robots)

    def get_receipt(self, receipt_id: str) -> FetchReceipt | None:
        return self._ledger.get(receipt_id)

    def check_receipt(self, receipt_id: str) -> ReceiptCheck:
        return self._ledger.check(receipt_id, self._snapshots.read)

    async def check_liveness(self, receipt_id: str) -> FetchReceipt:
        receipt = self.get_receipt(receipt_id)
        if receipt is None:
            raise KeyError(receipt_id)
        if self.mode == "OFFLINE_SNAPSHOT" or self._evaluation or self._http is None:
            return receipt
        result = await self._online(receipt.url, "check_liveness", liveness_only=True)
        if isinstance(result, FetchRefused):
            raise RuntimeError(result.code)
        return self._ledger.mark_liveness(receipt_id, self._clock())

    async def registry_query(self, source_id: str, query: Mapping[str, str]) -> list[RegistryRecordView]:
        return query_snapshot(self._registries, query) if source_id == "energystar_ups" else []
