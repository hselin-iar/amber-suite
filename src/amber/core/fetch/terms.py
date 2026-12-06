from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal, cast

import yaml
from pydantic import BaseModel

Robots = Literal["allowed", "absent", "disallowed"]

SOURCE_HOSTS: dict[str, str] = {
    "brave_search": "api.search.brave.com",
    "energystar_ups": "data.energystar.gov",
    "gleif_api": "api.gleif.org",
    "sam_entity": "api.sam.gov",
    "sam_exclusions": "api.sam.gov",
    "sec_tickers": "data.sec.gov",
    "usaspending_recipients": "api.usaspending.gov",
    "ul_product_iq": "iq.ul.com",
    "ahri_directory": "www.ahridirectory.org",
    "etim": "www.etim-international.com",
}


@dataclass(frozen=True)
class LoadedSources:
    by_host: dict[str, "SourcePolicy"]
    by_source: dict[str, "SourcePolicy"]


class ChannelSource(BaseModel):
    url: str
    label: str
    region_key: str


class SourcePolicy(BaseModel):
    host: str
    source_id: str = ""
    terms_checked_at: date | None = None
    automation_allowed: bool = False
    storage_allowed: bool | Literal["transient"] = False
    benchmark_allowed: bool = False
    robots: Robots = "disallowed"
    equipment_classes: tuple[str, ...] = ()
    channel_pages: tuple[ChannelSource, ...] = ()

    @property
    def terms_ok(self) -> bool:
        return self.automation_allowed and self.terms_checked_at is not None

    @property
    def snapshot_terms_ok(self) -> bool:
        return self.terms_checked_at is not None and self.storage_allowed is True


def load_sources(path: Path) -> dict[str, SourcePolicy]:
    data = (
        cast(
            "dict[str, dict[str, dict[str, object]]] | None",
            yaml.safe_load(path.read_text(encoding="utf-8")),  # pyright: ignore[reportUnknownMemberType]
        )
        or {}
    )
    rows = data.get("sources", {})
    policies: dict[str, SourcePolicy] = {}
    for source_id, row in rows.items():
        policy = SourcePolicy.model_validate({**row, "source_id": source_id})
        host = policy.host.lower().rstrip(".")
        if host in policies:
            raise ValueError(f"Duplicate source host: {host}")
        policies[host] = policy
    return policies


def _storage_value(raw: object) -> bool | Literal["transient"]:
    if raw == "transient":
        return "transient"
    return bool(raw == "snapshot" or raw is True)


def _policy_from_row(source_id: str, row: dict[str, object]) -> SourcePolicy:
    host = row.get("host")
    resolved_host = (
        str(host).lower().rstrip(".")
        if isinstance(host, str) and host.strip()
        else SOURCE_HOSTS.get(source_id, f"{source_id}.invalid")
    )
    return SourcePolicy.model_validate(
        {
            **row,
            "host": resolved_host,
            "source_id": source_id,
            "storage_allowed": _storage_value(row.get("storage_allowed", False)),
        }
    )


def load_sources_policies(path: Path) -> LoadedSources:
    """Load source terms policies across specialist sections in config/sources.yaml."""
    raw = (
        cast(
            "dict[str, object] | None",
            yaml.safe_load(path.read_text(encoding="utf-8")),  # pyright: ignore[reportUnknownMemberType]
        )
        or {}
    )
    sections: list[dict[str, object]] = []
    if isinstance(top_sources := raw.get("sources"), dict):
        sections.append(cast("dict[str, object]", top_sources))
    if isinstance(pd := raw.get("product_discovery"), dict):
        pd_dict = cast("dict[str, object]", pd)
        if isinstance(pd_sources := pd_dict.get("sources"), dict):
            sections.append(cast("dict[str, object]", pd_sources))
    for section_name in ("prequal", "vendor_discovery"):
        if isinstance(sec := raw.get(section_name), dict):
            sections.append(cast("dict[str, object]", sec))

    by_source: dict[str, SourcePolicy] = {}
    by_host: dict[str, SourcePolicy] = {}
    for section in sections:
        for source_id, row in section.items():
            if not isinstance(row, dict):
                continue
            policy = _policy_from_row(source_id, cast("dict[str, object]", row))
            by_source[source_id] = policy
            existing = by_host.get(policy.host)
            if existing is None or (policy.terms_ok and not existing.terms_ok):
                by_host[policy.host] = policy
    return LoadedSources(by_host=by_host, by_source=by_source)
