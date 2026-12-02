"""`ReviewerConfig`: the rule pack plus the config/reviewer files, frozen and hashed (§P.1, §P.5).

Every rule-pack leaf is `{value, basis}` (a missing basis fails the load). Every config/reviewer
file needs a top-level `version` and `basis`. Each file's sha256 is kept so the envelope lists it
as a `config` dependency (R3), and the rubric hash is the rubric's recorded `sha256`.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import yaml
from pydantic import ConfigDict, Field

from amber.core.contract.base import Severity, SpecialistId, StrictModel
from amber.core.contract.envelope import DependsOn
from amber.core.specialist import RulePackView
from amber.specialists.reviewer import ids
from amber.specialists.reviewer.consistency.registry import ConsistencyRegistry
from amber.specialists.reviewer.domain.atomize import AtomizeTemplates
from amber.specialists.reviewer.domain.check_kinds import CheckKindDefaults
from amber.specialists.reviewer.domain.heterogeneity import Band
from amber.specialists.reviewer.rubric import Rubric

__all__ = [
    "CONFIG_ROOT",
    "InjectionPattern",
    "InjectionPatterns",
    "ReadFields",
    "ReviewerConfig",
    "TypeFields",
    "load_config_file",
    "load_rulepack_settings",
]

CONFIG_ROOT = Path(__file__).resolve().parents[4] / "config"
RULEPACK_PATH = "rulepacks/reviewer.yaml"


class _Frozen(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TypeFields(_Frozen):
    payload: list[str] = Field(default_factory=lambda: list[str]())
    values: list[str] = Field(default_factory=lambda: list[str]())


class ProducerFields(_Frozen):
    prefix: str
    types: dict[str, TypeFields]


class ReadFields(_Frozen):
    version: str
    basis: str = Field(min_length=1)
    specialists: dict[SpecialistId, ProducerFields]


class InjectionPattern(_Frozen):
    id: str
    regex: str
    targets_reviewer: bool


class InjectionPatterns(_Frozen):
    version: str
    basis: str = Field(min_length=1)
    patterns: list[InjectionPattern] = Field(min_length=1)


def _read_yaml(raw: bytes, name: str) -> dict[str, Any]:
    data: Any = yaml.safe_load(raw)
    if not isinstance(data, dict):
        raise ValueError(f"{name}: expected a mapping")
    return {str(k): v for k, v in cast("dict[Any, Any]", data).items()}


def load_rulepack_settings(path: Path) -> tuple[str, dict[str, Any], str]:
    """(version, {key: value}, sha256). A leaf without a non-empty `basis` fails."""
    raw = path.read_bytes()
    data = _read_yaml(raw, path.name)
    version = data.get("version")
    if not version:
        raise ValueError(f"{path.name}: a rule pack needs a version")
    settings: Any = data.get("settings")
    if not isinstance(settings, dict):
        raise ValueError(f"{path.name}: settings must be a mapping")
    values: dict[str, Any] = {}
    for key, leaf in cast("dict[Any, Any]", settings).items():
        if not isinstance(leaf, dict):
            raise ValueError(f"{path.name}: {key} needs {{value, basis}}")
        entry = cast("dict[str, Any]", leaf)
        basis = entry.get("basis")
        if not isinstance(basis, str) or not basis.strip() or "value" not in entry:
            raise ValueError(f"{path.name}: {key} needs {{value, basis}}")
        values[str(key)] = entry["value"]
    return str(version), values, hashlib.sha256(raw).hexdigest()


def load_config_file(root: Path, rel: str) -> tuple[dict[str, Any], bytes]:
    """A config/reviewer file; `version` and a non-empty `basis` are required."""
    raw = (root / rel).read_bytes()
    data = _read_yaml(raw, rel)
    basis = data.get("basis")
    if not data.get("version") or not isinstance(basis, str) or not basis.strip():
        raise ValueError(f"{rel}: needs a version and a basis")
    return data, raw


@dataclass(frozen=True)
class ReviewerConfig:
    rulepack_version: str
    rulepack_hash: str
    settings: Mapping[str, Any]
    rubric: Rubric
    registry: ConsistencyRegistry
    check_kind_defaults: CheckKindDefaults
    atomize_templates: AtomizeTemplates
    injection_patterns: InjectionPatterns
    read_fields: ReadFields
    file_hashes: Mapping[str, str]
    """config-relative path -> sha256 of the bytes (R3 `config` dependencies)."""

    @classmethod
    def load(cls, root: Path = CONFIG_ROOT) -> ReviewerConfig:
        version, values, digest = load_rulepack_settings(root / RULEPACK_PATH)
        return cls._build(root, version, values, digest)

    @classmethod
    def from_views(cls, rulepack: RulePackView, root: Path = CONFIG_ROOT) -> ReviewerConfig:
        """From `ctx.rulepack` (core already refused a leaf without a basis). Loaded once per
        (rule pack version and hash, config file hashes), §P.3.2: an edited file reloads."""
        values = dict(rulepack.values)
        rels = (
            f"{ids.RUBRIC_DIR}/{values['rubric.current']}.yaml",
            ids.CONSISTENCY_REGISTRY_PATH,
            ids.CHECK_KIND_DEFAULTS_PATH,
            ids.ATOMIZE_TEMPLATES_PATH,
            ids.INJECTION_PATTERNS_PATH,
            ids.READ_FIELDS_PATH,
        )
        key = (
            str(root),
            rulepack.version,
            rulepack.hash,
            tuple(hashlib.sha256((root / rel).read_bytes()).hexdigest() for rel in rels),
        )
        cached = _LOADED.get(key)
        if cached is None:
            cached = _LOADED[key] = cls._build(root, rulepack.version, values, rulepack.hash)
        return cached

    @classmethod
    def _build(
        cls, root: Path, version: str, values: dict[str, Any], digest: str
    ) -> ReviewerConfig:
        hashes: dict[str, str] = {RULEPACK_PATH: digest}

        def load(rel: str) -> dict[str, Any]:
            data, raw = load_config_file(root, rel)
            hashes[rel] = hashlib.sha256(raw).hexdigest()
            return data

        rubric_rel = f"{ids.RUBRIC_DIR}/{values['rubric.current']}.yaml"
        rubric_data, rubric_raw = load_config_file(root, rubric_rel)
        hashes[rubric_rel] = hashlib.sha256(rubric_raw).hexdigest()
        rubric = Rubric.from_bytes(rubric_raw, rubric_data)
        if rubric.version != values["rubric.current"]:
            raise ValueError(f"{rubric_rel}: version {rubric.version} != rubric.current")
        return cls(
            rulepack_version=version,
            rulepack_hash=digest,
            settings=dict(values),
            rubric=rubric,
            registry=ConsistencyRegistry.from_mapping(load(ids.CONSISTENCY_REGISTRY_PATH)),
            check_kind_defaults=CheckKindDefaults.from_mapping(load(ids.CHECK_KIND_DEFAULTS_PATH)),
            atomize_templates=AtomizeTemplates.from_mapping(load(ids.ATOMIZE_TEMPLATES_PATH)),
            injection_patterns=InjectionPatterns.model_validate(load(ids.INJECTION_PATTERNS_PATH)),
            read_fields=ReadFields.model_validate(load(ids.READ_FIELDS_PATH)),
            file_hashes=hashes,
        )

    # --- typed settings -------------------------------------------------------------------------

    def decimal(self, key: str) -> Decimal:
        return Decimal(str(self.settings[key]))

    @property
    def name_bands(self) -> tuple[Decimal, Decimal]:
        """(strong, possible) for the `name` normaliser."""
        return self.decimal("name.strong"), self.decimal("name.possible")

    @property
    def cap_band(self) -> Band:
        """RC-10: the highest band a same-family reviewer may give (`heterogeneity.cap_band`)."""
        value = self.settings["heterogeneity.cap_band"]
        if value not in ("low", "medium", "high"):
            raise ValueError(f"heterogeneity.cap_band must be low|medium|high, got {value!r}")
        return value

    @property
    def severity_map(self) -> Mapping[str, Mapping[Severity, Severity]]:
        return cast("Mapping[str, Mapping[Severity, Severity]]", self.settings["severity.map"])

    def config_deps(self) -> list[DependsOn]:
        """One `config` DependsOn per file (ref_id = config path, content_hash = file hash)."""
        return [
            DependsOn(
                ref_id=f"config/{rel}",
                kind="config",
                version=self.rubric.version if rel.startswith(ids.RUBRIC_DIR) else None,
                content_hash=digest,
            )
            for rel, digest in sorted(self.file_hashes.items())
        ]


_LOADED: dict[tuple[str, str, str, tuple[str, ...]], ReviewerConfig] = {}
"""`from_views` cache; keys carry every input hash, so a stale entry is never returned."""
