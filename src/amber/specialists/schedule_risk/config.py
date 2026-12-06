"""Schedule risk configuration loaders and hash helpers (DOC3 §P.3.6, §P.13 row 2)."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator, Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, cast

import yaml
from pydantic import Field

from amber.core.contract import MilestoneEvent, StrictModel
from amber.core.contract.tasks.schedule_risk import ChainStage, MitigationCode

__all__ = [
    "CheckRuleConfig",
    "ClockAnchorEntry",
    "ClockAnchorsConfig",
    "DcmaCatalogConfig",
    "MitigationEntry",
    "MitigationTableConfig",
    "config_hash",
    "load_clock_anchors",
    "load_dcma_config",
    "load_mitigation_table",
    "load_rulepack",
    "rulepack_value",
]


class CheckRuleConfig(StrictModel):
    name: str
    operator: Literal["gt", "lt", "proportional", "report_only", "structural"]
    threshold: Decimal | None
    unit: str
    basis: str
    tune: str | None = None
    requires_baseline: bool = False
    high_float_wd: int | None = None
    high_duration_wd: int | None = None


class DcmaCatalogConfig(StrictModel):
    version: str
    dcma: dict[str, CheckRuleConfig]
    pc: dict[str, CheckRuleConfig]


class MitigationEntry(StrictModel):
    owner_role: str
    requires_compliance_check: bool
    tradeoffs: list[str] = Field(min_length=1, max_length=3)
    basis: str


class MitigationTableConfig(StrictModel):
    version: str
    options: dict[MitigationCode, MitigationEntry]


class ClockAnchorEntry(StrictModel):
    stage: ChainStage | None
    requires_actual_date: bool
    basis: str


class ClockAnchorsConfig(StrictModel):
    version: str
    anchors: dict[MilestoneEvent, ClockAnchorEntry]


def config_hash(path: str | Path) -> str:
    """Return lowercase SHA-256 hex digest of a configuration file."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _load_yaml(path: str | Path) -> Any:
    parsed = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if parsed is None:
        raise ValueError(f"configuration file is empty: {path}")
    return parsed


def _validate_basis(basis: str, value: Any, tune: str | None) -> None:
    if not basis.strip():
        raise ValueError("basis must not be empty")
    if basis == "no_public_default":
        if tune != "on dev":
            raise ValueError("no_public_default values must be marked tune: on dev")
    elif value is None:
        raise ValueError(f"value is required for basis {basis!r}")


def _threshold_values(node: Any) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        typed = cast(dict[str, Any], node)
        if "value" in typed or "basis" in typed or "tune" in typed:
            if "value" not in typed or "basis" not in typed:
                raise ValueError("rule pack entries require both value and basis")
            _validate_basis(str(typed["basis"]), typed["value"], typed.get("tune"))
            yield typed
            return
        for child in typed.values():
            yield from _threshold_values(child)
    elif isinstance(node, list):
        for child in cast(list[Any], node):
            yield from _threshold_values(child)


def load_rulepack(path: str | Path) -> dict[str, Any]:
    """Load and validate the schedule_risk rule pack YAML."""
    document = _load_yaml(path)
    if not isinstance(document, dict):
        raise ValueError("rule pack must be a YAML mapping")
    typed = cast(dict[str, Any], document)
    if not typed.get("version"):
        raise ValueError("rule pack requires a version")
    entries = list(_threshold_values(typed))
    if not entries:
        raise ValueError("rule pack requires at least one basis-annotated threshold")
    return typed


def load_dcma_config(path: str | Path) -> DcmaCatalogConfig:
    """Load and validate DCMA-01..14 and PC-01..08 thresholds."""
    cfg = DcmaCatalogConfig.model_validate(_load_yaml(path))
    for entry in [*cfg.dcma.values(), *cfg.pc.values()]:
        if not entry.basis.strip():
            raise ValueError(f"check {entry.name!r} requires a basis")
        if entry.basis == "no_public_default" and entry.tune != "on dev":
            raise ValueError(f"check {entry.name!r} with no_public_default requires tune: on dev")
    return cfg


def load_mitigation_table(path: str | Path) -> MitigationTableConfig:
    """Load and validate mitigation option metadata."""
    cfg = MitigationTableConfig.model_validate(_load_yaml(path))
    for code, entry in cfg.options.items():
        if not entry.basis.strip():
            raise ValueError(f"mitigation {code!r} requires a basis")
    return cfg


def load_clock_anchors(path: str | Path) -> ClockAnchorsConfig:
    """Load and validate milestone clock anchor mappings."""
    cfg = ClockAnchorsConfig.model_validate(_load_yaml(path))
    for event, entry in cfg.anchors.items():
        if not entry.basis.strip():
            raise ValueError(f"clock anchor {event!r} requires a basis")
    return cfg


def rulepack_value(
    rulepack: Mapping[str, Any],
    *path: str,
    default: Any = None,
) -> Any:
    """Safely read a nested `{value, basis}` or scalar entry from a rulepack mapping."""
    node: Any = rulepack
    for key in path:
        if not isinstance(node, Mapping):
            return default
        typed_map = cast(Mapping[str, Any], node)
        node = typed_map.get(key)
    if isinstance(node, Mapping):
        typed_entry = cast(Mapping[str, Any], node)
        if "value" in typed_entry:
            return typed_entry["value"]
        return typed_entry
    return default if node is None else node
