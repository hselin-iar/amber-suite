from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel

Robots = Literal["allowed", "absent", "disallowed"]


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


def load_sources(path: Path) -> dict[str, SourcePolicy]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    rows = data.get("sources", {})
    policies = {}
    for source_id, row in rows.items():
        policy = SourcePolicy(source_id=source_id, **row)
        host = policy.host.lower().rstrip(".")
        if host in policies:
            raise ValueError(f"Duplicate source host: {host}")
        policies[host] = policy
    return policies
