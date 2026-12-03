"""Live HTTP registry adapters executed only inside core/fetch (DOC4 C12)."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from datetime import datetime
from hashlib import sha256
from typing import Literal, cast

from pydantic import BaseModel, ConfigDict

from .fetch_http import HttpFetch, HttpResponse

LiveStatus = Literal[
    "ok",
    "egress_denied",
    "terms_restricted",
    "rate_limited",
    "source_unavailable",
]


class LiveRegistryRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    record_ref: str
    source_id: str
    fields: dict[str, str | None]
    content_hash: str
    retrieved_at: datetime
    source_url: str
    brand: str = ""
    model_number: str = ""
    raw: dict[str, object] = {}


class LiveRegistryOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    status: LiveStatus
    source_id: str
    records: tuple[LiveRegistryRecord, ...] = ()
    terms_decision: Literal["allowed", "restricted"] = "restricted"
    http_status: int | None = None
    retry_after_seconds: int | None = None
    detail: str = ""


_ENDPOINTS: dict[str, str] = {
    "gleif_api": "https://api.gleif.org/api/v1/lei-records",
    "sam_entity": "https://api.sam.gov/entity-information/v3/entities",
    "sec_tickers": "https://www.sec.gov/files/company_tickers.json",
    "usaspending_recipients": "https://api.usaspending.gov/api/v2/autocomplete/recipient/",
    "sam_exclusions": "https://api.sam.gov/entity-information/v4/exclusions",
    "energystar_ups": "https://data.energystar.gov/resource/ifxy-2uty.json",
}


def source_host_for(source_id: str) -> str:
    hosts = {
        "gleif_api": "api.gleif.org",
        "sam_entity": "api.sam.gov",
        "sam_exclusions": "api.sam.gov",
        "sec_tickers": "data.sec.gov",
        "usaspending_recipients": "api.usaspending.gov",
        "energystar_ups": "data.energystar.gov",
        "brave_search": "api.search.brave.com",
    }
    return hosts.get(source_id, "")


def _retry_after_seconds(headers: Mapping[str, str]) -> int | None:
    for key, value in headers.items():
        if key.lower() == "retry-after":
            try:
                parsed = int(value.strip())
            except ValueError:
                return None
            return max(parsed, 1)
    return None


def _request_spec(
    source_id: str, query: Mapping[str, str]
) -> tuple[str, dict[str, str | int], dict[str, str]]:
    headers: dict[str, str] = {"Accept": "application/json"}
    params: dict[str, str | int] = {}
    if source_id == "gleif_api":
        if lei := query.get("lei"):
            params["filter[lei]"] = lei
        elif name := query.get("name"):
            params["filter[entity.legalName]"] = name
        return _ENDPOINTS[source_id], params, headers
    if source_id == "sam_entity":
        if api_key := os.environ.get("SAM_API_KEY", "").strip():
            headers["X-Api-Key"] = api_key
        if uei := query.get("uei"):
            params["ueiSAM"] = uei
        elif name := query.get("name"):
            params["legalBusinessName"] = name
        if state := query.get("state_code"):
            params["physicalAddressProvinceOrStateCode"] = state
        return _ENDPOINTS[source_id], params, headers
    if source_id == "sam_exclusions":
        if api_key := os.environ.get("SAM_API_KEY", "").strip():
            headers["X-Api-Key"] = api_key
        if uei := query.get("uei"):
            params["ueiSAM"] = uei
        elif name := query.get("name"):
            params["q"] = name
        return _ENDPOINTS[source_id], params, headers
    if source_id == "sec_tickers":
        if cik := query.get("cik"):
            digits = "".join(ch for ch in cik if ch.isdigit()).zfill(10)
            return f"https://data.sec.gov/submissions/CIK{digits}.json", params, headers
        return _ENDPOINTS[source_id], params, headers
    if source_id == "usaspending_recipients":
        if uei := query.get("uei"):
            return f"https://api.usaspending.gov/api/v2/recipient/{uei}/", params, headers
        if name := query.get("name"):
            params["search_text"] = name
        return _ENDPOINTS[source_id], params, headers
    if source_id == "energystar_ups":
        if brand := query.get("brand"):
            params["brand_name"] = brand
        if model := query.get("model_number"):
            params["model_number"] = model
        return _ENDPOINTS[source_id], params, headers
    raise KeyError(source_id)


def _as_str(value: object) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _as_mapping(value: object) -> dict[str, object]:
    if isinstance(value, dict):
        items = cast("Mapping[object, object]", value)
        return {str(k): v for k, v in items.items()}
    return {}


def _as_list(value: object) -> list[object]:
    if isinstance(value, list):
        return list(cast("list[object]", value))
    return []


def _parse_gleif(
    payload: object, digest: str, retrieved_at: datetime, url: str
) -> list[LiveRegistryRecord]:
    root = _as_mapping(payload)
    records: list[LiveRegistryRecord] = []
    for item in _as_list(root.get("data")):
        entry = _as_mapping(item)
        attrs = _as_mapping(entry.get("attributes"))
        entity = _as_mapping(attrs.get("entity"))
        legal = _as_mapping(entity.get("legalName"))
        address = _as_mapping(entity.get("legalAddress"))
        lei = _as_str(attrs.get("lei")) or _as_str(entry.get("id"))
        legal_name = _as_str(legal.get("name"))
        if not lei or not legal_name:
            continue
        raw_status = (_as_str(entity.get("status")) or "").upper()
        status = (
            "ACTIVE_PER_REGISTRY"
            if raw_status == "ACTIVE"
            else "INACTIVE_PER_REGISTRY"
            if raw_status == "INACTIVE"
            else "STATUS_UNKNOWN"
        )
        records.append(
            LiveRegistryRecord(
                record_ref=lei,
                source_id="gleif_api",
                fields={
                    "legal_name": legal_name,
                    "scheme": "LEI",
                    "number": lei,
                    "status": status,
                    "postal_code": _as_str(address.get("postalCode")),
                },
                content_hash=digest,
                retrieved_at=retrieved_at,
                source_url=url,
                raw=entry,
            )
        )
    return records


def _parse_sam_entity(
    payload: object, digest: str, retrieved_at: datetime, url: str
) -> list[LiveRegistryRecord]:
    root = _as_mapping(payload)
    records: list[LiveRegistryRecord] = []
    for item in _as_list(root.get("entityData")):
        entry = _as_mapping(item)
        reg = _as_mapping(entry.get("entityRegistration"))
        core = _as_mapping(entry.get("coreData"))
        addr = _as_mapping(core.get("physicalAddress"))
        uei = _as_str(reg.get("ueiSAM"))
        legal_name = _as_str(reg.get("legalBusinessName"))
        if not uei or not legal_name:
            continue
        raw_status = (_as_str(reg.get("registrationStatus")) or "").lower()
        status = (
            "ACTIVE_PER_REGISTRY"
            if raw_status == "active"
            else "INACTIVE_PER_REGISTRY"
            if raw_status in {"inactive", "expired"}
            else "STATUS_UNKNOWN"
        )
        records.append(
            LiveRegistryRecord(
                record_ref=uei,
                source_id="sam_entity",
                fields={
                    "legal_name": legal_name,
                    "scheme": "UEI",
                    "number": uei,
                    "status": status,
                    "postal_code": _as_str(addr.get("zipCode")),
                },
                content_hash=digest,
                retrieved_at=retrieved_at,
                source_url=url,
                raw=entry,
            )
        )
    return records


def _parse_sec(
    payload: object, digest: str, retrieved_at: datetime, url: str, query: Mapping[str, str]
) -> list[LiveRegistryRecord]:
    root = _as_mapping(payload)
    if "name" in root and "cik" in root:
        cik = _as_str(root.get("cik")) or ""
        legal_name = _as_str(root.get("name")) or ""
        if not cik or not legal_name:
            return []
        business = _as_mapping(_as_mapping(root.get("addresses")).get("business"))
        return [
            LiveRegistryRecord(
                record_ref=f"CIK{cik.zfill(10)}",
                source_id="sec_tickers",
                fields={
                    "legal_name": legal_name,
                    "scheme": "SEC_CIK",
                    "number": cik.zfill(10),
                    "status": "ACTIVE_PER_REGISTRY",
                    "postal_code": _as_str(business.get("zipCode")),
                },
                content_hash=digest,
                retrieved_at=retrieved_at,
                source_url=url,
                raw=root,
            )
        ]
    wanted = (query.get("name") or "").casefold()
    records: list[LiveRegistryRecord] = []
    for raw_item in root.values():
        entry = _as_mapping(raw_item)
        title = _as_str(entry.get("title"))
        cik_val = entry.get("cik_str")
        if not title or cik_val is None:
            continue
        if wanted and wanted not in title.casefold():
            continue
        cik_num = str(cik_val).zfill(10)
        records.append(
            LiveRegistryRecord(
                record_ref=f"CIK{cik_num}",
                source_id="sec_tickers",
                fields={
                    "legal_name": title,
                    "scheme": "SEC_CIK",
                    "number": cik_num,
                    "status": "ACTIVE_PER_REGISTRY",
                    "postal_code": None,
                },
                content_hash=digest,
                retrieved_at=retrieved_at,
                source_url=url,
                raw=entry,
            )
        )
        if len(records) >= 10:
            break
    return records


def _parse_usaspending(
    payload: object, digest: str, retrieved_at: datetime, url: str
) -> list[LiveRegistryRecord]:
    root = _as_mapping(payload)
    raw_items = _as_list(root.get("results")) or ([root] if "uei" in root or "name" in root else [])
    records: list[LiveRegistryRecord] = []
    for item in raw_items:
        entry = _as_mapping(item)
        uei = _as_str(entry.get("uei"))
        rec_id = _as_str(entry.get("recipient_id")) or uei
        legal_name = _as_str(entry.get("name")) or _as_str(entry.get("recipient_name"))
        if not rec_id or not legal_name:
            continue
        records.append(
            LiveRegistryRecord(
                record_ref=rec_id,
                source_id="usaspending_recipients",
                fields={
                    "legal_name": legal_name,
                    "scheme": "UEI" if uei else "OTHER",
                    "number": uei or rec_id,
                    "status": "ACTIVE_PER_REGISTRY",
                    "postal_code": _as_str(entry.get("postal_code")),
                },
                content_hash=digest,
                retrieved_at=retrieved_at,
                source_url=url,
                raw=entry,
            )
        )
    return records


def _parse_sam_exclusions(
    payload: object, digest: str, retrieved_at: datetime, url: str
) -> list[LiveRegistryRecord]:
    root = _as_mapping(payload)
    records: list[LiveRegistryRecord] = []
    for item in _as_list(root.get("excludedEntity")):
        entry = _as_mapping(item)
        ident = _as_mapping(entry.get("exclusionIdentification"))
        details = _as_mapping(entry.get("exclusionDetails"))
        uei = _as_str(ident.get("ueiSAM")) or _as_str(entry.get("uei"))
        legal_name = _as_str(ident.get("name")) or _as_str(entry.get("legal_name"))
        record_ref = (
            _as_str(ident.get("recordRef")) or _as_str(entry.get("record_ref")) or uei or ""
        )
        effective_on = _as_str(details.get("activeDate")) or _as_str(entry.get("effective_on"))
        valid_until = _as_str(details.get("terminationDate")) or _as_str(entry.get("valid_until"))
        status = (
            _as_str(details.get("status")) or _as_str(entry.get("exclusion_status")) or "active"
        ).lower()
        if not uei or not record_ref or not effective_on or not valid_until:
            continue
        records.append(
            LiveRegistryRecord(
                record_ref=record_ref,
                source_id="sam_exclusions",
                fields={
                    "uei": uei,
                    "legal_name": legal_name,
                    "exclusion_status": status,
                    "effective_on": effective_on,
                    "valid_until": valid_until,
                },
                content_hash=digest,
                retrieved_at=retrieved_at,
                source_url=url,
                raw=entry,
            )
        )
    return records


def _parse_energystar(
    payload: object, digest: str, retrieved_at: datetime, url: str, query: Mapping[str, str]
) -> list[LiveRegistryRecord]:
    rows = _as_list(payload)
    brand_q = (query.get("brand") or "").casefold()
    model_q = (query.get("model_number") or "").casefold()
    records: list[LiveRegistryRecord] = []
    for item in rows[:25]:
        entry = _as_mapping(item)
        brand = _as_str(entry.get("brand_name")) or ""
        model = _as_str(entry.get("model_number")) or ""
        if brand_q and brand.casefold() != brand_q:
            continue
        if model_q and model.casefold() != model_q:
            continue
        rec_id = _as_str(entry.get("pd_id")) or f"{brand}:{model}"
        records.append(
            LiveRegistryRecord(
                record_ref=rec_id,
                source_id="energystar_ups",
                brand=brand,
                model_number=model,
                fields={k: _as_str(v) for k, v in entry.items()},
                content_hash=digest,
                retrieved_at=retrieved_at,
                source_url=url,
                raw=entry,
            )
        )
    return records[:10]


def _parse_response(
    source_id: str,
    response: HttpResponse,
    retrieved_at: datetime,
    url: str,
    query: Mapping[str, str],
) -> list[LiveRegistryRecord]:
    raw_bytes = response.content
    digest = "sha256:" + sha256(raw_bytes).hexdigest()
    payload = cast(object, json.loads(raw_bytes.decode("utf-8")))
    if source_id == "gleif_api":
        return _parse_gleif(payload, digest, retrieved_at, url)
    if source_id == "sam_entity":
        return _parse_sam_entity(payload, digest, retrieved_at, url)
    if source_id == "sec_tickers":
        return _parse_sec(payload, digest, retrieved_at, url, query)
    if source_id == "usaspending_recipients":
        return _parse_usaspending(payload, digest, retrieved_at, url)
    if source_id == "sam_exclusions":
        return _parse_sam_exclusions(payload, digest, retrieved_at, url)
    if source_id == "energystar_ups":
        return _parse_energystar(payload, digest, retrieved_at, url, query)
    return []


async def execute_live_registry_query(
    http: HttpFetch,
    source_id: str,
    query: Mapping[str, str],
    *,
    purpose: str,
    clock: Callable[[], datetime],
    egress_error: type[Exception] = PermissionError,
    transport_error: type[Exception] = OSError,
) -> LiveRegistryOutcome:
    """Execute one live JSON registry query via HttpFetch (call_context + pacer)."""
    try:
        url, params, headers = _request_spec(source_id, query)
    except KeyError:
        return LiveRegistryOutcome(
            status="source_unavailable",
            source_id=source_id,
            terms_decision="allowed",
            detail=f"Unsupported live source_id {source_id!r}",
        )
    try:
        response = await http.get(url, purpose, headers=headers, params=params or None)
    except egress_error:
        return LiveRegistryOutcome(
            status="egress_denied",
            source_id=source_id,
            terms_decision="allowed",
            detail="Egress guard denied live registry call",
        )
    except (transport_error, TimeoutError):
        return LiveRegistryOutcome(
            status="source_unavailable",
            source_id=source_id,
            terms_decision="allowed",
            detail="Registry host could not be reached",
        )

    if response.status_code == 429:
        return LiveRegistryOutcome(
            status="rate_limited",
            source_id=source_id,
            terms_decision="allowed",
            http_status=429,
            retry_after_seconds=_retry_after_seconds(response.headers),
            detail="Registry API returned HTTP 429",
        )
    if not 200 <= response.status_code < 300:
        return LiveRegistryOutcome(
            status="source_unavailable",
            source_id=source_id,
            terms_decision="allowed",
            http_status=response.status_code,
            detail=f"Registry API returned HTTP {response.status_code}",
        )
    try:
        records = _parse_response(source_id, response, clock(), url, query)
    except (UnicodeDecodeError, ValueError):
        return LiveRegistryOutcome(
            status="source_unavailable",
            source_id=source_id,
            terms_decision="allowed",
            http_status=response.status_code,
            detail="Registry API returned malformed JSON",
        )
    return LiveRegistryOutcome(
        status="ok",
        source_id=source_id,
        records=tuple(records),
        terms_decision="allowed",
        http_status=response.status_code,
    )
