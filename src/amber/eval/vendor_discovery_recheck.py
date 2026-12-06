"""Independent vendor-discovery fabrication & cluster check (DOC3-VD §P.10, DOC4 C10).

Imports only stdlib, rapidfuzz, and shared `amber.core.contract` types — never `amber.specialists`.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from rapidfuzz import fuzz

from amber.core.contract.envelope import Envelope
from amber.core.contract.evidence import Evidence, FetchReceipt

__all__ = ["VendorRecheck", "recheck_vendors"]

_WS = re.compile(r"\s+")
_MAKER_BACKED_ROLES = frozenset({"AUTHORIZED_DISTRIBUTOR", "MANUFACTURER_REP"})


def _normalise(text: str) -> str:
    return _WS.sub(" ", unicodedata.normalize("NFKC", text)).strip().casefold()


@dataclass(frozen=True)
class VendorRecheck:
    finding_id: str
    company_id: str | None
    fabricated: bool
    reasons: tuple[str, ...]


def recheck_vendors(
    envelope: Envelope,
    *,
    documents: Mapping[str, str],
    receipts: Mapping[str, FetchReceipt] = {},
    maker_channel_entities: Sequence[str] = (),
    gold_cluster_by_company: Mapping[str, set[str]] = {},
    min_token_set_ratio: float = 92.0,
) -> list[VendorRecheck]:
    """Verify every returned candidate/lead against snapshot text, receipts, roles, and clusters."""
    ev_by_id: dict[str, Evidence] = {ev.evidence_id: ev for ev in envelope.evidence}
    maker_backed = set(maker_channel_entities)
    results: list[VendorRecheck] = []

    for finding in sorted(envelope.findings, key=lambda f: f.finding_id):
        if finding.type not in {
            "vendor_discovery.vendor_candidate",
            "vendor_discovery.vendor_lead_unranked",
        }:
            continue
        reasons: list[str] = []
        payload = finding.payload
        cid = payload.get("company_id") if isinstance(payload.get("company_id"), str) else None
        raw_name = str(payload.get("legal_name") or payload.get("surface_name") or "")
        norm_name = _normalise(raw_name)

        cited = [ev_by_id[eid] for eid in finding.evidence_ids if eid in ev_by_id]
        if not cited:
            reasons.append("missing_evidence")

        name_ok = False
        receipt_ok = True
        for ev in cited:
            if ev.fetch_receipt_id and ev.fetch_receipt_id not in receipts:
                receipt_ok = False
            if ev.document_id and ev.document_id in documents:
                score = fuzz.token_set_ratio(norm_name, _normalise(documents[ev.document_id]))
                if score >= min_token_set_ratio:
                    name_ok = True
            elif ev.quote:
                score = fuzz.token_set_ratio(norm_name, _normalise(ev.quote))
                if score >= min_token_set_ratio:
                    name_ok = True

        if not name_ok:
            reasons.append("name_below_token_set_threshold")
        if not receipt_ok:
            reasons.append("missing_fetch_receipt")

        role = str(payload.get("role") or "")
        role_basis = str(payload.get("role_basis") or "")
        if role in _MAKER_BACKED_ROLES and (
            role_basis != "MAKER_CHANNEL"
            or (cid is not None and maker_backed and cid not in maker_backed)
        ):
            reasons.append("unbacked_authorized_role")

        if cid is not None and len(gold_cluster_by_company.get(cid, set())) > 1:
            reasons.append("multi_entity_company_cluster")

        results.append(
            VendorRecheck(
                finding_id=finding.finding_id,
                company_id=cid,
                fabricated=bool(reasons),
                reasons=tuple(sorted(set(reasons))),
            )
        )
    return results
