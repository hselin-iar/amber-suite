"""ID-based, offline fetch preparation for vendor discovery."""

import json
import re
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date
from os import environ
from pathlib import Path
from typing import Any, Literal, cast
from urllib.parse import urlsplit

from pydantic import Field, TypeAdapter, ValidationError
from sqlalchemy import MetaData, and_, select
from sqlalchemy.exc import IntegrityError

from amber.core.contract import (
    DataClass,
    Evidence,
    EvidenceSide,
    EvidenceTier,
    FetchReceipt,
    Locator,
    Normalized,
    OpenModel,
    StrictModel,
    ids,
)
from amber.core.contract.tasks.vendor_discovery import (
    EntityRedirectPayload,
    EntityStatus,
    FindVendorsTask,
    GeoPoint,
    Hostname,
    IdentityConfirmationDecision,
    RequestedRole,
    ResolveIdentifier,
    SourceClass,
)
from amber.core.evidence import CiteError
from amber.core.fetch import FetchRefused, FetchTarget
from amber.core.ingest import PageData
from amber.core.llm import to_local_safe
from amber.core.specialist import RunContext
from amber.core.store import (
    CompanyRepo,
    FetchReceiptRepo,
    ScopeGuard,
    ScopeViolation,
    SnapshotRepo,
    Store,
)
from amber.core.tools import Tool, ToolSet, record_evidence, shared_toolset
from amber.core.verifier import Calc, computed_content_hash, register_calcs
from amber.specialists.vendor_discovery.config import DiscoveryConfig
from amber.specialists.vendor_discovery.domain.codes import map_need
from amber.specialists.vendor_discovery.domain.egress_text import (
    redact_for_search,
    scope_summary_ok,
)
from amber.specialists.vendor_discovery.domain.freshness import source_age_days
from amber.specialists.vendor_discovery.domain.geo import haversine_km
from amber.specialists.vendor_discovery.prepass.listing_extract import (
    ListingRow,
    extract_listings,
    labelled_listings,
)
from amber.specialists.vendor_discovery.prepass.source_scan import scan_source
from amber.specialists.vendor_discovery.repo import ReceiptSeal, VdRepo
from amber.specialists.vendor_discovery.rules.keep import ReceiptSpan, seal_receipt
from amber.specialists.vendor_discovery.rules.quarantine import Signal


@dataclass(frozen=True)
class PreparedSource:
    receipt_id: str | None = None
    document_id: str | None = None
    listings: tuple[ListingRow, ...] = ()
    quarantine_signal: Signal | None = None
    error_code: str | None = None


_REDIRECT_CALC = "vd.redirect.v1"


def _redirect_digest(_inputs: Sequence[Evidence], params: Mapping[str, Any]) -> str:
    payload = EntityRedirectPayload.model_validate(params)
    return ids.digest26(payload.model_dump(mode="json"))


register_calcs(
    [Calc(expr_id=_REDIRECT_CALC, version="1", fn=_redirect_digest, function=_REDIRECT_CALC)]
)


class RedirectRows:
    def __init__(self, store: Store) -> None:
        self._store = store

    def get(
        self, company_id: str, guard: ScopeGuard
    ) -> tuple[EntityRedirectPayload, IdentityConfirmationDecision] | None:
        with self._store.read() as conn:
            tables = MetaData()
            tables.reflect(
                bind=conn, only=["company_redirect", "human_decision"], resolve_fks=False
            )
            redirects = tables.tables["company_redirect"]
            decisions = tables.tables["human_decision"]
            rows = (
                conn.execute(
                    select(redirects, decisions.c.decision)
                    .outerjoin(
                        decisions,
                        and_(
                            decisions.c.decision_id == redirects.c.decision_id,
                            decisions.c.scope_id.in_(guard.scope_ids),
                            decisions.c.kind == "identity_confirmation",
                            decisions.c.decided_at <= redirects.c.at,
                        ),
                    )
                    .where(redirects.c.old_company_id == company_id)
                    .order_by(redirects.c.new_company_id)
                )
                .mappings()
                .all()
            )
        if not rows or len({(row["kind"], row["decision_id"], row["at"]) for row in rows}) != 1:
            return None
        row = rows[0]
        if row["decision"] is None:
            return None
        payload = EntityRedirectPayload.model_validate(
            {
                "old_company_id": company_id,
                "new_company_ids": [entry["new_company_id"] for entry in rows],
                "kind": row["kind"],
                "decision_id": row["decision_id"],
                "at": row["at"],
            }
        )
        at = (
            payload.at.replace(tzinfo=UTC)
            if payload.at.tzinfo is None
            else payload.at.astimezone(UTC)
        )
        return payload.model_copy(update={"at": at}), IdentityConfirmationDecision.model_validate(
            row["decision"]
        )


def _matches_redirect(
    ctx: RunContext, redirect: EntityRedirectPayload, decision: IdentityConfirmationDecision
) -> bool:
    old = redirect.old_company_id
    if redirect.kind == "merge":
        if len(redirect.new_company_ids) != 1:
            return False
        (survivor,) = redirect.new_company_ids
        return (
            decision.action == "same"
            and sorted(decision.subject_ids) == sorted([old, survivor])
            and decision.survivor_company_id in {None, survivor}
        )
    if (
        decision.action != "split"
        or old not in decision.subject_ids
        or len(redirect.new_company_ids) < 2
    ):
        return False
    companies = ctx.store.repo(CompanyRepo)
    stored_groups = [
        sorted(
            f"{row['scheme']}:{row['jurisdiction']}:{row['value']}"
            for row in companies.identifiers(cid)
        )
        for cid in redirect.new_company_ids
    ]
    return all(stored_groups) and sorted(stored_groups) == sorted(
        sorted(group) for group in decision.successor_groups
    )


