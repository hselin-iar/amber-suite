import asyncio
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from datetime import datetime
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from amber.core.ports import SearchProvider

from pydantic import Field, model_validator

from amber.core.contract import FetchReceipt, Mode, Request, StrictModel
from amber.core.ingest import (
    DocumentEncrypted,
    DocumentRepoPort,
    OriginalStore,
    Provenance,
    register_document,
    register_web_document,
)
from amber.core.store import SnapshotRecord
from amber.core.store import SnapshotRepo as StoredSnapshots

from .fetch_http import REDIRECTS, HttpFetch, domain, redirect_target, unavailable
from .fetch_snapshot import SnapshotPage, SnapshotRepo, read_response, snapshot_from_manifest
from .receipts import ReceiptCheck, ReceiptLedger, content_hash
from .registry_energystar import RegistryRecordView, query_snapshot
from .registry_live import (
    LiveRegistryOutcome,
    execute_live_registry_query,
    source_host_for,
)
from .search_brave import BRAVE_HOST, brave_policy, search_brave
from .search_snapshot import search_pages
from .terms import SourcePolicy

Refusal = Literal["TERMS_RESTRICTED", "EGRESS_DENIED", "SOURCE_UNAVAILABLE", "OFFLINE_NO_SNAPSHOT"]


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
    def exactly_one_id(self) -> "FetchTarget":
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
    rules: dict[Refusal, Literal["PD-S2", "EGRESS", "SOURCE"]] = {
        "TERMS_RESTRICTED": "PD-S2",
        "EGRESS_DENIED": "EGRESS",
    }
    rule: Literal["PD-S2", "EGRESS", "SOURCE"] = rules.get(code, "SOURCE")
    return FetchRefused(code=code, rule_id=rule, host=_host(url), detail=detail)


