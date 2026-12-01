"""Bid leveling config loaders and basis validators (DOC3 §P.3.3, §P.13 row 2)."""

from __future__ import annotations

import hashlib
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import yaml
from pydantic import Field

from amber.core.contract import EquipmentClass, StrictModel
from amber.core.contract.tasks.bid_leveling import (
    BlFindingType,
    TaxonomyCode,
    TaxonomyFamily,
    Treatment,
)

__all__ = [
    "BasketWeight",
    "BlConfig",
    "ClarifyTemplateEntry",
    "ClassDefaultEntry",
    "IndexAliasEntry",
    "SynonymEntry",
    "TaxonomyEntry",
    "config_hash",
    "default_config_root",
    "load_bl_config",
]


def default_config_root() -> Path:
    """Return `<repo>/config` relative to this module."""
    return Path(__file__).resolve().parents[4] / "config"


class TaxonomyEntry(StrictModel):
    family: TaxonomyFamily
    default_treatment: Treatment
    finding_type: BlFindingType
    label: str
    basis: str


class SynonymEntry(StrictModel):
    phrases: tuple[str, ...]
    basis: str


class IndexAliasEntry(StrictModel):
    series_id: str
    proxy: bool
    basis: str


class BasketWeight(StrictModel):
    series_id: str
    weight: Decimal
    basis: str
    tune: str | None = None


class ClassDefaultEntry(StrictModel):
    default_series_id: str
    proxy: bool
    basket: tuple[BasketWeight, ...] = Field(min_length=1)
    basis: str
    tune: str | None = None


class ClarifyTemplateEntry(StrictModel):
    template_id: str
    text: str
    basis: str


class BlConfig(StrictModel):
    version: str
    config_hash: str
    arith_tol_pct: Decimal
    arith_tol_abs: Decimal
    bl4_categories: tuple[str, ...]
    ps_wb_abs_pct: Decimal
    ps_wb_rel_sd: Decimal
    ps_wb_rel_min_n: int
    ps_line_low_ratio: Decimal
    ps_line_high_ratio: Decimal
    ps_min_n: int
    agreement_min: Decimal
    bl20_agreement: Decimal
    sep_pct: Decimal
    sep_abs_amount: Decimal
    second_approver_limit: Decimal | None
    validity_warn_days: int
    g_trend_window_months: int
    g_stress_window_months: int
    cg2_name_partial_ratio: int
    plug_bands: dict[str, tuple[Decimal, Decimal]]
    forbidden_action_keys: tuple[str, ...]
    cg2_ranking_words: tuple[str, ...]
    cg2_forbidden_commitment_words: tuple[str, ...]
    injection_patterns: tuple[str, ...]
    synonyms_version: str
    aliases_version: str
    clarify_version: str
    taxonomy: dict[TaxonomyCode, TaxonomyEntry]
    synonyms: dict[str, SynonymEntry]
    index_aliases: dict[str, IndexAliasEntry]
    class_defaults: dict[EquipmentClass, ClassDefaultEntry]
    clarify_templates: dict[str, ClarifyTemplateEntry]
    placeholder_keys: tuple[str, ...]
    mapping_token_set_min: int = 80
    parallel_bidders: int = 3
    per_unit_tool_cap: int = 12


def config_hash(*paths: str | Path) -> str:
    """Compute SHA-256 hex digest over sorted-order configuration file bytes."""
    h = hashlib.sha256()
    for p in paths:
        path = Path(p)
        h.update(path.name.encode("utf-8"))
        h.update(b"\0")
        h.update(path.read_bytes())
        h.update(b"\0")
    return "sha256:" + h.hexdigest()


def _load_yaml(path: Path) -> Any:
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError(f"config YAML must be a mapping: {path}")
    return cast(dict[str, Any], loaded)