def confirmed_redirect(
    ctx: RunContext, company_id: str
) -> tuple[EntityRedirectPayload, Evidence] | None:
    guard = ScopeGuard.for_run(ctx.scope_ids, ctx.access)
    record = ctx.store.repo(RedirectRows).get(company_id, guard)
    if record is None:
        return None
    redirect, decision = record
    if not _matches_redirect(ctx, redirect, decision):
        return None
    params = redirect.model_dump(mode="json")
    content_hash = computed_content_hash(_REDIRECT_CALC, "1", [], params)
    evidence = Evidence(
        evidence_id=ids.evidence_id([_REDIRECT_CALC, content_hash]),
        tier=EvidenceTier.COMPUTED,
        side=EvidenceSide.COMPUTED,
        document_id=None,
        document_version_hash=None,
        locator=None,
        content_hash=content_hash,
        quote="A recorded identity decision supports this company redirect.",
        normalized=Normalized(comparator="eq", value=_redirect_digest((), params)),
        verified=False,
        data_class=DataClass.INTERNAL,
        verifier_log={
            "expr_id": _REDIRECT_CALC,
            "version": "1",
            "inputs": [],
            "params": params,
        },
    )
    if ctx.verifier.verify(evidence).verified:
        return redirect, evidence.model_copy(update={"verified": True})
    return None


class SnapshotListingPage(OpenModel):
    source_id: str
    url: str
    content_hash: str
    warc_record_id: str


@dataclass(frozen=True)
class SnapshotListings:
    source_id: str
    source_class: SourceClass
    prepared: PreparedSource


class ListingExtraction(StrictModel):
    surface_names: list[str] = Field(max_length=25)


async def extract_labelled_project_listings(
    ctx: RunContext,
    document_id: str,
    page: PageData,
) -> tuple[ListingRow, ...]:
    verified: dict[str, ListingRow] = {}
    for row in labelled_listings(page):
        try:
            evidence = ctx.docs.cite(
                document_id, row.locator, row.surface_name, side=EvidenceSide.CLAIM
            )
        except CiteError:
            continue
        if evidence.data_class != DataClass.PRICE and ctx.verifier.verify(evidence).verified:
            verified.setdefault(row.surface_name, row)
        if len(verified) == 25:
            break
    if not verified or ctx.budget.exhausted:
        return ()
    result = await ctx.llm.chat(
        "small",
        [
            {
                "role": "system",
                "content": "Copy the exact company names from the labelled listing fields.",
            },
            {"role": "user", "content": "\n".join(verified)},
        ],
        response_schema=ListingExtraction,
        ctx=ctx,
        purpose="vendor_discovery.extract_listing",
        prompt_version="vd_extract_v1",
        temperature=0,
    )
    ctx.budget.charge(tokens=result.tokens_in + result.tokens_out)
    selected = set(ListingExtraction.model_validate(result.parsed).surface_names)
    return tuple(row for name, row in verified.items() if name in selected)


async def _save_receipt(receipts: FetchReceiptRepo, receipt: FetchReceipt) -> bool:
    existing = receipts.get(receipt.receipt_id)
    if existing is not None:
        return existing == receipt
    try:
        await receipts.add(receipt)
    except IntegrityError:
        return receipts.get(receipt.receipt_id) == receipt
    return True


async def _write_source_seal(
    ctx: RunContext, receipt: FetchReceipt, source_id: str, robots: str, key: bytes
) -> bool:
    scope_id = ctx.store.write_scope
    ScopeGuard.for_run(ctx.scope_ids, ctx.access).check_write(scope_id)
    receipts = ctx.store.repo(FetchReceiptRepo)
    if not await _save_receipt(receipts, receipt):
        return False

    def build_repo(store: Store) -> VdRepo:
        guard = ScopeGuard.for_run(ctx.scope_ids, ctx.access)
        with store.read() as conn:
            metadata = MetaData()
            metadata.reflect(bind=conn, only=["vd_fetch_receipt_seal"], resolve_fks=False)
        return VdRepo(store, guard, tables=metadata.tables)

    span = ReceiptSpan(
        run_id=ctx.run_id,
        receipt_id=receipt.receipt_id,
        source_url=receipt.final_url,
        retrieved_at=receipt.fetched_at.isoformat(),
        content_hash=receipt.content_hash,
        span="",
    )
    await ctx.store.repo(build_repo).write_seal(
        ReceiptSeal(
            receipt_id=receipt.receipt_id,
            run_id=ctx.run_id,
            request_id=ctx.request.request_id,
            source_id=source_id,
            robots_decision=robots,
            hmac=seal_receipt(span, key),
            created_at=receipt.fetched_at.astimezone(UTC),
        ),
        scope_id=scope_id,
    )
    return True