class _Anchors(HTMLParser):
    def __init__(self, text: str) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []
        self.feed(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._href is not None:
            self.links.append((self._href, " ".join(" ".join(self._text).split())))
            self._href = None


class FetchGateway:
    def __init__(
        self,
        *,
        mode: Mode,
        policies: Mapping[str, SourcePolicy],
        snapshots: SnapshotRepo,
        snapshot_id: str | None = None,
        ledger: ReceiptLedger,
        register_web: Callable[[str, bytes, str], Awaitable[tuple[str, int]]] | None,
        clock: Callable[[], datetime],
        source_policies: Mapping[str, SourcePolicy] | None = None,
        register_snapshot: Callable[[FetchReceipt, bytes, bytes, str], tuple[str, int]]
        | None = None,
        http: HttpFetch | None = None,
        search_provider: "SearchProvider | None" = None,
        evaluation: bool = False,
        brave_api_key: str | None = None,
        registries: Iterable[RegistryRecordView] = (),
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        egress_error: type[Exception] = PermissionError,
        transport_error: type[Exception] = OSError,
    ) -> None:
        self.mode = mode
        self.snapshot_id = snapshot_id
        self._policies = policies
        self._source_policies = dict(source_policies or {})
        self._snapshots = snapshots
        self._ledger = ledger
        self._register_web = register_web
        self._register_snapshot = register_snapshot
        self._clock = clock
        self._http = http
        self._search_provider = search_provider
        self._evaluation = evaluation
        self._brave_api_key = brave_api_key
        self._registries = tuple(registries)
        self._sleep = sleep
        self._egress_error = egress_error
        self._transport_error = transport_error
        self._hits: dict[str, Hit] = {}
        self._links: dict[str, str] = {}

    @classmethod
    def from_stored_snapshot(
        cls,
        snapshot: SnapshotRecord,
        *,
        root: Path,
        policies: Mapping[str, SourcePolicy],
        ledger: ReceiptLedger,
        register_web: Callable[[str, bytes, str], Awaitable[tuple[str, int]]],
        clock: Callable[[], datetime],
    ) -> "FetchGateway":
        """Bind a run's gateway to a validated snapshot returned by the store."""
        if not snapshot.snapshot_id:
            raise ValueError("A stored snapshot needs a snapshot ID")
        return cls(
            mode="OFFLINE_SNAPSHOT",
            policies=policies,
            snapshots=snapshot_from_manifest(snapshot.manifest, root),
            snapshot_id=snapshot.snapshot_id,
            ledger=ledger,
            register_web=register_web,
            clock=clock,
        )

    @classmethod
    def from_scoped_snapshot(
        cls,
        request: Request,
        *,
        snapshots: StoredSnapshots,
        root: Path,
        policies: Mapping[str, SourcePolicy],
        ledger: ReceiptLedger,
        documents: DocumentRepoPort,
        originals: OriginalStore,
        scope_id: str,
        clock: Callable[[], datetime],
    ) -> "FetchGateway | None":
        """Bind a request to its stored capture and the caller-authorized write scope."""
        if request.mode != "OFFLINE_SNAPSHOT" or not request.snapshot_id or not scope_id:
            return None
        snapshot = snapshots.get(request.snapshot_id)
        if snapshot is None:
            return None
        manifest = snapshot.manifest
        if (
            "pages" not in manifest
            and "source_id" in manifest
            and any(k in manifest for k in ("records_path", "path", "records", "rows"))
        ):
            return None

        def register(
            receipt: FetchReceipt, archive: bytes, body: bytes, media_type: str
        ) -> tuple[str, int]:
            provenance = Provenance(origin="public", source_url=receipt.final_url)
            media_is_pdf = media_type == "application/pdf"
            original = body if media_is_pdf else archive
            existing = documents.by_hash(content_hash(original))
            if existing is not None and existing.scope_id != scope_id:
                raise PermissionError("Captured document belongs to another scope")
            if media_is_pdf:
                document = register_document(
                    documents,
                    originals,
                    scope_id=scope_id,
                    data=body,
                    doc_type="reference_pdf",
                    provenance=provenance,
                )
            else:
                document = register_web_document(
                    documents,
                    originals,
                    scope_id=scope_id,
                    receipt=receipt,
                    warc_bytes=archive,
                    provenance=provenance,
                )
                recorded_id = (
                    document.provenance.get("warc_record_id") if document.provenance else None
                )
                if recorded_id != receipt.warc_record_id:
                    raise ValueError("Registered web document refers to another capture")
            if document.scope_id != scope_id or document.page_count is None:
                raise PermissionError("Captured document is unavailable in the write scope")
            return document.document_id, document.page_count

        return cls(
            mode="OFFLINE_SNAPSHOT",
            snapshots=snapshot_from_manifest(snapshot.manifest, root),
            snapshot_id=snapshot.snapshot_id,
            policies=policies,
            ledger=ledger,
            register_web=None,
            register_snapshot=register,
            clock=clock,
        )

    def source_policy(self, host: str) -> SourcePolicy:
        host = host.lower().rstrip(".")
        policy = self._policies.get(host) or SourcePolicy(host=host)
        return brave_policy(policy) if host == BRAVE_HOST else policy

    def policy_for_source(self, source_id: str) -> SourcePolicy | None:
        if source_id in self._source_policies:
            policy = self._source_policies[source_id]
            return brave_policy(policy) if policy.host == BRAVE_HOST else policy
        for policy in self._policies.values():
            if policy.source_id == source_id:
                return brave_policy(policy) if policy.host == BRAVE_HOST else policy
        return None

    def maker_domains(self, equipment_class: str) -> frozenset[str]:
        return frozenset(
            domain(row.host)
            for row in self._policies.values()
            if row.terms_ok and equipment_class in row.equipment_classes
        )

    @classmethod
    def from_online_search(
        cls,
        *,
        policies: Mapping[str, SourcePolicy],
        ledger: ReceiptLedger,
        clock: Callable[[], datetime],
        search_provider: "SearchProvider",
        root: Path | None = None,
        snapshots: SnapshotRepo | None = None,
    ) -> "FetchGateway":
        """Construct an ONLINE `FetchGateway` backed by an external `SearchProvider`."""
        return cls(
            mode="ONLINE",
            policies=policies,
            snapshots=snapshots or SnapshotRepo(),
            ledger=ledger,
            register_web=None,
            clock=clock,
            search_provider=search_provider,
        )

    async def search(self, q: str, *, class_hint: str | None, max_results: int) -> SearchResponse:
        if self.mode != "ONLINE" or self._evaluation:
            raise PermissionError("EGRESS_DENIED")
        if self._search_provider is not None:
            hits = (
                await self._search_provider.search(q, max_results=max_results)
                if max_results > 0
                else []
            )
            return self._search_response(
                q,
                self._search_provider.provider,
                [(None, h.title, h.url) for h in hits],
            )
        if self._http is None:
            raise PermissionError("EGRESS_DENIED")
        if not self.source_policy(BRAVE_HOST).terms_ok or not self._brave_api_key:
            raise PermissionError("TERMS_RESTRICTED")
        rows = (
            await search_brave(self._http, q, max_results, self._brave_api_key, self._sleep)
            if max_results > 0
            else []
        )
        return self._search_response(q, "brave", [(None, title, url) for title, url in rows])

    async def search_snapshot(
        self, q: str, *, source_ids: Sequence[str] | None, max_results: int
    ) -> SearchResponse:
        eligible = (page for page in self._snapshots.pages.values() if self._snapshot_allowed(page))
        rows = search_pages(eligible, q, source_ids, max_results)
        return self._search_response(q, "snapshot", rows)

    def _search_response(
        self,
        query: str,
        provider: str,
        rows: Iterable[tuple[str | None, str, str]],
    ) -> SearchResponse:
        hits = [
            Hit(
                hit_id=_id(f"{provider}:{page_id}:{url}"),
                snapshot_page_id=page_id,
                title=title,
                url=url,
            )
            for page_id, title, url in rows
        ]
        self._hits.update((hit.hit_id, hit) for hit in hits)
        return SearchResponse(
            query_hash=_id(query), provider=provider, result_count=len(hits), hits=hits
        )

    def channel_pages(self, source_id: str, region_key: str) -> list[ChannelPage]:
        pages: list[ChannelPage] = []
        for row in self._policies.values():
            if row.source_id != source_id:
                continue
            for page in row.channel_pages:
                if page.region_key != region_key:
                    continue
                link_id = _id(page.url)
                self._links[link_id] = page.url
                pages.append(
                    ChannelPage(
                        link_id=link_id,
                        source_id=source_id,
                        label=page.label,
                        terms_ok=self.source_policy(_host(page.url)).terms_ok,
                    )
                )
        return pages

    async def fetch_snapshot_source(
        self, source_id: str, *, url: str
    ) -> FetchedPage | FetchRefused:
        """Replay the newest capture that matches the caller's registered source and URL."""
        page = max(
            (
                candidate
                for candidate in self._snapshots.pages.values()
                if candidate.source_id == source_id and candidate.url == url
            ),
            key=lambda candidate: (candidate.fetched_at, candidate.page_id),
            default=None,
        )
        if page is None:
            return _refuse("OFFLINE_NO_SNAPSHOT", url, "registered source has no active capture")
        return await self._replay(page)

    async def fetch(
        self,
        target: FetchTarget,
        *,
        purpose: Literal["fetch.verify_candidate", "verify_candidate"] = "fetch.verify_candidate",
    ) -> FetchedPage | FetchRefused:
        hit = self._hits.get(target.hit_id or "")
        page_id = target.snapshot_page_id or (hit.snapshot_page_id if hit else None)
        page = self._snapshots.pages.get(page_id or "")
        url = page.url if page else hit.url if hit else self._links.get(target.link_id or "", "")
        if not url:
            code = (
                "OFFLINE_NO_SNAPSHOT" if self.mode == "OFFLINE_SNAPSHOT" else "SOURCE_UNAVAILABLE"
            )
            return _refuse(code, url, "target ID is unknown")
        if page is None and self.mode == "OFFLINE_SNAPSHOT":
            page = next((item for item in self._snapshots.pages.values() if item.url == url), None)
        if page is not None and (self.mode == "OFFLINE_SNAPSHOT" or page_id):
            return await self._replay(page)
        if self.mode != "ONLINE":
            return _refuse("OFFLINE_NO_SNAPSHOT", url, "target has no active snapshot")
        if self._evaluation or self._http is None:
            return _refuse("EGRESS_DENIED", url, "online transport is disabled")
        normalized_purpose = "fetch.verify_candidate" if purpose == "verify_candidate" else purpose
        result = await self._online(url, normalized_purpose)
        assert result is not None
        return result

    def _snapshot_allowed(self, page: SnapshotPage) -> bool:
        policy = self.source_policy(_host(page.url))
        return (
            policy.snapshot_terms_ok
            and (not self._evaluation or policy.benchmark_allowed)
            and page.robots != "disallowed"
        )

    async def _replay(self, page: SnapshotPage) -> FetchedPage | FetchRefused:
        policy = self.source_policy(_host(page.url))
        if not policy.snapshot_terms_ok:
            return _refuse("TERMS_RESTRICTED", page.url, "snapshot terms do not permit use")
        if self._evaluation and not policy.benchmark_allowed:
            return _refuse(
                "TERMS_RESTRICTED", page.url, "snapshot terms do not permit benchmarking"
            )
        if page.robots == "disallowed":
            return _refuse("SOURCE_UNAVAILABLE", page.url, "robots denied the snapshot")
        archive = None
        try:
            archive = page.path.read_bytes() if self._register_snapshot is not None else None
            if archive is not None and content_hash(archive) != page.archive_hash:
                raise ValueError("WARC archive hash mismatch")
            response = read_response(page, archive)
        except (OSError, ValueError):
            response = None
        if response is None or content_hash(response[2]) != page.content_hash:
            return _refuse(
                "SOURCE_UNAVAILABLE", page.url, "WARC content hash mismatch or record missing"
            )
        status, content_type, body = response
        return await self._materialize(
            page.url,
            page.url,
            status,
            content_type,
            body,
            page.robots,
            "snapshot",
            page.fetched_at,
            page.warc_record_id,
            archive=archive,
        )

    async def _online(
        self,
        url: str,
        purpose: str,
        *,
        liveness_only: bool = False,
    ) -> FetchedPage | FetchRefused | None:
        assert self._http is not None
        final_url = url
        for count in range(4):
            policy = self.source_policy(_host(final_url))
            if not policy.terms_ok:
                return _refuse(
                    "TERMS_RESTRICTED", final_url, "automation terms are missing or restricted"
                )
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
                    if unavailable(
                        response.status_code,
                        response.text
                        if "text/html" in response.headers.get("content-type", "")
                        else "",
                    ):
                        return _refuse("SOURCE_UNAVAILABLE", final_url, "source is unavailable")
                    return None
                return await self._materialize(
                    url,
                    final_url,
                    response.status_code,
                    response.headers.get("content-type"),
                    response.content,
                    robots,
                    "http",
                    self._clock(),
                    None,
                )
            location = response.headers.get("location")
            following = redirect_target(final_url, location, count) if location else None
            if not following:
                return _refuse(
                    "SOURCE_UNAVAILABLE", final_url, "redirect domain or limit check failed"
                )
            final_url = following
        raise AssertionError("redirect limit was not enforced")

    async def _materialize(
        self,
        url: str,
        final_url: str,
        status: int,
        content_type: str | None,
        body: bytes,
        robots: Literal["allowed", "absent"],
        provider: str,
        fetched_at: datetime,
        warc_record_id: str | None,
        *,
        archive: bytes | None = None,
    ) -> FetchedPage | FetchRefused:
        policy = self.source_policy(_host(final_url))
        can_store = (
            policy.snapshot_terms_ok
            if provider == "snapshot"
            else policy.terms_ok and policy.storage_allowed is True
        )
        if not can_store:
            return _refuse("TERMS_RESTRICTED", final_url, "source terms do not permit storage")
        content_type = (content_type or "").split(";", 1)[0].strip().lower()
        text = body.decode("utf-8", errors="replace") if content_type == "text/html" else ""
        if unavailable(status, text) or content_type not in {
            "text/html",
            "application/pdf",
            "text/plain",
        }:
            return _refuse("SOURCE_UNAVAILABLE", final_url, "unsupported or gated source response")
        registration = None
        register_snapshot = self._register_snapshot
        if register_snapshot is None:
            if self._register_web is None:
                return _refuse("SOURCE_UNAVAILABLE", final_url, "document registrar is unavailable")
            registration = await self._register_web(final_url, body, content_type)
        elif archive is None:
            return _refuse("SOURCE_UNAVAILABLE", final_url, "snapshot archive is unavailable")
        links: list[Link] = []
        if text:
            for href, label in _Anchors(text).links:
                target = redirect_target(final_url, href, 0)
                if target:
                    link_id = _id(target)
                    self._links[link_id] = target
                    links.append(
                        Link(link_id=link_id, anchor_text=label[:80], same_registrable_domain=True)
                    )
        receipt = self._ledger.write(
            url=url,
            final_url=final_url,
            http_status=status,
            fetched_at=fetched_at,
            content_hash=content_hash(body),
            warc_record_id=warc_record_id,
            provider=provider,
            terms_decision="allowed",
            liveness_checked_at=None,
        )
        if register_snapshot is not None and archive is not None:
            try:
                registration = register_snapshot(receipt, archive, body, content_type)
            except PermissionError:
                return _refuse(
                    "EGRESS_DENIED", final_url, "captured document is outside the run scope"
                )
            except (DocumentEncrypted, OSError, ValueError):
                return _refuse(
                    "SOURCE_UNAVAILABLE", final_url, "captured document could not be registered"
                )
        assert registration is not None
        document_id, page_count = registration
        return FetchedPage(
            receipt=receipt,
            document_id=document_id,
            content_type=content_type,
            page_count=page_count,
            links=links,
            robots=robots,
        )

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

    async def live_registry_lookup(
        self,
        source_id: str,
        query: Mapping[str, str],
        *,
        purpose: str = "registry_lookup",
    ) -> LiveRegistryOutcome:
        if self.mode != "ONLINE" or self._evaluation or self._http is None:
            return LiveRegistryOutcome(
                status="egress_denied",
                source_id=source_id,
                terms_decision="restricted",
                detail="Live registry lookups require ONLINE non-eval mode",
            )
        host = source_host_for(source_id)
        policy = self.policy_for_source(source_id) or (
            self.source_policy(host) if host else SourcePolicy(host=f"{source_id}.invalid")
        )
        if not policy.terms_ok:
            return LiveRegistryOutcome(
                status="terms_restricted",
                source_id=source_id,
                terms_decision="restricted",
                detail="Source automation terms are missing or disabled",
            )
        return await execute_live_registry_query(
            self._http,
            source_id,
            query,
            purpose=purpose,
            clock=self._clock,
            egress_error=self._egress_error,
            transport_error=self._transport_error,
        )

    async def registry_query(
        self, source_id: str, query: Mapping[str, str]
    ) -> list[RegistryRecordView]:
        if source_id == "energystar_ups":
            if self.mode != "ONLINE" and not self._evaluation:
                return query_snapshot(self._registries, query)
            if self._evaluation or self.mode != "ONLINE" or self._http is None:
                raise PermissionError("EGRESS_DENIED")
            outcome = await self.live_registry_lookup(source_id, query, purpose="registry_query")
            if outcome.status == "egress_denied":
                raise PermissionError("EGRESS_DENIED")
            if outcome.status == "terms_restricted":
                raise PermissionError("TERMS_RESTRICTED")
            if outcome.status != "ok":
                raise RuntimeError("SOURCE_UNAVAILABLE")
            return [
                RegistryRecordView(
                    record_id=rec.record_ref,
                    brand=rec.brand,
                    model_number=rec.model_number,
                    fields=dict(rec.raw or rec.fields),
                    content_hash=rec.content_hash,
                    retrieved_at=rec.retrieved_at,
                )
                for rec in outcome.records
            ]
        return []
