"""Load product evidence policy, typed profiles, and hashed configuration."""

from hashlib import sha256
from pathlib import Path
from typing import cast

import yaml
from pydantic import Field

from amber.core.contract import StrictModel
from amber.core.contract.shared_types import EquipmentClass

from .domain.unit_table import UnitTable
from .domain.unit_table import load as load_units


class Setting(StrictModel):
    value: object
    basis: str = Field(min_length=1, pattern=r"\S")


class RulePack(StrictModel):
    version: str
    settings: dict[str, Setting]


class Profile(StrictModel):
    equipment_class: EquipmentClass
    must_match: list[str]
    condition_keys: list[str]
    basis: str = Field(min_length=1)
    source: str


class Vocab(StrictModel):
    class_terms: dict[EquipmentClass, str]
    features: list[str]


class SafetyCritical(StrictModel):
    categories: list[str]
    basis: str = Field(min_length=1)


class PdConfig(StrictModel):
    rules: RulePack
    units: UnitTable
    profiles: dict[EquipmentClass, Profile]
    vocab: Vocab
    safety_critical: SafetyCritical
    config_hash: str


def load_config(root: Path) -> PdConfig:
    folder = root / "product_discovery"
    rule_path = root / "rulepacks/product_discovery.yaml"
    unit_path = folder / "unit_table.yaml"
    vocab_path = folder / "vocab.yaml"
    safety_path = folder / "safety_critical.yaml"
    profile_paths = sorted((folder / "profiles").glob("*.yaml"))

    def read(path: Path) -> object:
        return cast(object, yaml.safe_load(path.read_bytes()))  # pyright: ignore[reportUnknownMemberType]

    profiles = [Profile.model_validate(read(path)) for path in profile_paths]
    if any(
        path.stem != row.equipment_class for path, row in zip(profile_paths, profiles, strict=True)
    ):
        raise ValueError("Profile filename must match its equipment class")
    paths = [rule_path, unit_path, vocab_path, safety_path, *profile_paths]
    return PdConfig(
        rules=RulePack.model_validate(read(rule_path)),
        units=load_units(unit_path),
        profiles={row.equipment_class: row for row in profiles},
        vocab=Vocab.model_validate(read(vocab_path)),
        safety_critical=SafetyCritical.model_validate(read(safety_path)),
        config_hash=sha256(
            b"".join(sha256(path.read_bytes()).digest() for path in paths)
        ).hexdigest(),
    )