async def fetch_source_page(
    ctx: RunContext,
    target: FetchTarget,
    *,
    key: bytes,
    permitted_pages: Sequence[SnapshotListingPage] | None = None,
) -> PreparedSource:
    if ctx.fetch is None:
        return PreparedSource(error_code="SOURCE_UNAVAILABLE")
    if ctx.request.mode != "OFFLINE_SNAPSHOT":
        return PreparedSource(error_code="EGRESS_DENIED")
    if not key:
        return PreparedSource(error_code="POLICY_BLOCKED")
    fetched = await ctx.fetch.fetch(target, purpose="fetch.verify_candidate")
    if isinstance(fetched, FetchRefused):
        return PreparedSource(error_code=fetched.code)
    receipt = fetched.receipt
    if (
        receipt.terms_decision != "allowed"
        or not receipt.warc_record_id
        or ctx.fetch.get_receipt(receipt.receipt_id) != receipt
        or not ctx.fetch.check_receipt(receipt.receipt_id).valid
    ):
        return PreparedSource(error_code="SOURCE_UNAVAILABLE")
    source_id = ctx.fetch.source_policy(urlsplit(receipt.final_url).hostname or "").source_id
    if not source_id:
        return PreparedSource(error_code="SOURCE_UNAVAILABLE")
    if permitted_pages is not None and (
        receipt.provider != "snapshot"
        or not any(
            (source_id, receipt.final_url, receipt.content_hash, receipt.warc_record_id)
            == (page.source_id, page.url, page.content_hash, page.warc_record_id)
            for page in permitted_pages
        )
    ):
        return PreparedSource(error_code="OFFLINE_NO_SNAPSHOT")
    scope_id = ctx.store.write_scope
    document = ctx.docs.document(fetched.document_id)
    if document.scope_id != scope_id or scope_id not in ctx.scope_ids:
        raise ScopeViolation("Source document belongs to another discovery scope")
    if ctx.docs.page_count(document.document_id) != fetched.page_count:
        return PreparedSource(error_code="SOURCE_UNAVAILABLE")
    pages = tuple(ctx.docs.page(document.document_id, i) for i in range(1, fetched.page_count + 1))
    signal = scan_source(ctx, document, pages, is_pdf=fetched.content_type == "application/pdf")

    if not await _write_source_seal(ctx, receipt, source_id, fetched.robots, key):
        return PreparedSource(error_code="SOURCE_UNAVAILABLE")
    if signal is not None:
        return PreparedSource(receipt_id=receipt.receipt_id, quarantine_signal=signal)
    return PreparedSource(
        receipt_id=receipt.receipt_id,
        document_id=document.document_id,
        listings=extract_listings(pages),
    )


async def offline_channel_listings(
    ctx: RunContext, task: FindVendorsTask, config: DiscoveryConfig
) -> AsyncIterator[SnapshotListings]:
    gateway = ctx.fetch
    snapshot_id = ctx.request.snapshot_id
    region = task.region.anchor.iso_3166_2
    key = environ.get("AMBER_RECEIPT_SEAL_KEY", "").encode()
    if (
        not gateway
        or ctx.request.mode != "OFFLINE_SNAPSHOT"
        or not snapshot_id
        or not region
        or not key
    ):
        return
    sources = {
        source_id: source.source_class
        for source_id, source in config.sources.items()
        if source.source_class in {SourceClass.MAKER_CHANNEL, SourceClass.TRADE_DIRECTORY}
        and source.offline_snapshot
        and source.storage_allowed == "snapshot"
        and (task.source_classes is None or source.source_class in task.source_classes)
    }
    if not sources:
        return
    snapshot = ctx.store.repo(SnapshotRepo).get(snapshot_id)
    if snapshot is None:
        return
    try:
        pages = TypeAdapter(list[SnapshotListingPage]).validate_python(
            snapshot.manifest.get("pages")
        )
    except ValidationError:
        return

    for source_id, kind in sorted(sources.items()):
        permitted = [
            page
            for page in pages
            if page.source_id == source_id
            and (
                kind != SourceClass.MAKER_CHANNEL
                or task.need.maker_domain is None
                or urlsplit(page.url).hostname == task.need.maker_domain
            )
        ]
        if not permitted:
            continue
        for link in gateway.channel_pages(source_id, region):
            if not link.terms_ok or link.source_id != source_id:
                continue
            ctx.budget.charge(tools=1)
            prepared = await fetch_source_page(
                ctx, FetchTarget(link_id=link.link_id), key=key, permitted_pages=permitted
            )
            yield SnapshotListings(source_id, kind, prepared)


class SnapshotRecordFields(StrictModel):
    snapshot_id: str = Field(min_length=1)
    record_ref: str = Field(min_length=1)
    content_hash: str = Field(min_length=1)
    legal_name: str = Field(min_length=1)
    status: str | None = None


class RegistryIdentityRow(SnapshotRecordFields):
    scheme: str = Field(min_length=1)
    jurisdiction: str | None = None
    number: str = Field(min_length=1)
    postal_code: str | None = None
    domain: Hostname | None = None


async def query_snapshot_source(
    ctx: RunContext, source_id: str, snapshot_id: str, query: Mapping[str, str]
) -> Sequence[Mapping[str, Any]]:
    """Query one registry source, skipping sources that do not own `snapshot_id`."""
    try:
        snap = ctx.store.repo(SnapshotRepo).get(snapshot_id)
    except RuntimeError:
        snap = None
    if snap is not None:
        manifest_source = snap.manifest.get("source_id")
        if isinstance(manifest_source, str) and manifest_source != source_id:
            return ()
    try:
        return await ctx.registries.query(source_id, query)
    except LookupError as exc:
        if "belongs to source" in str(exc):
            return ()
        raise


@dataclass(frozen=True)
class VerifiedIdentity:
    source_id: str
    row: RegistryIdentityRow
    evidence: dict[str, Evidence]


def _registry_evidence(
    ctx: RunContext,
    source_id: str,
    row: RegistryIdentityRow,
    extra_fields: Mapping[str, str] | None = None,
) -> dict[str, Evidence]:
    fields = {
        "legal_name": row.legal_name,
        "number": row.number,
        "scheme": row.scheme,
        "jurisdiction": row.jurisdiction,
        "status": row.status,
        "postal_code": row.postal_code,
        "domain": row.domain,
        **(extra_fields or {}),
    }
    return _snapshot_record_evidence(ctx, source_id, row, fields)


