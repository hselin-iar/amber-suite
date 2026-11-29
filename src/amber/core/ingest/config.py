"""Ingest configuration loader (config/ingest.yaml; DOC3-overall §3.3).

Every entry is `{value, basis}`. A bare value, a missing or empty `basis`, or an unexpected key
fails the loader, including in sections IngestConfig does not read (e.g. `verifier`), so the
basis rule holds for the whole file.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, cast

import yaml

__all__ = [
    "DEFAULT_CONFIG_PATH",
    "IngestConfig",
    "IngestConfigError",
    "load_ingest_config",
    "load_ingest_values",
]

DEFAULT_CONFIG_PATH: Final = Path(__file__).resolve().parents[4] / "config" / "ingest.yaml"


class IngestConfigError(ValueError):
    """config/ingest.yaml is malformed: a value without basis, a wrong type or a missing key."""


@dataclass(frozen=True)
class IngestConfig:
    min_text_chars: int
    max_garbled_ratio: float
    docling_enabled: bool
    vlm_enabled: bool
    ocr_dpi: int
    ocr_min_confidence: float
    ui_dpi: int
    tiny_font_pt: float
    white_tolerance: float
    line_tolerance_pt: float
    column_gap_pt: float
    borderless_min_rows: int
    borderless_min_cols: int
    band_max_line_spacing: float
    stitch_x_tolerance_pt: float
    price_doc_types: tuple[str, ...]


# (section, key) -> (IngestConfig field, expected kind)
_FIELDS: Final = {
    ("router", "min_text_chars"): ("min_text_chars", "int"),
    ("router", "max_garbled_ratio"): ("max_garbled_ratio", "float"),
    ("router", "docling_enabled"): ("docling_enabled", "bool"),
    ("router", "vlm_enabled"): ("vlm_enabled", "bool"),
    ("ocr", "dpi"): ("ocr_dpi", "int"),
    ("ocr", "min_confidence"): ("ocr_min_confidence", "float"),
    ("render", "ui_dpi"): ("ui_dpi", "int"),
    ("hidden", "tiny_font_pt"): ("tiny_font_pt", "float"),
    ("hidden", "white_tolerance"): ("white_tolerance", "float"),
    ("layout", "line_tolerance_pt"): ("line_tolerance_pt", "float"),
    ("layout", "column_gap_pt"): ("column_gap_pt", "float"),
    ("layout", "borderless_min_rows"): ("borderless_min_rows", "int"),
    ("layout", "borderless_min_cols"): ("borderless_min_cols", "int"),
    ("layout", "band_max_line_spacing"): ("band_max_line_spacing", "float"),
    ("stitch", "x_align_tolerance_pt"): ("stitch_x_tolerance_pt", "float"),
    ("price_tagging", "doc_types"): ("price_doc_types", "str_list"),
}
_INGEST_SECTIONS: Final = frozenset(section for section, _ in _FIELDS)


def load_ingest_values(path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Validated raw values `{section: {key: value}}` with each `basis` checked and stripped.

    Sections IngestConfig does not use (e.g. `verifier`) are returned too, for their readers.
    """
    source = path or DEFAULT_CONFIG_PATH
    loaded: object = yaml.safe_load(source.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise IngestConfigError(f"{source}: top level must be a mapping of sections")
    values: dict[str, dict[str, Any]] = {}
    for section, entries in cast("dict[object, object]", loaded).items():
        if not isinstance(section, str) or not isinstance(entries, dict):
            raise IngestConfigError(f"{source}: section {section!r} must be a mapping")
        values[section] = {}
        for key, entry in cast("dict[object, object]", entries).items():
            values[section][str(key)] = _value_with_basis(source, f"{section}.{key}", entry)
    return values


def _value_with_basis(source: Path, name: str, entry: object) -> Any:
    if not isinstance(entry, dict):
        raise IngestConfigError(f"{source}: {name} has no basis (write {{value, basis}})")
    mapping = cast("dict[object, object]", entry)
    if set(mapping) != {"value", "basis"}:
        raise IngestConfigError(f"{source}: {name} must have exactly the keys value and basis")
    basis = mapping["basis"]
    if not isinstance(basis, str) or not basis.strip():
        raise IngestConfigError(f"{source}: {name} has an empty basis")
    return mapping["value"]


def load_ingest_config(path: Path | None = None) -> IngestConfig:
    source = path or DEFAULT_CONFIG_PATH
    values = load_ingest_values(path)
    for section in _INGEST_SECTIONS:
        known = {key for sec, key in _FIELDS if sec == section}
        unknown = set(values.get(section, {})) - known
        if unknown:
            raise IngestConfigError(f"{source}: unknown keys in {section}: {sorted(unknown)}")
    kwargs: dict[str, Any] = {}
    for (section, key), (field_name, kind) in _FIELDS.items():
        if key not in values.get(section, {}):
            raise IngestConfigError(f"{source}: missing {section}.{key}")
        kwargs[field_name] = _typed(source, f"{section}.{key}", values[section][key], kind)
    return IngestConfig(**kwargs)


def _typed(source: Path, name: str, value: object, kind: str) -> object:
    if kind == "bool" and isinstance(value, bool):
        return value
    if kind == "int" and isinstance(value, int) and not isinstance(value, bool):
        return value
    if kind == "float" and isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    if kind == "str_list" and isinstance(value, list):
        items = cast("list[object]", value)
        if all(isinstance(item, str) for item in items):
            return tuple(cast("list[str]", items))
    raise IngestConfigError(f"{source}: {name} must be {kind}, got {value!r}")
