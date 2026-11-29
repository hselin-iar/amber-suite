import hashlib
from pathlib import Path
from typing import Any

import yaml
from pydantic import Field

from amber.core.contract.tasks.compliance import StrictModel


class MustCheckEntry(StrictModel):
    parameter: str
    required: bool | None
    basis: str
    tune: str | None = None


class MustCheckConfig(StrictModel):
    version: str
    equipment_classes: dict[str, list[MustCheckEntry]]


class SafetyCategoryConfig(StrictModel):
    version: str
    categories: list[dict] = Field(default_factory=list)


def load_must_check(path: str | Path) -> MustCheckConfig:
    config = MustCheckConfig.model_validate(_load_yaml(path))
    for entries in config.equipment_classes.values():
        for entry in entries:
            _validate_basis(entry.basis, entry.required, entry.tune)
    return config


def load_safety_categories(path: str | Path) -> SafetyCategoryConfig:
    return SafetyCategoryConfig.model_validate(_load_yaml(path))


def load_rulepack(path: str | Path) -> dict[str, Any]:
    document = _load_yaml(path)
    if not isinstance(document, dict) or not document.get("version"):
        raise ValueError("rule pack requires a version")
    values = list(_threshold_values(document))
    if not values:
        raise ValueError("rule pack requires at least one basis-annotated value")
    return document


def content_hash(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _threshold_values(value: Any):
    if isinstance(value, dict):
        if "value" in value or "basis" in value or "tune" in value:
            if "value" not in value or "basis" not in value:
                raise ValueError("rule pack values require value and basis")
            _validate_basis(value["basis"], value["value"], value.get("tune"))
            yield value
            return
        for child in value.values():
            yield from _threshold_values(child)
    elif isinstance(value, list):
        for child in value:
            yield from _threshold_values(child)


def _validate_basis(basis: str, value: Any, tune: str | None) -> None:
    if not basis.strip():
        raise ValueError("basis must not be empty")
    if basis == "no_public_default":
        if value is not None or tune != "on dev":
            raise ValueError("no_public_default values must be null and marked tune: on dev")
    elif value is None:
        raise ValueError(f"value is required for basis {basis!r}")


def _load_yaml(path: str | Path) -> Any:
    parsed = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if parsed is None:
        raise ValueError(f"configuration file is empty: {path}")
    return parsed