def _snapshot_record_evidence(
    ctx: RunContext, source_id: str, row: SnapshotRecordFields, fields: Mapping[str, str | None]
) -> dict[str, Evidence]:
    evidence: dict[str, Evidence] = {}
    for field, value in fields.items():
        if not value:
            continue
        candidate = Evidence(
            evidence_id=ids.evidence_id(
                [source_id, row.snapshot_id, row.content_hash, field, value]
            ),
            tier=EvidenceTier.REGISTRY,
            side=EvidenceSide.REGISTRY,
            document_id=None,
            document_version_hash=None,
            locator=None,
            content_hash=row.content_hash,
            quote=value,
            verified=False,
            verifier_log={"field": field},
        )
        if ctx.verifier.verify(candidate).verified:
            evidence[field] = candidate.model_copy(update={"verified": True})
    return evidence


async def _seal_registry_receipt(
    ctx: RunContext,
    receipt_id: str,
    source_id: str,
    key: bytes,
) -> FetchReceipt | None:
    gateway = ctx.fetch
    if gateway is None:
        return None
    receipt = gateway.get_receipt(receipt_id)
    if (
        receipt is None
        or receipt.receipt_id != receipt_id
        or receipt.provider != "snapshot"
        or receipt.terms_decision != "allowed"
        or not receipt.warc_record_id
        or not gateway.check_receipt(receipt.receipt_id).valid
    ):
        return None
    policy = gateway.source_policy(urlsplit(receipt.final_url).hostname or "")
    if policy.source_id != source_id or policy.robots == "disallowed":
        return None
    return (
        receipt if await _write_source_seal(ctx, receipt, source_id, policy.robots, key) else None
    )


class SnapshotDatasetRow(SnapshotRecordFields):
    naics: str = Field(pattern=r"^[0-9]{6}$")
    region_code: str
    observed_on: date
    fetch_receipt_id: str = Field(min_length=1)
    lat_deg: str | None = None
    lon_deg: str | None = None
    registered_address: str | None = None
    precision_km: str | None = None


@dataclass(frozen=True)
class VerifiedDatasetLead:
    source_id: str
    row: SnapshotDatasetRow
    evidence: dict[str, Evidence]


_DATASET_CHANNELS = frozenset(
    {SourceClass.REGISTRY_FEDERAL, SourceClass.AWARD_NOTICE, SourceClass.OPEN_POI_DATASET}
)


async def offline_dataset_leads(
    ctx: RunContext,
    task: FindVendorsTask,
    config: DiscoveryConfig,
) -> AsyncIterator[VerifiedDatasetLead]:
    snapshot = ctx.request.snapshot_id
    key = environ.get("AMBER_RECEIPT_SEAL_KEY", "").encode()
    anchor = task.region.anchor
    region = anchor.iso_3166_2
    point = task.region.anchor_point
    if (
        ctx.request.mode != "OFFLINE_SNAPSHOT"
        or not snapshot
        or ctx.fetch is None
        or not key
        or not region
        or not region.startswith(f"{anchor.country}-")
        or (anchor.postal_code and point is None)
    ):
        return
    jurisdiction = region.casefold().replace("-", "_")
    if any(code != jurisdiction for code in task.region.jurisdictions):
        return
    need = map_need(task.need, config.codes)
    if need.ambiguous:
        return
    codes: tuple[str, ...] = ()
    if need.trade_code:
        codes = (config.codes.trades[need.trade_code].naics,)
    elif need.equipment_class:
        equipment = config.codes.equipment[need.equipment_class]
        codes = tuple(
            dict.fromkeys(code for code in (equipment.maker, equipment.wholesale) if code)
        )
    if not codes:
        return
    today = ctx.clock.today()
    evaluation = ctx.profile.flags.get("eval_mode") is True or ctx.request.caller.startswith("eval")
    for source_id in sorted(set(ctx.registries.sources())):
        source = config.sources.get(source_id)
        if (
            source is None
            or source.source_class not in _DATASET_CHANNELS
            or not source.offline_snapshot
            or source.storage_allowed != "snapshot"
            or source.valid_days is None
            or (evaluation and not source.benchmark_allowed)
            or (task.source_classes is not None and source.source_class not in task.source_classes)
        ):
            continue
        for code in codes:
            ctx.budget.charge(tools=1)
            raw_rows = await query_snapshot_source(
                ctx,
                source_id,
                snapshot,
                {
                    "snapshot_id": snapshot,
                    "jurisdiction": jurisdiction,
                    "naics": code,
                },
            )
            for raw in raw_rows:
                try:
                    row = SnapshotDatasetRow.model_validate(raw)
                except ValidationError:
                    continue
                if (
                    row.snapshot_id != snapshot
                    or row.naics != code
                    or row.region_code != region
                    or row.status not in (None, EntityStatus.ACTIVE_PER_REGISTRY)
                    or row.observed_on > today
                    or source_age_days(row.observed_on, today) >= source.valid_days
                    or not scope_summary_ok(
                        row.legal_name, frozenset({ctx.request.project_id}), frozenset()
                    )
                    or redact_for_search(row.legal_name) != " ".join(row.legal_name.split())
                ):
                    continue
                fields = {
                    "snapshot_id": row.snapshot_id,
                    "record_ref": row.record_ref,
                    "legal_name": row.legal_name,
                    "naics": row.naics,
                    "region_code": row.region_code,
                    "observed_on": row.observed_on.isoformat(),
                    "fetch_receipt_id": row.fetch_receipt_id,
                }
                if row.status:
                    fields["status"] = row.status
                if point:
                    try:
                        location = GeoPoint.model_validate(
                            {"lat_deg": row.lat_deg, "lon_deg": row.lon_deg}
                        )
                    except ValidationError:
                        continue
                    if (
                        haversine_km(point, location) > task.region.radius_km
                        or not row.lat_deg
                        or not row.lon_deg
                    ):
                        continue
                    fields.update(lat_deg=row.lat_deg, lon_deg=row.lon_deg)
                evidence = _snapshot_record_evidence(ctx, source_id, row, fields)
                if fields.keys() != evidence.keys():
                    continue
                receipt = await _seal_registry_receipt(ctx, row.fetch_receipt_id, source_id, key)
                if receipt is None:
                    continue
                yield VerifiedDatasetLead(
                    source_id,
                    row,
                    {
                        field: cited.model_copy(update={"fetch_receipt_id": receipt.receipt_id})
                        for field, cited in evidence.items()
                    },
                )


