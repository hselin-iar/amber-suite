"""ID-based, offline fetch preparation for vendor discovery."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date
from os import environ
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, ValidationError
from sqlalchemy import MetaData
from sqlalchemy.exc import IntegrityError

from amber.core.contract import Evidence, EvidenceSide, EvidenceTier, FetchReceipt, StrictModel, ids
from amber.core.contract.tasks.vendor_discovery import (
    EntityRecord,
    EntityStatus,
    FindVendorsTask,
    ResolveIdentifier,
    SourceClass,
)
from amber.core.fetch import FetchRefused, FetchTarget
from amber.core.specialist import RunContext
from amber.core.store import FetchReceiptRepo, ScopeGuard, ScopeViolation, Store
from amber.specialists.vendor_discovery.config import DiscoveryConfig
from amber.specialists.vendor_discovery.domain.codes import map_need
from amber.specialists.vendor_discovery.domain.freshness import source_age_days
from amber.specialists.vendor_discovery.prepass.listing_extract import ListingRow, extract_listings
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


async def fetch_source_page(ctx: RunContext, target: FetchTarget, *, key: bytes) -> PreparedSource:
    if ctx.fetch is None:
        return PreparedSource(error_code="SOURCE_UNAVAILABLE")
    if ctx.request.mode != "OFFLINE_SNAPSHOT":
        return PreparedSource(error_code="EGRESS_DENIED")
    if not key:
        return PreparedSource(error_code="POLICY_BLOCKED")
    fetched = await ctx.fetch.fetch(target, purpose="verify_candidate")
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


class RegistryIdentityRow(StrictModel):
    snapshot_id: str = Field(min_length=1)
    record_ref: str = Field(min_length=1)
    content_hash: str = Field(min_length=1)
    scheme: str = Field(min_length=1)
    jurisdiction: str | None = None
    number: str = Field(min_length=1)
    legal_name: str = Field(min_length=1)
    status: str | None = None
    postal_code: str | None = None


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
    evidence: dict[str, Evidence] = {}
    fields = {
        "legal_name": row.legal_name,
        "number": row.number,
        "scheme": row.scheme,
        "jurisdiction": row.jurisdiction,
        "status": row.status,
        "postal_code": row.postal_code,
        **(extra_fields or {}),
    }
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
        for value in await ctx.registries.query(source_id, query):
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


async def lookup_registry_name(
    ctx: RunContext, config: DiscoveryConfig, record: EntityRecord, jurisdiction: str | None
) -> tuple[VerifiedIdentity, ...]:
    snapshot = ctx.request.snapshot_id
    if ctx.request.mode != "OFFLINE_SNAPSHOT" or not snapshot or not jurisdiction:
        return ()

    query = {"snapshot_id": snapshot, "jurisdiction": jurisdiction, "name": record.surface_name}
    found: dict[tuple[str, str, str], VerifiedIdentity] = {}
    for source_id in sorted(ctx.registries.sources()):
        source = config.sources.get(source_id)
        if source is None or not source.offline_snapshot or "identity" not in source.confers:
            continue
        for value in await ctx.registries.query(source_id, query):
            try:
                row = RegistryIdentityRow.model_validate(value)
                ResolveIdentifier.model_validate(
                    {"scheme": row.scheme, "jurisdiction": row.jurisdiction, "value": row.number}
                )
            except ValidationError:
                continue
            if row.snapshot_id != snapshot or row.jurisdiction != jurisdiction:
                continue
            evidence = _registry_evidence(ctx, source_id, row)
            if {"legal_name", "number", "scheme", "jurisdiction"} <= evidence.keys():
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
            for raw in await ctx.registries.query(source_id, query):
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
                receipt = gateway.get_receipt(row.fetch_receipt_id)
                if (
                    receipt is None
                    or receipt.receipt_id != row.fetch_receipt_id
                    or receipt.terms_decision != "allowed"
                    or not receipt.warc_record_id
                    or not gateway.check_receipt(receipt.receipt_id).valid
                ):
                    continue
                policy = gateway.source_policy(urlsplit(receipt.final_url).hostname or "")
                if policy.source_id != source_id or policy.robots == "disallowed":
                    continue
                if not await _write_source_seal(ctx, receipt, source_id, policy.robots, key):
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