def _require_entry(
    mapping: dict[str, Any],
    key: str,
    placeholders: list[str],
    prefix: str = "",
) -> Any:
    if key not in mapping or not isinstance(mapping[key], dict):
        raise ValueError(f"config key {prefix}{key!r} must be a {{value, basis}} mapping")
    entry = cast(dict[str, Any], mapping[key])
    basis = entry.get("basis")
    if not isinstance(basis, str) or not basis.strip():
        raise ValueError(f"config key {prefix}{key!r} is missing a non-empty basis")
    if "value" not in entry:
        raise ValueError(f"config key {prefix}{key!r} is missing 'value'")
    if basis == "no_public_default":
        if entry.get("tune") != "on dev":
            raise ValueError(f"no_public_default key {prefix}{key!r} requires tune: on dev")
        placeholders.append(f"{prefix}{key}")
    elif entry["value"] is None:
        raise ValueError(f"config key {prefix}{key!r} cannot be null with public basis {basis!r}")
    return entry["value"]


def load_bl_config(config_dir: str | Path) -> BlConfig:
    """Load and basis-validate all bid_leveling config files (rulepack + 5 domain YAMLs)."""
    root = Path(config_dir)
    rp_path = root / "rulepacks" / "bid_leveling.yaml"
    tax_path = root / "bid_leveling" / "taxonomy.yaml"
    syn_path = root / "bid_leveling" / "synonyms.yaml"
    alias_path = root / "bid_leveling" / "index_aliases.yaml"
    cls_path = root / "bid_leveling" / "class_defaults.yaml"
    tpl_path = root / "bid_leveling" / "clarify_templates.yaml"

    rp = _load_yaml(rp_path)
    if not rp.get("version"):
        raise ValueError("rulepack requires a version")

    placeholders: list[str] = []
    bands_raw = rp.get("plug_bands")
    if not isinstance(bands_raw, dict):
        raise ValueError("plug_bands mapping is required with basis")
    bands_dict = cast(dict[str, Any], bands_raw)
    plug_bands: dict[str, tuple[Decimal, Decimal]] = {}
    for cls_key in ("class_1", "class_2", "class_3", "class_4", "class_5"):
        pair = _require_entry(bands_dict, cls_key, placeholders, prefix="plug_bands.")
        plug_bands[cls_key] = (Decimal(str(pair[0])), Decimal(str(pair[1])))
    unk_target = str(_require_entry(bands_dict, "unknown", placeholders, prefix="plug_bands."))
    if unk_target not in plug_bands:
        raise ValueError(f"plug_bands.unknown target {unk_target!r} not in plug_bands")
    plug_bands["unknown"] = plug_bands[unk_target]

    tax_raw = _load_yaml(tax_path)
    syn_raw = _load_yaml(syn_path)
    alias_raw = _load_yaml(alias_path)
    cls_raw = _load_yaml(cls_path)
    tpl_raw = _load_yaml(tpl_path)

    taxonomy: dict[TaxonomyCode, TaxonomyEntry] = {
        cast(TaxonomyCode, code): TaxonomyEntry.model_validate(entry)
        for code, entry in cast(dict[str, Any], tax_raw.get("codes", {})).items()
    }
    if any(not v.basis.strip() for v in taxonomy.values()):
        raise ValueError("every taxonomy entry requires a basis")

    synonyms = {
        str(k): SynonymEntry.model_validate(v)
        for k, v in cast(dict[str, Any], syn_raw.get("terms", {})).items()
    }
    if any(not v.basis.strip() for v in synonyms.values()):
        raise ValueError("every synonym entry requires a basis")

    aliases = {
        str(k): IndexAliasEntry.model_validate(v)
        for k, v in cast(dict[str, Any], alias_raw.get("aliases", {})).items()
    }
    if any(not v.basis.strip() for v in aliases.values()):
        raise ValueError("every alias entry requires a basis")

    class_defaults: dict[EquipmentClass, ClassDefaultEntry] = {}
    for eq_cls, entry in cast(dict[str, Any], cls_raw.get("classes", {})).items():
        parsed_cls = ClassDefaultEntry.model_validate(entry)
        if not parsed_cls.basis.strip() or any(not w.basis.strip() for w in parsed_cls.basket):
            raise ValueError(f"class_defaults.{eq_cls} requires non-empty basis")
        if sum(w.weight for w in parsed_cls.basket) != Decimal("1.0"):
            raise ValueError(f"class_defaults.{eq_cls} basket weights must sum to 1.0")
        if parsed_cls.basis == "no_public_default":
            placeholders.append(f"class_defaults.{eq_cls}")
        class_defaults[cast(EquipmentClass, eq_cls)] = parsed_cls

    clarify_templates = {
        str(k): ClarifyTemplateEntry.model_validate(v)
        for k, v in cast(dict[str, Any], tpl_raw.get("templates", {})).items()
    }
    if any(not v.basis.strip() for v in clarify_templates.values()):
        raise ValueError("every clarify template requires a basis")

    raw_limit = _require_entry(rp, "second_approver_limit", placeholders)
    return BlConfig(
        version=str(rp["version"]),
        config_hash=config_hash(rp_path, tax_path, syn_path, alias_path, cls_path, tpl_path),
        arith_tol_pct=Decimal(str(_require_entry(rp, "arith_tol_pct", placeholders))),
        arith_tol_abs=Decimal(str(_require_entry(rp, "arith_tol_abs", placeholders))),
        bl4_categories=tuple(str(x) for x in _require_entry(rp, "bl4_categories", placeholders)),
        ps_wb_abs_pct=Decimal(str(_require_entry(rp, "ps_wb_abs_pct", placeholders))),
        ps_wb_rel_sd=Decimal(str(_require_entry(rp, "ps_wb_rel_sd", placeholders))),
        ps_wb_rel_min_n=int(_require_entry(rp, "ps_wb_rel_min_n", placeholders)),
        ps_line_low_ratio=Decimal(str(_require_entry(rp, "ps_line_low_ratio", placeholders))),
        ps_line_high_ratio=Decimal(str(_require_entry(rp, "ps_line_high_ratio", placeholders))),
        ps_min_n=int(_require_entry(rp, "ps_min_n", placeholders)),
        agreement_min=Decimal(str(_require_entry(rp, "agreement_min", placeholders))),
        bl20_agreement=Decimal(str(_require_entry(rp, "bl20_agreement", placeholders))),
        sep_pct=Decimal(str(_require_entry(rp, "sep_pct", placeholders))),
        sep_abs_amount=Decimal(str(_require_entry(rp, "sep_abs_amount", placeholders))),
        second_approver_limit=Decimal(str(raw_limit)) if raw_limit is not None else None,
        validity_warn_days=int(_require_entry(rp, "validity_warn_days", placeholders)),
        g_trend_window_months=int(_require_entry(rp, "g_trend_window_months", placeholders)),
        g_stress_window_months=int(_require_entry(rp, "g_stress_window_months", placeholders)),
        cg2_name_partial_ratio=int(_require_entry(rp, "cg2_name_partial_ratio", placeholders)),
        plug_bands=plug_bands,
        forbidden_action_keys=tuple(
            str(x) for x in _require_entry(rp, "forbidden_action_keys", placeholders)
        ),
        cg2_ranking_words=tuple(
            str(x) for x in _require_entry(rp, "cg2_ranking_words", placeholders)
        ),
        cg2_forbidden_commitment_words=tuple(
            str(x) for x in _require_entry(rp, "cg2_forbidden_commitment_words", placeholders)
        ),
        injection_patterns=tuple(
            str(x) for x in _require_entry(rp, "injection_patterns", placeholders)
        ),
        synonyms_version=str(syn_raw["version"]),
        aliases_version=str(alias_raw["version"]),
        clarify_version=str(tpl_raw["version"]),
        taxonomy=taxonomy,
        synonyms=synonyms,
        index_aliases=aliases,
        class_defaults=class_defaults,
        clarify_templates=clarify_templates,
        placeholder_keys=tuple(sorted(set(placeholders))),
        mapping_token_set_min=int(_require_entry(rp, "mapping_token_set_min", placeholders)),
        parallel_bidders=int(_require_entry(rp, "parallel_bidders", placeholders)),
        per_unit_tool_cap=int(_require_entry(rp, "per_unit_tool_cap", placeholders)),
    )