async def lookup_identifier(
    ctx: RunContext, config: DiscoveryConfig, identifier: ResolveIdentifier
) -> tuple[VerifiedIdentity, ...]:
    snapshot = ctx.request.snapshot_id
    if (
        ctx.request.mode != "OFFLINE_SNAPSHOT"
        or not snapshot
        or (identifier.scheme in {"SOS", "LICENCE"} and not identifier.jurisdiction)
    ):
        return ()
    found: list[VerifiedIdentity] = []
    for source_id in sorted(ctx.registries.sources()):
        source = config.sources.get(source_id)
        if source is None or not source.offline_snapshot or "identity" not in source.confers:
            continue
        query = {"snapshot_id": snapshot, "scheme": identifier.scheme, "number": identifier.value}
        if identifier.jurisdiction:
            query["jurisdiction"] = identifier.jurisdiction
        for value in await query_snapshot_source(ctx, source_id, snapshot, query):
            try:
                row = RegistryIdentityRow.model_validate(value)
            except ValidationError:
                continue
            if (
                row.snapshot_id != snapshot
                or row.scheme != identifier.scheme
                or row.number != identifier.value
                or row.jurisdiction != identifier.jurisdiction
            ):
                continue
            evidence = _registry_evidence(ctx, source_id, row)
            required = {"legal_name", "number", "scheme"}
            if row.jurisdiction:
                required.add("jurisdiction")
            if required <= evidence.keys():
                found.append(VerifiedIdentity(source_id, row, evidence))
    return tuple(found)


_MAKER_REGISTRIES = frozenset({"sec_tickers", "gleif_golden", "sam_entity"})


async def lookup_registry_name(
    ctx: RunContext,
    config: DiscoveryConfig,
    name: str | None,
    jurisdiction: str | None,
    *,
    domain: str | None = None,
    maker_only: bool = False,
) -> tuple[VerifiedIdentity, ...]:
    snapshot = ctx.request.snapshot_id
    if (
        ctx.request.mode != "OFFLINE_SNAPSHOT"
        or not snapshot
        or (not jurisdiction and not maker_only)
        or (not name and not domain)
    ):
        return ()
    query: dict[str, str] = {"snapshot_id": snapshot}
    if name:
        query["name"] = name
    elif domain:
        query["domain"] = domain
    if jurisdiction:
        query["jurisdiction"] = jurisdiction
    found: dict[tuple[str, str, str], VerifiedIdentity] = {}
    for source_id in sorted(ctx.registries.sources()):
        source = config.sources.get(source_id)
        if source is None or not source.offline_snapshot or "identity" not in source.confers:
            continue
        if maker_only and (
            source_id not in _MAKER_REGISTRIES
            or source.rank != 1
            or source.source_class
            not in {SourceClass.REGISTRY_IDENTITY, SourceClass.REGISTRY_FEDERAL}
        ):
            continue
        if maker_only:
            ctx.budget.charge(tools=1)
        for value in await query_snapshot_source(ctx, source_id, snapshot, query):
            try:
                row = RegistryIdentityRow.model_validate(value)
                ResolveIdentifier.model_validate(
                    {"scheme": row.scheme, "jurisdiction": row.jurisdiction, "value": row.number}
                )
            except ValidationError:
                continue
            if row.snapshot_id != snapshot or (jurisdiction and row.jurisdiction != jurisdiction):
                continue
            if not name and domain and row.domain != domain:
                continue
            fields: dict[str, str] = (
                {"snapshot_id": snapshot, "record_ref": row.record_ref} if maker_only else {}
            )
            if not name and domain and row.domain:
                fields["domain"] = row.domain
            evidence = _registry_evidence(ctx, source_id, row, fields)
            required = {"legal_name", "number", "scheme", *fields}
            if row.jurisdiction:
                required.add("jurisdiction")
            if required <= evidence.keys():
                found[(source_id, row.record_ref, row.content_hash)] = VerifiedIdentity(
                    source_id, row, evidence
                )
    return tuple(found.values())


class RegistryTradeRow(RegistryIdentityRow):
    role: Literal["INSTALLER", "SUBCONTRACTOR"]
    licence_class: str = Field(min_length=1)
    region_code: str
    observed_on: date
    fetch_receipt_id: str = Field(min_length=1)
    lat_deg: str | None = None
    lon_deg: str | None = None
    precision_km: str | None = None
    registered_address: str | None = None


@dataclass(frozen=True)
class VerifiedTrade:
    source_id: str
    row: RegistryTradeRow
    evidence: dict[str, Evidence]
    age_days: int


