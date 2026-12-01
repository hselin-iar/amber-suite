"""`config/models.yaml`: role alias -> model entry per profile, capability blocks, cost rows.

`ModelEntry` restates DOC3-private_deployment §P.2.1 (its validators included) plus the optional
`family` of CR-DOC3-reviewer_challenger-01 and the `basis` every config value carries
(config/AGENTS.md). A12 moves the shared type to `core/contract/tasks/deployment.py`; until then
the gateway is its only reader. The profile, never the code, picks LOCAL vs CLOUD (§3.7 inv. 1).
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal, Self, cast

import yaml
from pydantic import Field, model_validator

from amber.core.contract.base import StrictModel
from amber.core.contract.registries import RoleAlias
from amber.core.llm.capabilities import Capabilities

__all__ = ["PLACEHOLDER_BASIS", "CostRow", "Location", "ModelEntry", "ModelsFile", "load_models"]

Location = Literal["LOCAL", "CLOUD"]
Sha256 = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]

PLACEHOLDER_BASIS = "no_public_default"
"""A `basis` starting with this marks an unsigned placeholder; the gateway never calls it."""


class ModelEntry(StrictModel):
    """DOC2 §S.6 / DOC3-private_deployment §P.2.1, + `family` (CR-01) and `basis`."""

    alias: RoleAlias
    location: Location
    provider: str = Field(pattern=r"^(byok:[a-z0-9_]{1,32}|llamacpp|ollama|minicheck)$")
    base_url: str
    """BYOK: must match an AllowEntry; LOCAL: http://llm:8080/v1 | http://checker:8081."""
    api_key_env: str | None = None
    """Name of an env var holding the key; never a key (BYOK only)."""
    model_id: str
    family: str | None = None
    """CR-DOC3-reviewer_challenger-01; None = family unknown (the reviewer treats it as same)."""
    file_name: str | None = None
    weights_sha256: Sha256 | None = None
    quant: str | None = None
    ctx_tokens: int = Field(ge=512)
    server_version: str | None = None
    chat_format: str | None = None
    source_repo: str | None = None
    source_revision: str | None = None
    licence: str
    decision_ref: str
    basis: str = Field(min_length=1)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.location == "LOCAL":
            if self.weights_sha256 is None:
                raise ValueError("LOCAL entries need weights_sha256 (PD-14)")
            if self.api_key_env is not None:
                raise ValueError("LOCAL entries carry no api_key_env")
        else:
            if self.api_key_env is None:
                raise ValueError("CLOUD entries need api_key_env (BYOK)")
            if self.weights_sha256 is not None:
                raise ValueError("CLOUD entries carry no weights_sha256")
        return self

    @property
    def placeholder(self) -> bool:
        return self.basis.startswith(PLACEHOLDER_BASIS)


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
