"""Evidence (DOC3-overall §3.13 L-4; DOC2-overall §2.15 A). LOCKED."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from amber.core.contract.base import DocumentId, EvidenceId, OpenModel, StrictModel
from amber.core.contract.registries import (
    TolerantDataClass,
    TolerantEvidenceSide,
    TolerantEvidenceTier,
)

__all__ = ["Evidence", "FetchReceipt", "Locator", "Normalized"]


class Locator(StrictModel):
    page: int = Field(ge=1)
    """1-based. System artefacts use page=1 with table_id=<kind> (CR-DOC3-private_deployment-01)."""
    bbox: tuple[float, float, float, float] | None
    """PDF points, origin top-left after rotation normalisation."""
    table_id: str | None = None
    row: int | None = None
    col: int | None = None
    char_span: tuple[int, int] | None = None


class Normalized(OpenModel):
    """Evidence normalisation {comparator, value, unit} (§2.13)."""

    comparator: str
    value: Any
    unit: str | None = None


class Evidence(OpenModel):
    evidence_id: EvidenceId
    tier: TolerantEvidenceTier
    side: TolerantEvidenceSide
    document_id: DocumentId | None
    document_version_hash: str | None
    locator: Locator | None
    url: str | None = None
    retrieved_at: datetime | None = None
    fetch_receipt_id: str | None = None
    content_hash: str
    quote: str
    """Verbatim; at most 15 words for third-party web text."""
    normalized: Normalized | None = None
    claim_supported: str | None = None
    verified: bool
    verifier_log: dict[str, Any] | None = None
    data_class: TolerantDataClass | None = None
    """`price` marks a price-bearing quote, served only with access.price_view
    (CR-DOC3-bid_leveling-01)."""


class FetchReceipt(OpenModel):
    """Shared table written only by code (§2.15 A; CR-vendor_discovery-05)."""

    receipt_id: str
    url: str
    final_url: str
    http_status: int
    fetched_at: datetime
    content_hash: str
    warc_record_id: str | None
    provider: str
    terms_decision: Literal["allowed", "transient_only", "denied", "unknown"]
    liveness_checked_at: datetime | None
