"""Lead-time rule pack, classification tables, and provenance hashes."""

from hashlib import sha256
from pathlib import Path
from typing import Literal, cast

import yaml
from pydantic import Field

from amber.core.contract import ClockStart, StrictModel
from amber.core.contract.tasks.deployment import ProfileView
from amber.core.contract.tasks.lead_time import EquipmentSubclass, PoolMethod

_RULES = "rulepacks/lead_time.yaml"
_CLOCKS = "lead_time/clock_phrases.yaml"
_BANDS = "lead_time/size_bands.yaml"
_STAGES = "lead_time/stage_defaults.yaml"
_POOL = "lead_time/pool_method.yaml"


class Setting(StrictModel):
    value: object = Field(...)
    basis: str = Field(min_length=1)


class ClockPhrase(StrictModel):
    pattern: str
    event: ClockStart
    basis: str = Field(min_length=1)


class ClockPhraseTable(StrictModel):
    start: tuple[ClockPhrase, ...]
    end: tuple[ClockPhrase, ...]


class SizeBand(StrictModel):
    label: str
    lower: float | None = None
    upper: float | None = None
    upper_inclusive: bool = True
    basis: str = Field(min_length=1)


# The units a size band may be written in: a typo in the config must not pass as a new unit.
BandUnit = Literal["kVA", "MVA", "kW", "MW", "ton_refrigeration", "A"]


class SizeBandSet(StrictModel):
    unit: BandUnit | None = None
    voltage: bool = False
    bands: tuple[SizeBand, ...] = ()


type SizeBandTable = dict[EquipmentSubclass, SizeBandSet]


class _BandsFile(StrictModel):
    subclasses: SizeBandTable


class PoolSelection(StrictModel):
    default: PoolMethod
    basis: str = Field(min_length=1)
    method_by_family: dict[str, PoolMethod]
    decided_at: str | None
    dev_split_hash: str | None
    sha256: str | None


class _RulePack(StrictModel):
    version: str
    settings: dict[str, Setting]


class _StagesFile(StrictModel):
    stages: dict[str, Setting]


class LeadTimeConfig(StrictModel):
    rule_pack_version: str
    config_hash: str
    file_hashes: dict[str, str]
    rule_pack: dict[str, Setting]
    clock_phrases: ClockPhraseTable
    size_bands: SizeBandTable
    stage_defaults: dict[str, Setting]
    pool_method: PoolSelection


def load_config(root: Path) -> LeadTimeConfig:
    names = (_RULES, _CLOCKS, _BANDS, _STAGES, _POOL)
    contents = {name: (root / name).read_bytes() for name in names}
    file_hashes = {name: sha256(contents[name]).hexdigest() for name in names}
    digest = sha256(b"".join(bytes.fromhex(file_hashes[name]) for name in names)).hexdigest()
    documents = {
        name: cast(object, yaml.safe_load(raw))  # pyright: ignore[reportUnknownMemberType]
        for name, raw in contents.items()
    }
    pack = _RulePack.model_validate(documents[_RULES])
    return LeadTimeConfig(
        rule_pack_version=f"{pack.version}+{digest[:8]}",
        config_hash=digest,
        file_hashes=file_hashes,
        rule_pack=pack.settings,
        clock_phrases=ClockPhraseTable.model_validate(documents[_CLOCKS]),
        size_bands=_BandsFile.model_validate(documents[_BANDS]).subclasses,
        stage_defaults=_StagesFile.model_validate(documents[_STAGES]).stages,
        pool_method=PoolSelection.model_validate(documents[_POOL]),
    )


def judgment_off(profile: ProfileView) -> frozenset[str]:
    """Prompts disabled in private mode per DOC3-lead_time_prediction §P.4."""
    if profile.kind == "private" or profile.location_policy == "LOCAL_ONLY":
        return frozenset({"J4", "J6", "J10"})
    return frozenset()
