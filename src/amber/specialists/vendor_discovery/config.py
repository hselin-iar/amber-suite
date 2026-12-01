"""Load discovery code maps and provenance-bearing rules."""

from datetime import date
from hashlib import sha256
from pathlib import Path
from typing import Literal, cast

import yaml
from pydantic import Field, TypeAdapter

from amber.core.contract import StrictModel
from amber.core.contract.shared_types import EquipmentClass
from amber.core.contract.tasks.vendor_discovery import SourceClass, TradeCode


class CodeRow(StrictModel):
    status: Literal["sourced", "proposed", "verify"]
    source: str = Field(min_length=1)


class EquipmentRow(CodeRow):
    maker: str | None
    wholesale: str | None


class TradeRow(CodeRow):
    naics: str
    division: str | None
    licences: dict[str, list[str]]


class SectionRow(CodeRow):
    equipment_class: EquipmentClass
    ambiguous_with: TradeCode | None = None


class Setting(StrictModel):
    value: object
    basis: Literal["team_default", "sourced", "proposed"]
    source: str = Field(min_length=1)


class RuleFile(StrictModel):
    version: str
    vendor_discovery: dict[str, Setting]


class CodeMaps(StrictModel):
    equipment: dict[EquipmentClass, EquipmentRow]
    trades: dict[TradeCode, TradeRow]
    sections: dict[str, SectionRow]


class SourceRow(StrictModel):
    source_class: SourceClass
    family: str
    rank: int = Field(ge=1, le=4)
    valid_days: int | None = Field(default=None, ge=1)
    confers: list[str]
    terms_url: str | None = None
    terms_checked_at: date | None = None
    automation_allowed: bool
    storage_allowed: Literal["none", "transient", "snapshot"]
    benchmark_allowed: bool
    attribution: str
    offline_snapshot: bool

    @property
    def permits_automation(self) -> bool:
        return self.automation_allowed and self.terms_checked_at is not None


class DiscoveryConfig(StrictModel):
    sources: dict[str, SourceRow]
    codes: CodeMaps
    rules: RuleFile
    config_hash: str


def load_config(root: Path) -> DiscoveryConfig:
    paths = (
        "vendor_discovery/equipment_classes.yaml",
        "vendor_discovery/trades.yaml",
        "vendor_discovery/spec_sections.yaml",
        "rulepacks/vendor_discovery.yaml",
        "sources.yaml",
    )
    data = [(root / path).read_bytes() for path in paths]
    values = [
        cast(object, yaml.safe_load(raw))  # pyright: ignore[reportUnknownMemberType]
        for raw in data
    ]
    codes = CodeMaps.model_validate(
        dict(zip(("equipment", "trades", "sections"), values[:3], strict=True))
    )
    sources_file = TypeAdapter(dict[str, object]).validate_python(values[4])
    sources = TypeAdapter(dict[str, SourceRow]).validate_python(sources_file["vendor_discovery"])
    return DiscoveryConfig(
        sources=sources,
        codes=codes,
        rules=RuleFile.model_validate(values[3]),
        config_hash=sha256(b"".join(sha256(raw).digest() for raw in data)).hexdigest(),
    )
