"""Load pre-qualification policy and rule settings with explicit provenance."""

import re
from collections.abc import Mapping
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from typing import cast

import yaml
from pydantic import Field

from amber.core.contract import StrictModel

type OverrideValue = Decimal | int | str | bool


class Setting(StrictModel):
    value: object = Field(...)
    basis: str = Field(min_length=1, pattern=r"\S")


class RulePackFile(StrictModel):
    version: str
    settings: dict[str, Setting]


class PolicyFile(StrictModel):
    profile_id: str
    settings: dict[str, Setting]


class PrequalConfig(StrictModel):
    version: str
    config_hash: str
    file_hashes: dict[str, str]
    rule_pack: dict[str, Setting]
    profile_id: str
    profile: dict[str, Setting]


def load_config(root: Path, profile_id: str) -> PrequalConfig:
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", profile_id):
        raise ValueError("Invalid pre-qualification profile ID")
    names = ("rulepacks/prequal.yaml", f"prequal/policy_profiles/{profile_id}.yaml")
    files = [(root / name).read_bytes() for name in names]
    hashes = {name: sha256(raw).hexdigest() for name, raw in zip(names, files, strict=True)}
    data = [
        cast(object, yaml.safe_load(raw))  # pyright: ignore[reportUnknownMemberType]
        for raw in files
    ]
    rulepack = RulePackFile.model_validate(data[0])
    policy = PolicyFile.model_validate(data[1])
    if policy.profile_id != profile_id:
        raise ValueError("Policy profile ID does not match its filename")
    digest = sha256(b"".join(bytes.fromhex(hashes[name]) for name in names)).hexdigest()
    return PrequalConfig(
        version=rulepack.version,
        config_hash=digest,
        file_hashes=hashes,
        rule_pack=rulepack.settings,
        profile_id=policy.profile_id,
        profile=policy.settings,
    )


def validate_overrides(
    profile: Mapping[str, Setting],
    overrides: Mapping[str, OverrideValue] | None,
) -> dict[str, OverrideValue]:
    result = dict(overrides or {})
    unknown = sorted(result.keys() - profile.keys())
    if unknown:
        raise ValueError(f"Unknown policy override keys: {', '.join(unknown)}")
    return result
