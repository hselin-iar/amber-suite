"""Independent product-discovery fabrication & manifest check (DOC3-PD §P.10, DOC4 C10).

Imports nothing from `amber.specialists`, `amber.core.verifier`, `amber.core.evidence`,
or `amber.core.ingest`.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from amber.core.contract.envelope import Envelope
from amber.core.contract.evidence import Evidence, FetchReceipt
from amber.core.contract.finding import Finding

__all__ = [
    "CandidateRecheck",
    "normalise_text",
    "recheck_candidates",
    "verify_receipt_mac",
]

_WS = re.compile(r"\s+")


def normalise_text(text: str) -> str:
    """NFKC + whitespace collapse + casefold (independent normaliser)."""
    return _WS.sub(" ", unicodedata.normalize("NFKC", text)).strip().casefold()


def verify_receipt_mac(
    receipt: FetchReceipt,
    *,
    mac_key: bytes | None = None,
    mac_hex: str | None = None,
) -> bool:
    """Verify optional HMAC-SHA256 over the receipt's canonical binding fields."""
    if mac_key is None or mac_hex is None:
        return True
    payload = (
        f"{receipt.receipt_id}|{receipt.url}|{receipt.final_url}|{receipt.content_hash}".encode()
    )
    expected = hmac.new(mac_key, payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, mac_hex)


def _page_text(content: bytes, media_type: str, page: int | None) -> str:
    if media_type.startswith("text/") or media_type == "application/json":
        text = content.decode("utf-8", errors="replace")
        pages = text.split("\f")
        if page is not None and 1 <= page <= len(pages):
            return pages[page - 1]
        return text
    if media_type == "application/pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(content))
        if page is not None and 1 <= page <= len(reader.pages):
            return reader.pages[page - 1].extract_text() or ""
        return "\n".join(p.extract_text() or "" for p in reader.pages)
    return content.decode("utf-8", errors="replace")


@dataclass(frozen=True)
class CandidateRecheck:
    finding_id: str
    product_id: str | None
    fabricated: bool
    reasons: tuple[str, ...]


def recheck_candidates(
    envelope: Envelope,
    *,
    documents: Mapping[str, tuple[bytes, str]],
    receipts: Mapping[str, FetchReceipt] = {},
    manifest_urls: Sequence[str] = (),
    mac_key: bytes | None = None,
    receipt_macs: Mapping[str, str] = {},
) -> list[CandidateRecheck]:
    """Verify every released candidate against stored content, receipts, and URL manifest."""
    ev_by_id: dict[str, Evidence] = {ev.evidence_id: ev for ev in envelope.evidence}
    allowed_urls = set(manifest_urls)
    results: list[CandidateRecheck] = []
    for finding in sorted(envelope.findings, key=lambda f: f.finding_id):
        if finding.type != "product_discovery.candidate_product":
            continue
        results.append(
            _check_one(
                finding,
                ev_by_id,
                documents=documents,
                receipts=receipts,
                allowed_urls=allowed_urls,
                mac_key=mac_key,
                receipt_macs=receipt_macs,
            )
        )
    return results


def _check_one(
    finding: Finding,
    ev_by_id: Mapping[str, Evidence],
    *,
    documents: Mapping[str, tuple[bytes, str]],
    receipts: Mapping[str, FetchReceipt],
    allowed_urls: set[str],
    mac_key: bytes | None,
    receipt_macs: Mapping[str, str],
) -> CandidateRecheck:
    reasons: list[str] = []
    payload = finding.payload
    product_id = payload.get("product_id") if isinstance(payload.get("product_id"), str) else None
    maker = str(payload.get("maker_entity_text") or "")
    model = str(payload.get("model") or "")
    norm_maker = normalise_text(maker)
    norm_model = normalise_text(model)

    cited_evs = [ev_by_id[eid] for eid in finding.evidence_ids if eid in ev_by_id]
    if not cited_evs:
        reasons.append("no_cited_evidence")

    matched_maker_model = False
    for ev in cited_evs:
        if ev.url and allowed_urls and ev.url not in allowed_urls:
            reasons.append("url_not_in_manifest")
        if ev.fetch_receipt_id:
            rec = receipts.get(ev.fetch_receipt_id)
            if rec is None:
                reasons.append("missing_fetch_receipt")
            elif not verify_receipt_mac(
                rec, mac_key=mac_key, mac_hex=receipt_macs.get(rec.receipt_id)
            ):
                reasons.append("invalid_receipt_mac")
            elif allowed_urls and rec.url not in allowed_urls:
                reasons.append("receipt_url_not_in_manifest")
        if ev.document_id and ev.document_id in documents:
            content, media_type = documents[ev.document_id]
            page_no = ev.locator.page if ev.locator else None
            norm_page = normalise_text(_page_text(content, media_type, page_no))
            if (not norm_maker or norm_maker in norm_page) and (
                not norm_model or norm_model in norm_page
            ):
                matched_maker_model = True
        elif ev.quote:
            norm_q = normalise_text(ev.quote)
            if (not norm_maker or norm_maker in norm_q) and (
                not norm_model or norm_model in norm_q
            ):
                matched_maker_model = True

    if not matched_maker_model:
        reasons.append("maker_or_model_not_in_source")

    return CandidateRecheck(
        finding_id=finding.finding_id,
        product_id=product_id,
        fabricated=bool(reasons),
        reasons=tuple(sorted(set(reasons))),
    )