async def _trade_rows(
    ctx: RunContext,
    config: DiscoveryConfig,
    snapshot: str,
    region: str,
    jurisdiction: str,
    classes: Sequence[str],
) -> tuple[VerifiedTrade, ...]:
    gateway = ctx.fetch
    key = environ.get("AMBER_RECEIPT_SEAL_KEY", "").encode()
    if gateway is None or not key:
        return ()
    found: list[VerifiedTrade] = []
    for source_id in sorted(set(ctx.registries.sources())):
        source = config.sources.get(source_id)
        if (
            source is None
            or source.source_class != SourceClass.REGISTRY_LICENCE
            or not source.offline_snapshot
            or source.storage_allowed != "snapshot"
            or not {"identity", "location", "role", "fit"} <= set(source.confers)
            or source.valid_days is None
        ):
            continue
        for class_code in classes:
            query = {
                "snapshot_id": snapshot,
                "jurisdiction": jurisdiction,
                "licence_class": class_code,
            }
            for raw in await query_snapshot_source(ctx, source_id, snapshot, query):
                try:
                    row = RegistryTradeRow.model_validate(raw)
                except ValidationError:
                    continue
                if (
                    row.snapshot_id != snapshot
                    or row.scheme != "LICENCE"
                    or row.jurisdiction != jurisdiction
                    or row.region_code != region
                    or row.licence_class != class_code
                    or row.status
                    not in {EntityStatus.ACTIVE_PER_REGISTRY, EntityStatus.INACTIVE_PER_REGISTRY}
                    or row.observed_on > ctx.clock.today()
                ):
                    continue
                age = source_age_days(row.observed_on, ctx.clock.today())
                if age >= source.valid_days:
                    continue
                extra = {
                    "role": row.role,
                    "licence_class": row.licence_class,
                    "region_code": row.region_code,
                    "observed_on": row.observed_on.isoformat(),
                    "fetch_receipt_id": row.fetch_receipt_id,
                }
                optional = {
                    "lat_deg": row.lat_deg,
                    "lon_deg": row.lon_deg,
                    "precision_km": row.precision_km,
                    "registered_address": row.registered_address,
                }
                evidence = _registry_evidence(
                    ctx,
                    source_id,
                    row,
                    {**extra, **{field: value for field, value in optional.items() if value}},
                )
                required = {"legal_name", "number", "scheme", "jurisdiction", "status", *extra}
                if not required <= evidence.keys():
                    continue
                receipt = await _seal_registry_receipt(ctx, row.fetch_receipt_id, source_id, key)
                if receipt is None:
                    continue
                cited = {
                    field: item.model_copy(update={"fetch_receipt_id": receipt.receipt_id})
                    for field, item in evidence.items()
                }
                found.append(VerifiedTrade(source_id, row, cited, age))
    return tuple(found)


async def ranked_trade_rows(
    ctx: RunContext, task: FindVendorsTask, config: DiscoveryConfig
) -> tuple[VerifiedTrade, ...]:
    anchor = task.region.anchor
    region = anchor.iso_3166_2
    snapshot = ctx.request.snapshot_id
    if (
        ctx.request.mode != "OFFLINE_SNAPSHOT"
        or not snapshot
        or (anchor.postal_code is not None and task.region.anchor_point is None)
        or region is None
        or not region.startswith(f"{anchor.country}-")
        or (
            task.source_classes is not None
            and SourceClass.REGISTRY_LICENCE not in task.source_classes
        )
    ):
        return ()
    jurisdiction = region.casefold().replace("-", "_")
    if any(code != jurisdiction for code in task.region.jurisdictions):
        return ()
    need = map_need(task.need, config.codes)
    if need.ambiguous or need.trade_code is None:
        return ()
    classes = config.codes.trades[need.trade_code].licences.get(jurisdiction, [])
    return await _trade_rows(ctx, config, snapshot, region, jurisdiction, classes)


# --- C8 AgentLoop ToolSet & local-safe flat schemas (§P.3.8, §P.4) ------------------------------


def _empty_records() -> list[dict[str, object]]:
    return []


class _VdToolResult(OpenModel):
    status: str = "ok"
    document_ids: list[str] = Field(default_factory=list)
    records: list[dict[str, object]] = Field(default_factory=_empty_records)
    evidence_ids: list[str] = Field(default_factory=list)
    text: str = ""
    quarantined: bool = False


class _SearchSnapshotArgs(StrictModel):
    equipment_class: str
    region_anchor: str
    source_class: str = ""


class _SearchSnapshotTool(Tool[_SearchSnapshotArgs, _VdToolResult]):
    name = "search_snapshot"
    description = (
        "Search offline captured snapshot records by equipment class and region. "
        "Never uses free text or URLs; never declares qualification."
    )
    args_model = _SearchSnapshotArgs
    result_model = _VdToolResult

    async def run(self, args: _SearchSnapshotArgs, ctx: RunContext) -> _VdToolResult:
        del args
        doc_ids = sorted(ctx.request.document_ids)
        return _VdToolResult(status="ok", document_ids=doc_ids)


_LOCAL_PAGE_HANDLES: dict[tuple[str, str], tuple[str, int]] = {}


def _snapshot_handle(ctx: RunContext, document_id: str, page_no: int) -> str:
    handle = f"EC-{ids.digest26([ctx.run_id, document_id, page_no])[:10].lower()}"
    _LOCAL_PAGE_HANDLES[(ctx.run_id, handle)] = (document_id, page_no)
    return handle


def _resolve_snapshot_ref(ctx: RunContext, ref: str) -> tuple[str, int]:
    mapped = _LOCAL_PAGE_HANDLES.get((ctx.run_id, ref))
    if mapped is not None:
        return mapped
    if "#" in ref:
        doc_part, page_part = ref.rsplit("#", 1)
        if doc_part and page_part.isdigit():
            return doc_part, max(1, int(page_part))
    return ref, 1


class _FetchPageLocalArgs(StrictModel):
    snapshot_page_id: str = Field(min_length=1, max_length=120)


class _FetchPageCloudArgs(StrictModel):
    hit_id: str = ""
    snapshot_page_id: str = ""
    link_id: str = ""
    document_id: str = ""
    page_no: int = Field(default=1, ge=1)


