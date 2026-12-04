"""Code-only Confidence for deployment findings (DOC3-private_deployment §P.2.5 note 3).

Every finding is `kind = extraction`, `calibration = uncalibrated`: nothing is read from model
text (there is no model). The band is `high` for every deterministic row count, hash walk, string
scan and config parse; for `parity_*` it comes from `n_items` and the rule-pack cuts
`parity.band_cuts` (below `medium_from` low, below `high_from` medium, else high).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final, Literal

from amber.core.contract.finding import Confidence
from amber.deployment.config import DeploymentRulePack
from amber.deployment.ids import RT_02, RT_03, RT_10

__all__ = [
    "BAND_CUTS_KEY",
    "METHOD_BY_TYPE",
    "PARITY_TYPES",
    "BandCuts",
    "band_cuts",
    "confidence_for",
    "method_for",
    "parity_band",
]

Band = Literal["low", "medium", "high"]
BandCuts = tuple[int, int]
"""(medium_from, high_from)."""

BAND_CUTS_KEY: Final = "parity.band_cuts"
PARITY_TYPES: Final = frozenset({"parity_metric", "parity_gap"})

METHOD_BY_TYPE: Final[Mapping[str, str]] = {
    "profile_active": "config_parse",
    "profile_invalid": "config_parse",
    "runtime_posture_check": "config_parse",
    "manifest_undeclared_call": "deterministic_log_count",
    "egress_blocked": "deterministic_log_count",
    "egress_allowed": "deterministic_log_count",
    "redaction_applied": "deterministic_log_count",
    "model_registry_mismatch": "hash_compare",
    "model_unavailable_event": "deterministic_log_count",
    "audit_log_gap": "hash_chain_walk",
    "canary_detected": "string_scan",
    "secret_pattern_detected": "string_scan",
    "capture_discrepancy": "capture_summary_parse",
    "anomaly_flag": "threshold_count",
    "parity_metric": "paired_case_bootstrap",
    "parity_gap": "paired_case_bootstrap",
}

_POSTURE_METHOD: Final[Mapping[str, str]] = {
    RT_02: "probe_in_container",
    RT_03: "probe_in_container",
    RT_10: "capture_summary_parse",
}


def method_for(type_: str, *, check_id: str | None = None) -> str:
    """§P.2.5 method; a posture check's method depends on its RT id."""
    if type_ == "runtime_posture_check":
        if check_id is None:
            raise ValueError("runtime_posture_check needs its check_id")
        return _POSTURE_METHOD.get(check_id, METHOD_BY_TYPE[type_])
    return METHOD_BY_TYPE[type_]


def band_cuts(rulepack: DeploymentRulePack) -> BandCuts:
    """`parity.band_cuts` from the rule pack as (medium_from, high_from)."""
    raw = rulepack[BAND_CUTS_KEY]
    medium_from, high_from = int(raw["medium_from"]), int(raw["high_from"])
    if not 0 < medium_from < high_from:
        raise ValueError(f"{BAND_CUTS_KEY} must satisfy 0 < medium_from < high_from")
    return medium_from, high_from


def parity_band(n_items: int, cuts: BandCuts) -> Band:
    medium_from, high_from = cuts
    if n_items < medium_from:
        return "low"
    if n_items < high_from:
        return "medium"
    return "high"


def confidence_for(
    type_: str,
    *,
    check_id: str | None = None,
    n_items: int | None = None,
    cuts: BandCuts | None = None,
) -> Confidence:
    """Confidence of one finding. Parity types need `n_items` and the rule-pack `cuts`."""
    band: Band = "high"
    if type_ in PARITY_TYPES:
        if n_items is None or cuts is None:
            raise ValueError(f"{type_} confidence needs n_items and the parity band cuts")
        band = parity_band(n_items, cuts)
    return Confidence(
        band=band,
        kind="extraction",
        calibration="uncalibrated",
        method=method_for(type_, check_id=check_id),
    )
