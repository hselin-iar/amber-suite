"""Live registry adapters for vendor discovery (ONLINE only, strictly via ctx.fetch)."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Literal, cast

from pydantic import ValidationError

from amber.core.contract import CheckRun, Evidence, EvidenceSide, EvidenceTier, OpenItem, ids
from amber.core.contract.registries import ErrorCode, OpenItemReason
from amber.core.contract.tasks.vendor_discovery import (
    EntityStatus,
    ResolveIdentifier,
    TermsRestrictedSourcePayload,
)
from amber.core.fetch import LiveRegistryOutcome, LiveRegistryRecord
from amber.core.specialist import RunContext
from amber.specialists.vendor_discovery.config import DiscoveryConfig, SourceRow
from amber.specialists.vendor_discovery.tools import (
    RegistryIdentityRow,
    query_snapshot_source,
)

LIVE_SOURCE_IDS: tuple[str, ...] = (
    "gleif_api",
    "sam_entity",
    "sec_tickers",
    "usaspending_recipients",
)

DEFAULT_LIVE_QUOTAS: dict[str, int] = {
    "sam_entity": 10,
}

_STATUS_MAP: dict[str, EntityStatus] = {
    "ACTIVE_PER_REGISTRY": EntityStatus.ACTIVE_PER_REGISTRY,
    "INACTIVE_PER_REGISTRY": EntityStatus.INACTIVE_PER_REGISTRY,
    "STATUS_UNKNOWN": EntityStatus.STATUS_UNKNOWN,
}


@dataclass
class LiveQuotaTracker:
    """In-memory per-run/per-day quota tracker for live registry API calls."""

    limits: Mapping[str, int] = field(default_factory=lambda: dict(DEFAULT_LIVE_QUOTAS))
    used: dict[str, int] = field(default_factory=lambda: {})

    def remaining(self, source_id: str) -> int | None:
        if source_id not in self.limits:
            return None
        return max(self.limits[source_id] - self.used.get(source_id, 0), 0)

    def consume(self, source_id: str) -> bool:
        left = self.remaining(source_id)
        if left is None:
            return True
        if left <= 0:
            return False
        self.used[source_id] = self.used.get(source_id, 0) + 1
        return True


@dataclass(frozen=True)
class LiveRegistryHit:
    source_id: str
    source: Literal["live", "snapshot"]
    row: RegistryIdentityRow
    evidence: dict[str, Evidence]
    source_url: str | None = None


@dataclass(frozen=True)
class LiveLookupResult:
    status: Literal[
        "ok",
        "snapshot_fallback",
        "egress_denied",
        "terms_restricted",
        "source_unavailable",
    ]
    source: Literal["live", "snapshot", "none"]
    records: tuple[LiveRegistryHit, ...] = ()
    error_code: ErrorCode | None = None
    quota_exhausted: bool = False
    terms_finding: dict[str, object] | None = None
    open_item: OpenItem | None = None
    check_run: CheckRun | None = None
    detail: str = ""


def _egress_blocked(ctx: RunContext) -> str | None:
    if ctx.request.mode != "ONLINE":
        return "Live registry lookups require ONLINE request mode"
    if ctx.profile.location_policy == "LOCAL_ONLY" or ctx.profile.web_mode != "ONLINE":
        return "Active profile denies external egress"
    if ctx.profile.flags.get("eval_mode") is True or ctx.request.caller.startswith("eval"):
        return "Live registry lookups are disabled in evaluation runs"
    if ctx.fetch is None or ctx.fetch.mode != "ONLINE":
        return "Online FetchGateway is unavailable"
    return None


def _terms_restricted_result(source_id: str, source: SourceRow | None) -> LiveLookupResult:
    payload: dict[str, object] = (
        cast(
            "dict[str, object]",
            TermsRestrictedSourcePayload(
                source_id=source_id,
                channel=source.source_class,
                terms_url=source.terms_url,
                automation_allowed=False,
            ).model_dump(mode="json"),
        )
        if source is not None
        else {"source_id": source_id, "automation_allowed": False}
    )
    open_item = OpenItem(
        open_item_id="OI-" + ids.digest26(["vendor_discovery", source_id, "TERMS_RESTRICTED"]),
        reason_code=OpenItemReason.HUMAN_LOOKUP_REQUIRED,
        needed=f"Review terms and manually verify source {source_id}.",
        from_role="procurement_lead",
        question=f"Can a human review and enable {source_id} or upload a captured record?",
        answer_schema={"reviewed": "boolean", "document_id": "string"},
        blocking=False,
        deadline=None,
        finding_ids=[],
        owner_role="procurement_lead",
    )
    check = CheckRun(
        check_id="A3-H12",
        result="fail",
        location=source_id,
        message=f"Source {source_id} forbids automated access.",
    )
    return LiveLookupResult(
        status="terms_restricted",
        source="none",
        error_code=ErrorCode.TERMS_RESTRICTED,
        terms_finding=payload,
        open_item=open_item,
        check_run=check,
        detail=f"Source {source_id} has automation_allowed=false or no terms_checked_at",
    )


def _live_query_params(
    source_id: str,
    identifier: ResolveIdentifier | None,
    name: str | None,
    state_code: str | None,
) -> dict[str, str]:
    params: dict[str, str] = {}
    if identifier is not None:
        if source_id == "gleif_api" and identifier.scheme == "LEI":
            params["lei"] = identifier.value
        elif source_id in {"sam_entity", "usaspending_recipients"} and identifier.scheme == "UEI":
            params["uei"] = identifier.value
        elif source_id == "sec_tickers":
            params["cik"] = identifier.value
        else:
            params["identifier"] = identifier.value
    if name:
        params["name"] = name
    if state_code:
        params["state_code"] = state_code
    return params


def _verify_record_evidence(
    ctx: RunContext,
    source_id: str,
    snapshot_id: str,
    record_ref: str,
    content_hash: str,
    fields: Mapping[str, str | None],
    *,
    url: str | None = None,
) -> dict[str, Evidence]:
    evidence: dict[str, Evidence] = {}
    for field_name, value in fields.items():
        if not value:
            continue
        candidate = Evidence(
            evidence_id=ids.evidence_id(
                [source_id, snapshot_id, record_ref, content_hash, field_name, value]
            ),
            tier=EvidenceTier.REGISTRY,
            side=EvidenceSide.REGISTRY,
            document_id=None,
            document_version_hash=None,
            locator=None,
            url=url,
            content_hash=content_hash,
            quote=value,
            verified=False,
            verifier_log={"field": field_name, "source_id": source_id},
        )
        if ctx.verifier.verify(candidate).verified:
            evidence[field_name] = candidate.model_copy(update={"verified": True})
    return evidence


def _hit_from_live_record(
    ctx: RunContext, source_id: str, rec: LiveRegistryRecord
) -> LiveRegistryHit | None:
    legal_name = rec.fields.get("legal_name")
    scheme = rec.fields.get("scheme")
    number = rec.fields.get("number")
    if not legal_name or not scheme or not number:
        return None
    raw_status = rec.fields.get("status")
    status = _STATUS_MAP.get(raw_status or "", EntityStatus.STATUS_UNKNOWN)
    postal_code = rec.fields.get("postal_code")
    row = RegistryIdentityRow(
        snapshot_id=f"LIVE-{rec.retrieved_at.date().isoformat()}",
        record_ref=rec.record_ref,
        content_hash=rec.content_hash,
        legal_name=legal_name,
        status=status,
        scheme=scheme,
        jurisdiction=None,
        number=number,
        postal_code=postal_code,
    )
    fields: dict[str, str | None] = {
        "legal_name": row.legal_name,
        "scheme": row.scheme,
        "number": row.number,
        "status": status.value,
        "postal_code": row.postal_code,
    }
    evidence = _verify_record_evidence(
        ctx,
        source_id,
        row.snapshot_id,
        row.record_ref,
        row.content_hash,
        fields,
        url=rec.source_url,
    )
    if not {"legal_name", "scheme", "number"} <= evidence.keys():
        return None
    return LiveRegistryHit(
        source_id=source_id,
        source="live",
        row=row,
        evidence=evidence,
        source_url=rec.source_url,
    )


async def _snapshot_fallback(
    ctx: RunContext,
    source_id: str,
    *,
    identifier: ResolveIdentifier | None,
    name: str | None,
) -> LiveLookupResult:
    snapshot = ctx.request.snapshot_id
    if not snapshot or source_id not in ctx.registries.sources():
        return LiveLookupResult(
            status="snapshot_fallback",
            source="snapshot",
            records=(),
            quota_exhausted=True,
            detail=f"Quota exhausted for {source_id}; no snapshot available",
        )
    query: dict[str, str] = {"snapshot_id": snapshot}
    if identifier is not None:
        query["scheme"] = identifier.scheme
        query["number"] = identifier.value
        if identifier.jurisdiction:
            query["jurisdiction"] = identifier.jurisdiction
    elif name:
        query["name"] = name
    raw_rows = await query_snapshot_source(ctx, source_id, snapshot, query)
    hits: list[LiveRegistryHit] = []
    for raw in raw_rows[:10]:
        try:
            row = RegistryIdentityRow.model_validate(raw)
        except ValidationError:
            continue
        if row.snapshot_id != snapshot:
            continue
        evidence = _verify_record_evidence(
            ctx,
            source_id,
            row.snapshot_id,
            row.record_ref,
            row.content_hash,
            {
                "legal_name": row.legal_name,
                "scheme": row.scheme,
                "number": row.number,
                "jurisdiction": row.jurisdiction,
                "status": row.status,
                "postal_code": row.postal_code,
            },
        )
        if {"legal_name", "scheme", "number"} <= evidence.keys():
            hits.append(
                LiveRegistryHit(source_id=source_id, source="snapshot", row=row, evidence=evidence)
            )
    return LiveLookupResult(
        status="snapshot_fallback",
        source="snapshot",
        records=tuple(hits),
        quota_exhausted=True,
        detail=f"Quota exhausted for {source_id}; fell back to snapshot {snapshot}",
    )


async def lookup_live_registry(
    ctx: RunContext,
    config: DiscoveryConfig,
    *,
    source_id: str,
    identifier: ResolveIdentifier | None = None,
    name: str | None = None,
    state_code: str | None = None,
    quota: LiveQuotaTracker | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> LiveLookupResult:
    """Query one live vendor_discovery registry via ctx.fetch with quota & rate-limit handling."""
    if source_id not in LIVE_SOURCE_IDS:
        return LiveLookupResult(
            status="source_unavailable",
            source="none",
            error_code=ErrorCode.SOURCE_UNAVAILABLE,
            detail=f"Unknown live registry source {source_id!r}",
        )
    if reason := _egress_blocked(ctx):
        return LiveLookupResult(
            status="egress_denied",
            source="none",
            error_code=ErrorCode.EGRESS_DENIED,
            detail=reason,
        )
    source = config.sources.get(source_id)
    if source is None or not source.permits_automation:
        return _terms_restricted_result(source_id, source)
    if quota is not None and not quota.consume(source_id):
        return await _snapshot_fallback(ctx, source_id, identifier=identifier, name=name)

    gateway = ctx.fetch
    assert gateway is not None
    query = _live_query_params(source_id, identifier, name, state_code)
    outcome: LiveRegistryOutcome = await gateway.live_registry_lookup(source_id, query)
    if outcome.status == "rate_limited":
        delay = min(max(outcome.retry_after_seconds or 1, 1), 5)
        await sleep(delay)
        outcome = await gateway.live_registry_lookup(source_id, query)

    if outcome.status == "egress_denied":
        return LiveLookupResult(
            status="egress_denied",
            source="none",
            error_code=ErrorCode.EGRESS_DENIED,
            detail=outcome.detail,
        )
    if outcome.status == "terms_restricted":
        return _terms_restricted_result(source_id, source)
    if outcome.status != "ok":
        return LiveLookupResult(
            status="source_unavailable",
            source="none",
            error_code=ErrorCode.SOURCE_UNAVAILABLE,
            detail=outcome.detail,
        )
    hits = tuple(
        hit
        for rec in outcome.records[:10]
        if (hit := _hit_from_live_record(ctx, source_id, rec)) is not None
    )
    return LiveLookupResult(
        status="ok",
        source="live",
        records=hits,
        detail=f"Retrieved {len(hits)} live record(s) from {source_id}",
    )
