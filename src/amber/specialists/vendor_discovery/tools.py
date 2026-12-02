"""ID-based, offline fetch preparation for vendor discovery."""

from dataclasses import dataclass
from datetime import UTC
from urllib.parse import urlsplit

from sqlalchemy import MetaData
from sqlalchemy.exc import IntegrityError

from amber.core.contract import FetchReceipt
from amber.core.fetch import FetchRefused, FetchTarget
from amber.core.specialist import RunContext
from amber.core.store import FetchReceiptRepo, ScopeGuard, ScopeViolation, Store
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

    receipts = ctx.store.repo(FetchReceiptRepo)
    if not await _save_receipt(receipts, receipt):
        return PreparedSource(error_code="SOURCE_UNAVAILABLE")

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
            robots_decision=fetched.robots,
            hmac=seal_receipt(span, key),
            created_at=receipt.fetched_at.astimezone(UTC),
        ),
        scope_id=scope_id,
    )
    if signal is not None:
        return PreparedSource(receipt_id=receipt.receipt_id, quarantine_signal=signal)
    return PreparedSource(
        receipt_id=receipt.receipt_id,
        document_id=document.document_id,
        listings=extract_listings(pages),
    )
