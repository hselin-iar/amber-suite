"""`config/models.yaml`: role alias -> model entry per profile, capability blocks, cost rows.

`ModelEntry` (DOC3-private_deployment §P.2.3, its validators included, plus the optional `family`
of CR-DOC3-reviewer_challenger-01 and the `basis` every config value carries, config/AGENTS.md)
lives in `core/contract/tasks/deployment.py` and is re-exported here with `Location` and
`PLACEHOLDER_BASIS`. The profile, never the code, picks LOCAL vs CLOUD (§3.7 inv. 1).
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, Self, cast

import yaml
from pydantic import Field, model_validator

from amber.core.contract.base import StrictModel
from amber.core.contract.registries import RoleAlias
from amber.core.contract.tasks.deployment import PLACEHOLDER_BASIS, Location, ModelEntry
from amber.core.contract.tasks.deployment import Sha256 as Sha256
from amber.core.llm.capabilities import Capabilities

__all__ = ["PLACEHOLDER_BASIS", "CostRow", "Location", "ModelEntry", "ModelsFile", "load_models"]


class CostRow(StrictModel):
    """Token -> cost for one model id (`cost.py`), per million tokens."""

    model_id: str
    currency: Literal["USD"]
    input_per_mtok: Decimal = Field(ge=0)
    output_per_mtok: Decimal = Field(ge=0)
    basis: str = Field(min_length=1)


class ModelsFile(StrictModel):
    version: Literal[1]
    capabilities: dict[str, Capabilities]
    """Keyed by `ModelEntry.provider`."""
    costs: list[CostRow] = Field(default_factory=list[CostRow])
    profiles: dict[str, dict[RoleAlias, ModelEntry]]

    @model_validator(mode="before")
    @classmethod
    def _alias_from_key(cls, data: Any) -> Any:
        """YAML keys each entry by its alias; the entry itself need not repeat it."""
        if not isinstance(data, dict):
            return data
        raw = cast(dict[str, Any], data)
        profiles = raw.get("profiles")
        if not isinstance(profiles, dict):
            return raw
        filled: dict[str, Any] = {}
        for pid, entries in cast(dict[str, Any], profiles).items():
            if isinstance(entries, dict):
                entries = {
                    alias: ({"alias": alias} | cast(dict[str, Any], e))
                    if isinstance(e, dict)
                    else e
                    for alias, e in cast(dict[str, Any], entries).items()
                }
            filled[pid] = entries
        return raw | {"profiles": filled}

    @model_validator(mode="after")
    def _references(self) -> Self:
        for pid, entries in self.profiles.items():
            for alias, entry in entries.items():
                if entry.alias != alias:
                    raise ValueError(f"profiles.{pid}.{alias}: entry alias is {entry.alias}")
                if entry.provider not in self.capabilities:
                    raise ValueError(
                        f"profiles.{pid}.{alias}: provider {entry.provider} "
                        "has no capabilities block"
                    )
        ids = [row.model_id for row in self.costs]
        if len(ids) != len(set(ids)):
            raise ValueError("costs: one row per model_id")
        return self


def load_models(path: Path) -> ModelsFile:
    """Load and validate `config/models.yaml`; a value without a `basis` fails here."""
    return ModelsFile.model_validate(yaml.safe_load(path.read_text()))