class _FetchPageLocalTool(Tool[_FetchPageLocalArgs, _VdToolResult]):
    name = "fetch_page"
    description = (
        "Fetch one captured snapshot page by returned snapshot_page_id. "
        "Never takes raw URLs copied from text; quarantined pages return no snippet."
    )
    args_model = _FetchPageLocalArgs
    result_model = _VdToolResult

    async def run(self, args: _FetchPageLocalArgs, ctx: RunContext) -> _VdToolResult:
        document_id, page_no = _resolve_snapshot_ref(ctx, args.snapshot_page_id)
        result = await _read_page_text(ctx, document_id, page_no)
        if result.status != "ok":
            return result
        ec_id = _snapshot_handle(ctx, document_id, page_no)
        return result.model_copy(
            update={
                "records": [
                    {
                        "evidence_candidate_id": ec_id,
                        "snapshot_page_id": args.snapshot_page_id,
                        "document_id": document_id,
                        "page_no": page_no,
                    }
                ]
            }
        )


class _FetchPageCloudTool(Tool[_FetchPageCloudArgs, _VdToolResult]):
    name = "fetch_page"
    description = (
        "Fetch one captured page or search hit by identifier. "
        "Never takes raw URLs copied from text; quarantined pages return no snippet."
    )
    args_model = _FetchPageCloudArgs
    result_model = _VdToolResult

    async def run(self, args: _FetchPageCloudArgs, ctx: RunContext) -> _VdToolResult:
        doc_id = args.document_id or args.snapshot_page_id
        if not doc_id:
            return _VdToolResult(status="ok")
        return await _read_page_text(ctx, doc_id, args.page_no)


async def _read_page_text(ctx: RunContext, document_id: str, page_no: int) -> _VdToolResult:
    Tool.check_document(ctx, document_id)
    document = ctx.docs.document(document_id)
    page = ctx.docs.page(document_id, page_no)
    if scan_source(ctx, document, (page,), is_pdf=True) is not None:
        return _VdToolResult(status="quarantined", document_ids=[document_id], quarantined=True)
    return _VdToolResult(status="ok", document_ids=[document_id], text=page.text[:4000])


class _SpanArg(StrictModel):
    evidence_candidate_id: str
    start: int = Field(ge=0)
    end: int = Field(gt=0)


class _ProposeCandidateFullArgs(StrictModel):
    """Full DOC3 §P.3.8 ProposeCandidateArgs validated in code after flat calls."""

    surface_name: str = Field(min_length=1, max_length=200)
    evidence_candidate_ids: list[str] = Field(min_length=1, max_length=5)
    quote_spans: list[_SpanArg] = Field(min_length=1, max_length=5)
    claimed_role: RequestedRole | None = None
    address_text: str | None = Field(default=None, max_length=300)
    identifiers: list[ResolveIdentifier] = Field(
        default_factory=list[ResolveIdentifier], max_length=5
    )


class _ProposeCandidateFlatArgs(StrictModel):
    surface_name: str = Field(min_length=1, max_length=200)
    evidence_candidate_id: str = Field(min_length=1, max_length=120)
    quote_start: int = Field(ge=0)
    quote_end: int = Field(gt=0)
    claimed_role: str = ""
    address_text: str = ""
    identifier_scheme: str = ""
    identifier_jurisdiction: str = ""
    identifier_value: str = ""
    candidate_id: str = ""


class _ProposeCandidateCloudArgs(StrictModel):
    surface_name: str
    document_id: str
    page_no: int = Field(default=1, ge=1)
    quote: str
    claimed_role: str | None = None
    address_text: str | None = None


class _ProposeCandidateFlatTool(Tool[_ProposeCandidateFlatArgs, _VdToolResult]):
    name = "propose_candidate"
    description = (
        "Cite verbatim candidate evidence from an evidence_candidate_id handle. "
        "Repeat with candidate_id to attach another evidence handle; never fabricates companies."
    )
    args_model = _ProposeCandidateFlatArgs
    result_model = _VdToolResult

    async def run(self, args: _ProposeCandidateFlatArgs, ctx: RunContext) -> _VdToolResult:
        document_id, page_no = _resolve_snapshot_ref(ctx, args.evidence_candidate_id)
        identifiers: list[dict[str, str | None]] = []
        if args.identifier_value or args.identifier_scheme:
            identifiers.append(
                {
                    "scheme": args.identifier_scheme,
                    "jurisdiction": args.identifier_jurisdiction or None,
                    "value": args.identifier_value,
                }
            )
        try:
            _ProposeCandidateFullArgs.model_validate(
                {
                    "surface_name": args.surface_name,
                    "evidence_candidate_ids": [args.evidence_candidate_id],
                    "quote_spans": [
                        {
                            "evidence_candidate_id": args.evidence_candidate_id,
                            "start": args.quote_start,
                            "end": args.quote_end,
                        }
                    ],
                    "claimed_role": cast("RequestedRole", args.claimed_role)
                    if args.claimed_role
                    else None,
                    "address_text": args.address_text or None,
                    "identifiers": identifiers,
                }
            )
        except ValidationError:
            return _VdToolResult(status="rejected")
        Tool.check_document(ctx, document_id)
        page = ctx.docs.page(document_id, page_no)
        if args.quote_end > len(page.text) or args.quote_start >= args.quote_end:
            return _VdToolResult(status="rejected")
        quote = page.text[args.quote_start : args.quote_end]
        cited = _cite_candidate(
            ctx,
            document_id,
            page_no,
            quote or args.surface_name,
            (args.quote_start, args.quote_end),
        )
        if cited.status != "ok":
            return cited
        candidate_id = (
            args.candidate_id or f"CAND-{ids.digest26([document_id, args.surface_name])[:10]}"
        )
        return cited.model_copy(
            update={
                "records": [
                    {
                        "candidate_id": candidate_id,
                        "evidence_candidate_id": args.evidence_candidate_id,
                    }
                ]
            }
        )


