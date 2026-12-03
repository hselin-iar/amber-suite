"""Read the lead-time source registry without contacting configured hosts."""

from datetime import date
from pathlib import Path
from typing import Literal, cast

import yaml
from pydantic import TypeAdapter

from amber.core.contract import OpenModel
from amber.core.contract.tasks.lead_time import EquipmentSubclass, Rank


class SourceRegistryEntry(OpenModel):
    source_id: str
    publisher: str
    rank: Rank | Literal["C"]
    class_subclasses: tuple[EquipmentSubclass, ...]
    url: str | None = None
    original_source_key_hint: str | None = None
    terms_url: str | None = None
    terms_checked_at: date | None = None
    automation_allowed: bool = False
    storage_allowed: Literal["none", "snapshot", "transient"] = "none"
    benchmark_allowed: bool = False
    attribution: str | None = None


def load_sources_registry(path: Path) -> tuple[SourceRegistryEntry, ...]:
    content = cast(object, yaml.safe_load(path.read_bytes()))  # pyright: ignore[reportUnknownMemberType]
    root = TypeAdapter(dict[str, object]).validate_python(content)
    rows = root.get("lead_time", [])
    if isinstance(rows, dict):
        keyed = TypeAdapter(dict[str, dict[str, object]]).validate_python(rows)
        rows = [{**record, "source_id": source_id} for source_id, record in keyed.items()]
    entries = TypeAdapter(tuple[SourceRegistryEntry, ...]).validate_python(rows)
    if len({row.source_id for row in entries}) != len(entries):
        raise ValueError("Lead-time source identifiers must be unique")
    return entries
