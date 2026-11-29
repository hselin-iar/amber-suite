"""cite(document_id, locator, quote?, data_class=?) -> unverified Evidence (DOC3-overall §3.3).

cite() never invents text. It reads the stored tokens or cells under the locator and builds the
canonical quote from them. A caller's `quote` only narrows that text: it must occur in the
canonical text, and the Evidence carries the document's characters, not the caller's. Price
tagging fails closed: a price-tagged token under the locator makes the evidence `price` whatever
the caller passed. Verification is §3.4's job: `verified` is always False here.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from amber.core.contract import ids
from amber.core.contract.evidence import Evidence, Locator
from amber.core.contract.registries import (
    DataClass,
    EvidenceSide,
    EvidenceTier,
    TolerantDataClass,
)
from amber.core.evidence.errors import CiteError
from amber.core.evidence.locator import LocatorError
from amber.core.evidence.normalize import bounded_find, normalize_quote
from amber.core.evidence.view import DocumentView
from amber.core.ingest.models import Route

__all__ = ["WEB_QUOTE_MAX_WORDS", "cite", "evidence_content_hash"]

WEB_QUOTE_MAX_WORDS = 15
"""L-4 `Evidence.quote`: at most 15 words for third-party web text (contract, not a tunable)."""

_TIER_BY_ROUTE: Mapping[Route, EvidenceTier] = {
    "text": EvidenceTier.DOCUMENT_TEXT,
    "ocr": EvidenceTier.DOCUMENT_OCR,
    "vlm": EvidenceTier.DOCUMENT_VLM,
    "docling": EvidenceTier.DOCUMENT_TABLE,
    "tabular": EvidenceTier.DOCUMENT_TABLE,
}
_WEB_TIERS = frozenset({EvidenceTier.MANUFACTURER_WEB, EvidenceTier.DISTRIBUTOR_WEB})
_SIDES = frozenset(s.value for s in EvidenceSide)


def evidence_content_hash(quote: str) -> str:
    """sha256 hex of the canonical quote."""
    return hashlib.sha256(quote.encode("utf-8")).hexdigest()


def _where(document_id: str, loc: Locator) -> str:
    parts = [f"{document_id} p.{loc.page}"]
    if loc.table_id is not None:
        parts.append(f"table {loc.table_id} row {loc.row} col {loc.col}")
    if loc.char_span is not None:
        parts.append(f"chars {loc.char_span[0]}-{loc.char_span[1]}")
    if loc.bbox is not None:
        parts.append("bbox(" + ", ".join(f"{v:.1f}" for v in loc.bbox) + ")")
    return " ".join(parts)


def _provenance_str(prov: Mapping[str, Any] | None, key: str) -> str | None:
    value = (prov or {}).get(key)
    return value if isinstance(value, str) else None


def cite(
    docs: DocumentView,
    document_id: str,
    locator: Locator,
    quote: str | None = None,
    data_class: TolerantDataClass | None = None,
    *,
    side: str | None = None,
    tier: str | None = None,
    claim_supported: str | None = None,
) -> Evidence:
    """Unverified Evidence whose quote is read from the document under `locator`.

    `side` defaults to the document's `doc_type` when that is an evidence side (bid, quote,
    schedule, web, ...); otherwise the caller must pass it. `tier` defaults from the page's
    route (text -> document_text, a table cell -> document_table, ocr -> document_ocr, ...).
    Raises CiteError (located message) when the locator does not resolve or the quote is not
    in the text under it.
    """
    record = docs.document(document_id)
    try:
        resolved = docs.resolve(document_id, locator)
    except LocatorError as exc:
        raise CiteError(f"cite failed at {_where(document_id, locator)}: {exc}") from exc
    canonical = normalize_quote(resolved.text)
    if quote is None:
        text = canonical
    else:
        wanted = normalize_quote(quote)
        if bounded_find(wanted, canonical) < 0:
            raise CiteError(
                f"quote {wanted!r} is not in the text at {_where(document_id, locator)}; "
                f"the text there reads {canonical[:120]!r}"
            )
        text = wanted
    if not text:
        raise CiteError(f"no text at {_where(document_id, locator)}")

    if side is None:
        if record.doc_type not in _SIDES:
            raise CiteError(f"side required: doc_type {record.doc_type!r} is not an evidence side")
        side = record.doc_type
    if tier is None:
        if record.doc_type == "web":
            raise CiteError("tier required for web evidence (manufacturer_web or distributor_web)")
        if resolved.kind == "table":
            tier = EvidenceTier.DOCUMENT_TABLE.value
        else:
            route = docs.page(document_id, locator.page).route
            mapped = _TIER_BY_ROUTE.get(route)
            if mapped is None:
                raise CiteError(f"tier required for a page on route {route!r}")
            tier = mapped.value
    if (tier in _WEB_TIERS or side == EvidenceSide.WEB) and len(text.split()) > WEB_QUOTE_MAX_WORDS:
        raise CiteError(
            f"web quote has {len(text.split())} words (max {WEB_QUOTE_MAX_WORDS}) at "
            f"{_where(document_id, locator)}; cite a narrower span"
        )
    if resolved.data_class == "price":
        data_class = DataClass.PRICE

    prov = record.provenance
    retrieved = _provenance_str(prov, "retrieved_at")
    return Evidence(
        evidence_id=ids.evidence_id(
            {
                "document_id": document_id,
                "document_version_hash": record.document_version_hash,
                "locator": locator,
                "quote": text,
            }
        ),
        tier=tier,  # pyright: ignore[reportArgumentType]  (validated by the tolerant enum)
        side=side,  # pyright: ignore[reportArgumentType]
        document_id=document_id,
        document_version_hash=record.document_version_hash,
        locator=locator,
        url=_provenance_str(prov, "source_url") or _provenance_str(prov, "url"),
        retrieved_at=datetime.fromisoformat(retrieved) if retrieved else None,
        fetch_receipt_id=_provenance_str(prov, "fetch_receipt_id"),
        content_hash=evidence_content_hash(text),
        quote=text,
        claim_supported=claim_supported,
        verified=False,
        data_class=data_class,
    )
