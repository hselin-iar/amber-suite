import hashlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import yaml
from pydantic import Field

from amber.core.contract import StrictModel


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
    categories: list[dict[str, Any]] = Field(default_factory=list[dict[str, Any]])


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
    if not isinstance(document, dict):
        raise ValueError("rule pack requires a version")
    typed_doc = cast(dict[str, Any], document)
    if not typed_doc.get("version"):
        raise ValueError("rule pack requires a version")
    values = list(_threshold_values(typed_doc))
    if not values:
        raise ValueError("rule pack requires at least one basis-annotated value")
    return typed_doc


def content_hash(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _threshold_values(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, dict):
        typed = cast(dict[str, Any], value)
        if "value" in typed or "basis" in typed or "tune" in typed:
            if "value" not in typed or "basis" not in typed:
                raise ValueError("rule pack values require value and basis")
            _validate_basis(str(typed["basis"]), typed["value"], typed.get("tune"))
            yield typed
            return
        for child in typed.values():
            yield from _threshold_values(child)
    elif isinstance(value, list):
        for child in cast(list[Any], value):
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
