"""Policy configuration models and loaders (DOC3-private_deployment §P.1, §P.3.1).

`config.py` is the only module in `amber.deployment` that parses policy YAML. Every model is
frozen with `extra="forbid"` (StrictModel). A value whose `basis` starts with
`no_public_default` is an unsigned placeholder (DOC4.md §4.5): code never treats it as signed.

The class-registry, scanner and redaction models are read by `classify.py`, `scan.py` and
`redact.py`; the profile, capability and rule-pack models by `profile.py` and `rules/`.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Self, cast

import yaml
from pydantic import ConfigDict, Field, ValidationInfo, model_validator

from amber.core.contract.base import SpecialistId, StrictModel
from amber.core.contract.ids import canonical_json
from amber.core.contract.tasks.deployment import (
    PLACEHOLDER_BASIS,
    AllowEntry,
    BudgetCaps,
    EgressManifest,
    EntryClass,
    ModelEntry,
    ProfileId,
    ProfileKind,
    Runtime,
    Sha256,
    WebMode,
)


def is_placeholder(basis: str) -> bool:
    """`basis` marks an unsigned value (`PLACEHOLDER_BASIS`, same rule as `ModelEntry`)."""
    return basis.startswith(PLACEHOLDER_BASIS)


# --- class registry (config/deployment/class_registry.yaml; Sohan fills rows) ------------------


class ClassPolicy(StrictModel):
    """`ProfileFile.class_policy` (§P.3.1)."""

    registry_version: str
    unknown_field_policy: Literal["unclassified"] = "unclassified"
    """PD-4: not configurable to anything weaker."""
    free_text_doc_types: list[str]
    """Document free text of these doc types is always `unclassified`."""


class ClassRow(StrictModel):
    """One field path's policy class. `confidential` + `price: true` maps to TraceDataClass
    `price`; `confidential` otherwise maps to `vendor_confidential` (§P.2.6 mapping)."""

    policy_class: EntryClass
    price: bool = False
    basis: str = Field(min_length=1)


class ClassRegistry(StrictModel):
    """`field_path -> ClassRow`. A key ending in `.*` covers every path starting with the prefix
    before `*` (same rule as `ManifestEntry.fields_sent`); an exact key wins over a subtree key,
    and among subtree keys the longest prefix wins."""

    version: str = Field(min_length=1)
    basis: str = Field(min_length=1)
    rows: dict[str, ClassRow] = Field(default_factory=dict[str, ClassRow])


# --- scanner inputs (config/deployment/secret_patterns.yaml, canaries/*.yaml) -------------------


class SecretPattern(StrictModel):
    """PD-7 pattern. The scanner reports `pattern_id` and a location, never the matched text."""

    pattern_id: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")
    regex: str = Field(min_length=1)
    basis: str = Field(min_length=1)


class SecretPatternSet(StrictModel):
    version: str = Field(min_length=1)
    basis: str = Field(min_length=1)
    patterns: list[SecretPattern] = Field(default_factory=list[SecretPattern])


class Canary(StrictModel):
    """PD-11 canary. `value` is the planted string: it never appears in a log, finding, event or
    exception; only `canary_id` does (§P.2.4 CanaryDetectedPayload): it is left out of repr and
    validation errors never echo their input."""

    model_config = ConfigDict(hide_input_in_errors=True)

    canary_id: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")
    scope_id: str = Field(min_length=1)
    """The home scope (project/bidder) the canary was planted in."""
    value: str = Field(min_length=8, repr=False)


class CanarySet(StrictModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    canary_set_id: str = Field(
        pattern=r"^SYN-CANARY-[0-9A-Za-z_-]{1,32}$|^CANARY-[0-9A-Za-z_-]{1,32}$"
    )
    basis: str = Field(min_length=1)
    canaries: list[Canary] = Field(default_factory=list[Canary])


# --- hybrid redaction (config/deployment/hybrid_redaction.yaml; Sohan's PD-18 table) -------------


class RedactionRule(StrictModel):
    """One PD-18 rule. `field_path` uses the same `.*` subtree rule as the class registry.
    `mask` replaces the value with a fixed token; `drop` removes the key."""

    field_path: str = Field(min_length=1)
    action: Literal["mask", "drop"]
    basis: str = Field(min_length=1)


class HybridRedactionTable(StrictModel):
    version: str = Field(min_length=1)
    basis: str = Field(min_length=1)
    rules: list[RedactionRule] = Field(default_factory=list[RedactionRule])


# --- profile file (config/profiles/<id>.yaml) -----------------------------------------------------


class LogPolicy(StrictModel):
    """EgressLog writer policy. No free-text field (INV-6)."""

    jsonl_path: str = "/var/amber/logs/egress.jsonl"
    local_fsync_interval_ms: int = Field(ge=0)
    """Group commit for `destination_class=local` rows (A-DP-4); 0 = fsync every row."""
    external_fsync: Literal["every_row"] = "every_row"
    """INV-5, not configurable."""


class TelemetryPolicy(StrictModel):
    """INV-7: in `private` the exporter endpoint is None and the sink list is empty."""

    otel_endpoint: str | None = None
    sinks: list[str] = Field(default_factory=list[str])


class ProfileFile(StrictModel):
    """`config/profiles/<id>.yaml` (§P.3.1). INV-1, INV-4 and INV-7 are enforced at load."""

    profile_id: ProfileId
    kind: ProfileKind
    version: int = Field(ge=1)
    runtime: Runtime | Literal["any"] = "any"
    web_mode: WebMode
    allowlist: list[AllowEntry]
    model_registry: list[ModelEntry]
    class_policy: ClassPolicy
    log: LogPolicy
    limits: dict[Literal["small", "medium", "large"], BudgetCaps]
    handoff_gate: Literal["auto", "operator"]
    max_parallel_units: int = Field(ge=1, le=16)
    flags: dict[str, bool | int | str] = Field(default_factory=dict[str, bool | int | str])
    specialists: dict[str, dict[str, bool | int | str]] = Field(
        default_factory=dict[str, dict[str, bool | int | str]]
    )
    telemetry: TelemetryPolicy
    approved_by: str
    approved_at: datetime
    decision_ref: str

    @model_validator(mode="after")
    def _static_invariants(self, info: ValidationInfo) -> Self:
        """`load_profile` defers these (context `defer_invariants`) and runs every static check
        itself, so it can refuse with `ProfileInvalidError`."""
        context: object = info.context
        if isinstance(context, dict) and cast("dict[str, object]", context).get("defer_invariants"):
            return self
        from amber.deployment.rules.invariants import inv_1, inv_4, inv_7

        violations = [*inv_1(self), *inv_4(self), *inv_7(self)]
        if violations:
            raise ValueError("; ".join(f"{v.violation_code}/{v.detail_code}" for v in violations))
        return self


# --- private capabilities (config/deployment/private_capabilities.yaml; PD-20) -----------------

CapabilityState = Literal["validated", "not_validated"]


class SpecialistCapabilities(StrictModel):
    """`{tool: validated | not_validated}` plus the decision that set it. A tool not listed is
    `not_validated`."""

    tools: dict[str, CapabilityState] = Field(default_factory=dict[str, CapabilityState])
    decision_ref: str
    basis: str = Field(min_length=1)


class PrivateCapabilities(StrictModel):
    version: str = Field(min_length=1)
    basis: str = Field(min_length=1)
    specialists: dict[SpecialistId, SpecialistCapabilities]

    def state(self, specialist: str, tool: str) -> CapabilityState:
        """Fail closed: an absent specialist or tool is `not_validated`."""
        entry = self.specialists.get(specialist)  # pyright: ignore[reportArgumentType]
        if entry is None:
            return "not_validated"
        return entry.tools.get(tool, "not_validated")


# --- rule pack (config/rulepacks/deployment.yaml) ----------------------------------------------


class DeploymentRulePack(StrictModel):
    """`settings: {key: {value, basis}}` (same format as the other rule packs); a leaf without a
    basis fails the load. `bases` keeps each basis so placeholders stay visible."""

    version: str = Field(min_length=1)
    hash: Sha256
    values: dict[str, Any]
    bases: dict[str, str]

    def __getitem__(self, key: str) -> Any:
        return self.values[key]

    def placeholders(self) -> list[str]:
        return sorted(k for k, basis in self.bases.items() if is_placeholder(basis))


# --- loaders and hashes -------------------------------------------------------------------------


def config_hash(value: Any) -> str:
    """`"sha256:" + sha256(canonical_json(value))`: key order never changes the hash."""
    return "sha256:" + hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def read_yaml(path: Path) -> dict[str, Any]:
    raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path.name}: expected a mapping")
    return {str(k): v for k, v in cast("dict[Any, Any]", raw).items()}


def load_class_registry(path: Path) -> ClassRegistry:
    return ClassRegistry.model_validate(read_yaml(path))


def load_secret_patterns(path: Path) -> SecretPatternSet:
    return SecretPatternSet.model_validate(read_yaml(path))


def load_canary_set(path: Path) -> CanarySet:
    return CanarySet.model_validate(read_yaml(path))


def load_hybrid_redaction(path: Path) -> HybridRedactionTable:
    return HybridRedactionTable.model_validate(read_yaml(path))


def load_private_capabilities(path: Path) -> PrivateCapabilities:
    return PrivateCapabilities.model_validate(read_yaml(path))


def load_profile_file(path: Path, *, defer_invariants: bool = False) -> ProfileFile:
    profile = ProfileFile.model_validate(
        read_yaml(path), context={"defer_invariants": defer_invariants}
    )
    if profile.profile_id != path.stem:
        raise ValueError(f"{path.name}: profile_id must equal the file name ({path.stem})")
    return profile


def load_manifest_file(path: Path) -> EgressManifest:
    manifest = EgressManifest.model_validate(read_yaml(path))
    if manifest.specialist_id != path.stem:
        raise ValueError(f"{path.name}: specialist_id must equal the file name ({path.stem})")
    return manifest


def load_rulepack(path: Path) -> DeploymentRulePack:
    raw = read_yaml(path)
    if not raw.get("version"):
        raise ValueError(f"{path.name}: a rule pack needs a version")
    settings: Any = raw.get("settings") or {}
    if not isinstance(settings, dict):
        raise ValueError(f"{path.name}: settings must be a mapping")
    values: dict[str, Any] = {}
    bases: dict[str, str] = {}
    for key, leaf in cast("dict[Any, Any]", settings).items():
        if not isinstance(leaf, dict) or "value" not in leaf:
            raise ValueError(f"{path.name}: {key} needs {{value, basis}}")
        basis: Any = cast("dict[str, Any]", leaf).get("basis")
        if not isinstance(basis, str) or not basis.strip():
            raise ValueError(f"{path.name}: {key} needs {{value, basis}}")
        values[str(key)] = cast("dict[str, Any]", leaf)["value"]
        bases[str(key)] = basis
    return DeploymentRulePack(
        version=str(raw["version"]), hash=config_hash(raw), values=values, bases=bases
    )
