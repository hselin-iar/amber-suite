"""Live per-UEI exclusion registry client for prequalification (strictly via ctx.fetch)."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from typing import Literal

from pydantic import ValidationError

from amber.core.contract import Evidence, EvidenceSide, EvidenceTier, ids
from amber.core.contract.registries import ErrorCode
from amber.core.contract.tasks.prequal import NotAssessedReason
from amber.core.fetch import LiveRegistryOutcome, LiveRegistryRecord
from amber.core.specialist import RunContext
from amber.specialists.prequal.tools import ExclusionRow, VerifiedExclusion

_UEI_RE = re.compile(r"^[A-Z0-9]{12}$")


@dataclass(frozen=True)
class LiveExclusionOutcome:
    status: Literal["ok", "egress_denied", "terms_restricted", "source_unavailable"]
    hits: tuple[VerifiedExclusion, ...] = ()
    not_assessed_reason: NotAssessedReason | None = None
    error_code: ErrorCode | None = None
    attempts: int = 0
    detail: str = ""


def _egress_blocked(ctx: RunContext) -> str | None:
    if ctx.request.mode != "ONLINE":
        return "Live prequalification registry lookups require ONLINE mode"
    if ctx.profile.location_policy == "LOCAL_ONLY" or ctx.profile.web_mode != "ONLINE":
        return "Active profile prohibits external registry egress"
    if ctx.profile.flags.get("eval_mode") is True or ctx.request.caller.startswith("eval"):
        return "Live registry lookups are disabled during evaluations"
    if ctx.fetch is None or ctx.fetch.mode != "ONLINE":
        return "Online FetchGateway is unavailable"
    return None


def _verify_live_exclusion(
    ctx: RunContext, source_id: str, rec: LiveRegistryRecord, uei: str, as_of: date
) -> VerifiedExclusion | None:
    fields = rec.fields
    try:
        row = ExclusionRow.model_validate(
            {
                "snapshot_id": f"LIVE-{rec.retrieved_at.date().isoformat()}",
                "record_ref": rec.record_ref,
                "content_hash": rec.content_hash,
                "uei": fields.get("uei"),
                "legal_name": fields.get("legal_name"),
                "exclusion_status": fields.get("exclusion_status") or "active",
                "effective_on": fields.get("effective_on"),
                "valid_until": fields.get("valid_until"),
            }
        )
    except ValidationError:
        return None
    if row.uei != uei or not row.effective_on <= as_of <= row.valid_until:
        return None
    evidence_fields = {
        "uei": row.uei,
        "exclusion_status": row.exclusion_status,
        "effective_on": row.effective_on.isoformat(),
        "valid_until": row.valid_until.isoformat(),
        "snapshot_id": row.snapshot_id,
        "record_ref": row.record_ref,
    }
    if row.legal_name:
        evidence_fields["legal_name"] = row.legal_name
    evidence = [
        Evidence(
            evidence_id=ids.evidence_id([source_id, row.content_hash, key, value]),
            tier=EvidenceTier.REGISTRY,
            side=EvidenceSide.REGISTRY,
            document_id=None,
            document_version_hash=None,
            locator=None,
            url=rec.source_url,
            content_hash=row.content_hash,
            quote=value,
            verified=False,
            verifier_log={"field": key, "source_id": source_id},
        )
        for key, value in evidence_fields.items()
    ]
    if any(not ctx.verifier.verify(item).verified for item in evidence):
        return None
    return VerifiedExclusion(
        record=row,
        evidence=tuple(item.model_copy(update={"verified": True}) for item in evidence),
        source_id=source_id,
    )


class LiveRegistryClient:
    """Per-UEI live exclusion client routing every request through ctx.fetch."""

    def __init__(
        self,
        ctx: RunContext,
        *,
        source_id: str = "sam_exclusions",
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        default_retry_seconds: int = 1,
        max_retry_seconds: int = 5,
    ) -> None:
        self._ctx = ctx
        self._source_id = source_id
        self._sleep = sleep
        self._default_retry_seconds = default_retry_seconds
        self._max_retry_seconds = max_retry_seconds

    async def lookup_uei(self, uei: str, *, as_of: date) -> LiveExclusionOutcome:
        if blocked := _egress_blocked(self._ctx):
            return LiveExclusionOutcome(
                status="egress_denied",
                not_assessed_reason=NotAssessedReason.egress_denied,
                error_code=ErrorCode.EGRESS_DENIED,
                attempts=0,
                detail=blocked,
            )
        normalized_uei = uei.strip().upper()
        if not _UEI_RE.fullmatch(normalized_uei):
            return LiveExclusionOutcome(
                status="source_unavailable",
                not_assessed_reason=NotAssessedReason.source_unavailable,
                error_code=ErrorCode.SOURCE_UNAVAILABLE,
                attempts=0,
                detail="Vendor UEI is missing or malformed for live lookup",
            )
        gateway = self._ctx.fetch
        assert gateway is not None
        outcome: LiveRegistryOutcome = await gateway.live_registry_lookup(
            self._source_id, {"uei": normalized_uei}, purpose="prequal.live_registry"
        )
        attempts = 1
        if outcome.status == "rate_limited":
            delay = min(
                max(outcome.retry_after_seconds or self._default_retry_seconds, 1),
                self._max_retry_seconds,
            )
            await self._sleep(delay)
            outcome = await gateway.live_registry_lookup(
                self._source_id, {"uei": normalized_uei}, purpose="prequal.live_registry"
            )
            attempts = 2

        if outcome.status == "egress_denied":
            return LiveExclusionOutcome(
                status="egress_denied",
                not_assessed_reason=NotAssessedReason.egress_denied,
                error_code=ErrorCode.EGRESS_DENIED,
                attempts=attempts,
                detail=outcome.detail,
            )
        if outcome.status == "terms_restricted":
            return LiveExclusionOutcome(
                status="terms_restricted",
                not_assessed_reason=NotAssessedReason.terms_restricted,
                error_code=ErrorCode.TERMS_RESTRICTED,
                attempts=attempts,
                detail=outcome.detail,
            )
        if outcome.status != "ok":
            return LiveExclusionOutcome(
                status="source_unavailable",
                not_assessed_reason=NotAssessedReason.source_unavailable,
                error_code=ErrorCode.SOURCE_UNAVAILABLE,
                attempts=attempts,
                detail=outcome.detail,
            )
        hits = tuple(
            hit
            for rec in outcome.records
            if (
                hit := _verify_live_exclusion(
                    self._ctx, self._source_id, rec, normalized_uei, as_of
                )
            )
            is not None
        )
        return LiveExclusionOutcome(status="ok", hits=hits, attempts=attempts)