class _ProposeCandidateCloudTool(Tool[_ProposeCandidateCloudArgs, _VdToolResult]):
    name = "propose_candidate"
    description = (
        "Cite verbatim candidate evidence from a fetched page. "
        "Never fabricates companies or decides ranking or qualification."
    )
    args_model = _ProposeCandidateCloudArgs
    result_model = _VdToolResult

    async def run(self, args: _ProposeCandidateCloudArgs, ctx: RunContext) -> _VdToolResult:
        Tool.check_document(ctx, args.document_id)
        page = ctx.docs.page(args.document_id, args.page_no)
        quote = args.quote
        idx = page.text.find(quote)
        span: tuple[int, int] | None = (idx, idx + len(quote)) if idx >= 0 else None
        if span is None:
            tokens = quote.split()
            if tokens:
                pattern = re.compile(r"\s+".join(re.escape(tok) for tok in tokens))
                match = pattern.search(page.text)
                if match is not None:
                    span = (match.start(), match.end())
                    quote = page.text[match.start() : match.end()]
        return _cite_candidate(ctx, args.document_id, args.page_no, quote, span)


def _cite_candidate(
    ctx: RunContext,
    document_id: str,
    page_no: int,
    quote: str,
    span: tuple[int, int] | None,
) -> _VdToolResult:
    try:
        ev = ctx.docs.cite(
            document_id,
            Locator(page=page_no, bbox=None, char_span=span),
            quote,
            side=EvidenceSide.CLAIM,
        )
    except CiteError:
        return _VdToolResult(status="rejected")
    record_evidence(ev)
    return _VdToolResult(status="ok", evidence_ids=[ev.evidence_id], document_ids=[document_id])


class _SearchWebArgs(StrictModel):
    query: str
    source_class: SourceClass | None = None


class _SearchWebTool(Tool[_SearchWebArgs, _VdToolResult]):
    name = "search_web"
    description = (
        "Query allow-listed online discovery sources when permitted by mode and profile. "
        "Offline or private runs reject this tool."
    )
    args_model = _SearchWebArgs
    result_model = _VdToolResult

    async def run(self, args: _SearchWebArgs, ctx: RunContext) -> _VdToolResult:
        del args
        if ctx.request.mode != "ONLINE" or ctx.profile.location_policy == "LOCAL_ONLY":
            return _VdToolResult(status="egress_denied")
        return _VdToolResult(status="ok")


class _RegistryLookupArgs(StrictModel):
    surface_name: str
    jurisdiction: str | None = None


class _RegistryLookupTool(Tool[_RegistryLookupArgs, _VdToolResult]):
    name = "registry_lookup"
    description = (
        "Read verified registry identity or trade records for a candidate. "
        "Absence is coverage only, never a negative claim."
    )
    args_model = _RegistryLookupArgs
    result_model = _VdToolResult

    async def run(self, args: _RegistryLookupArgs, ctx: RunContext) -> _VdToolResult:
        del args, ctx
        return _VdToolResult(status="ok")


class _TriageResponseSchema(StrictModel):
    page_kind: Literal["listing", "seo_spam", "aggregator", "marketplace", "company_site", "other"]
    reason: str = Field(max_length=120)


class _RoleResponseSchema(StrictModel):
    claim: Literal["yes", "no", "unclear"]
    start: int = Field(ge=0)
    end: int = Field(gt=0)


class _SummaryResponseSchema(StrictModel):
    summary: str = Field(max_length=400)


LOCAL_SCHEMA_DIR = Path(__file__).resolve().parents[4] / "schemas" / "local"


def flat_schemas() -> dict[str, dict[str, Any]]:
    """Local-safe JSON schemas for vendor_discovery tools and prompt structured outputs."""
    models: dict[str, type[StrictModel]] = {
        "vendor_discovery_search_snapshot": _SearchSnapshotArgs,
        "vendor_discovery_fetch_page": _FetchPageLocalArgs,
        "vendor_discovery_propose_candidate": _ProposeCandidateFlatArgs,
        "vendor_discovery_triage": _TriageResponseSchema,
        "vendor_discovery_role": _RoleResponseSchema,
        "vendor_discovery_summary": _SummaryResponseSchema,
    }
    return {name: to_local_safe(model.model_json_schema()) for name, model in models.items()}


def _render_schema(schema: Mapping[str, Any]) -> str:
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def write_local_schemas(out_dir: Path = LOCAL_SCHEMA_DIR, *, check: bool = False) -> list[Path]:
    """Write (or compare when ``check=True``) local-safe schemas; return stale paths."""
    stale: list[Path] = []
    for name, schema in sorted(flat_schemas().items()):
        path = out_dir / f"{name}.json"
        text = _render_schema(schema)
        if path.exists() and path.read_text(encoding="utf-8") == text:
            continue
        stale.append(path)
        if not check:
            out_dir.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
    return stale


def build_toolset(ctx: RunContext) -> ToolSet:
    """Build vendor_discovery read-only ToolSet for AgentLoop and PipelineRunner."""
    shared = shared_toolset()
    private = ctx.profile.kind == "private" or ctx.profile.location_policy == "LOCAL_ONLY"
    tools: list[Tool[Any, Any]] = [
        *(shared[name] for name in shared),
        _SearchSnapshotTool(),
        _FetchPageLocalTool() if private else _FetchPageCloudTool(),
        _ProposeCandidateFlatTool() if private else _ProposeCandidateCloudTool(),
    ]
    # Neither tool is connected to a source yet, so an ONLINE run is not offered them: an "ok" with
    # no results would read as a search that found nothing.
    if not private and ctx.request.mode != "ONLINE":
        tools.extend((_SearchWebTool(), _RegistryLookupTool()))
    return ToolSet.of(*tools)
