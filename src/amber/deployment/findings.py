"""FindingFactory: the only place that builds deployment `Finding`s (DOC3-private_deployment §P.1,
§P.2.4, §P.2.5).

The payload is validated by its `PAYLOAD_MODELS` contract model and dumped once to JSON; that one
dict gives `payload` (fields the caller left unset are omitted), `values[]` (the DOC2 §S.2 value
fields, `VALUE_FIELDS`), `subject_key` (`SUBJECT_FAMILY` + `ids.subject_ids_for`, never a result,
severity, rule id, count or evidence id) and `finding_id`, so they always agree. One finding per
(family, subject_ids, type) per envelope (`DuplicateSubjectError`). Statements come from the
caller's code templates and carry only ids, hashes, counts, enums and hostnames.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final, Literal, cast

from amber.core.contract import ids as core_ids
from amber.core.contract.base import Severity
from amber.core.contract.finding import Confidence, Finding, Value
from amber.core.contract.tasks.deployment import (
    DEPLOYMENT_DEFAULT_SEVERITY,
    PAYLOAD_MODELS,
    DeploymentFindingType,
    subject_family_for,
)
from amber.deployment import ids
from amber.deployment.confidence import BandCuts, confidence_for

__all__ = [
    "REVIEWER_ROLE",
    "VALUE_FIELDS",
    "DuplicateSubjectError",
    "FindingFactory",
    "ValueStatus",
    "severity_for",
    "values_for",
]

ValueStatus = Literal["ok", "missing", "stale", "conflicting"]

REVIEWER_ROLE: Final[Mapping[str, str]] = {
    "profile_active": "it_security_owner",
    "profile_invalid": "it_security_owner",
    "runtime_posture_check": "integration_owner",
    "manifest_undeclared_call": "it_security_owner",
    "egress_blocked": "it_security_owner",
    "egress_allowed": "it_security_owner",
    "redaction_applied": "it_security_owner",
    "model_registry_mismatch": "it_security_owner",
    "model_unavailable_event": "integration_owner",
    "audit_log_gap": "it_security_owner",
    "canary_detected": "security_reviewer",
    "secret_pattern_detected": "security_reviewer",
    "capture_discrepancy": "it_security_owner",
    "anomaly_flag": "security_reviewer",
    "parity_metric": "integration_owner",
    "parity_gap": "integration_owner",
}
"""§P.2.5 reviewer_role per type."""

_PARITY_VALUES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (ids.VF_METRIC, ("row", "metric")),
    (ids.VF_BASELINE, ("row", "baseline_value")),
    (ids.VF_CANDIDATE, ("row", "candidate_value")),
    (ids.VF_DELTA, ("row", "delta")),
    (ids.VF_TOLERANCE, ("row", "tolerance")),
    (ids.VF_N_ITEMS, ("row", "n_items")),
)

VALUE_FIELDS: Final[Mapping[str, tuple[tuple[str, tuple[str, ...]], ...]]] = {
    "profile_active": (
        (ids.VF_PROFILE_ID, ("profile_id",)),
        (ids.VF_PROFILE_HASH, ("profile_hash",)),
        (ids.VF_ALLOWLIST_COUNT, ("allowlist_count",)),
    ),
    "profile_invalid": (
        (ids.VF_PROFILE_ID, ("profile_id",)),
        (ids.VF_PROFILE_HASH, ("profile_hash",)),
    ),
    "runtime_posture_check": (
        (ids.VF_PROFILE_ID, ("profile_id",)),
        (ids.VF_PROFILE_HASH, ("profile_hash",)),
    ),
    "manifest_undeclared_call": ((ids.VF_CALLS_BLOCKED, ("count",)),),
    "egress_blocked": ((ids.VF_CALLS_BLOCKED, ("calls_blocked",)),),
    "egress_allowed": ((ids.VF_CALLS_ALLOWED_EXT, ("calls_allowed_external",)),),
    "redaction_applied": (),
    "model_registry_mismatch": (
        (ids.VF_PROFILE_ID, ("profile_id",)),
        (ids.VF_MODEL_ALIAS, ("alias",)),
        (ids.VF_MODEL_ID, ("model_id",)),
        (ids.VF_WEIGHTS_SHA256, ("observed_sha256",)),
    ),
    "model_unavailable_event": (
        (ids.VF_MODEL_ALIAS, ("alias",)),
        (ids.VF_PROVIDER, ("provider",)),
    ),
    "audit_log_gap": (
        (ids.VF_LOG_ROWS, ("rows_checked",)),
        (ids.VF_CHAIN_OK, ("log_hash_chain_ok",)),
    ),
    "canary_detected": (),
    "secret_pattern_detected": (),
    "capture_discrepancy": ((ids.VF_NON_LOCAL_PACKETS, ("non_local_packets",)),),
    "anomaly_flag": (),
    "parity_metric": _PARITY_VALUES,
    "parity_gap": _PARITY_VALUES,
}
"""type -> ((value field, payload path), ...). A posture check also reports every `observed`
fact whose key is a value field name (e.g. `non_local_packets`, `gpu_name`)."""

_VALUE_FIELD_NAMES: Final = frozenset(
    v for name, v in vars(ids).items() if name.startswith("VF_") and isinstance(v, str)
)


class DuplicateSubjectError(ValueError):
    """A second finding for the same (family, subject_ids, type) in one envelope (§P.2.5)."""


def severity_for(type_: str, payload: Mapping[str, Any]) -> Severity:
    """Default severity per type, raised or lowered by the payload: a failed posture check is
    blocking; a PD-20 `parity_gap` is blocking; a missing or mis-windowed capture is review
    (T-3: the audit is `partial`, not `blocked`)."""
    if type_ == "runtime_posture_check" and payload.get("result") == "fail":
        return "blocking"
    if type_ == "parity_gap" and payload.get("pd20_fired"):
        return "blocking"
    if type_ == "capture_discrepancy" and payload.get("discrepancy_kind") in (
        "capture_missing",
        "window_mismatch",
    ):
        return "review"
    return DEPLOYMENT_DEFAULT_SEVERITY[type_]


def _at(data: Mapping[str, Any], path: tuple[str, ...]) -> Any:
    node: Any = data
    for key in path:
        if not isinstance(node, Mapping):
            return None
        node = cast("Mapping[str, Any]", node).get(key)
    return node


def values_for(
    type_: str,
    data: Mapping[str, Any],
    evidence_ids: Sequence[str],
    status: Mapping[str, ValueStatus] | None = None,
    default: ValueStatus | None = None,
) -> list[Value]:
    """`values[]` read from the JSON payload. A value the check could not obtain (None) is
    `missing` and cites nothing; `status` overrides per field (`stale`, `conflicting`); `default`
    applies one status to every other field (`missing` for a skipped RT check, `stale` for a
    fact older than its window, §P.2.4)."""
    pairs: list[tuple[str, Any]] = [(f, _at(data, path)) for f, path in VALUE_FIELDS[type_]]
    if type_ == "runtime_posture_check":
        observed: Mapping[str, Any] = data.get("observed") or {}
        pairs += [(k, observed[k]) for k in sorted(observed) if k in _VALUE_FIELD_NAMES]
    overrides = status or {}
    unknown = set(overrides) - {f for f, _ in pairs}
    if unknown:
        raise ValueError(f"status for fields not in the {type_} values: {sorted(unknown)}")
    out: list[Value] = []
    for field_name, value in pairs:
        fallback: ValueStatus = "missing" if value is None else (default or "ok")
        st: ValueStatus = overrides.get(field_name, fallback)
        out.append(
            Value(
                field=field_name,
                value=value,
                status=st,
                evidence_ids=[] if st == "missing" else list(evidence_ids),
            )
        )
    return out


class FindingFactory:
    """One per envelope; enforces the one-finding-per-subject rule across its `build` calls."""

    def __init__(self, *, parity_cuts: BandCuts | None = None) -> None:
        self._parity_cuts = parity_cuts
        self._subjects: set[tuple[str, str, str]] = set()

    def build(
        self,
        type_: DeploymentFindingType,
        payload: Mapping[str, Any],
        *,
        statement: str,
        evidence_ids: Sequence[str],
        severity: Severity | None = None,
        confidence: Confidence | None = None,
        value_status: Mapping[str, ValueStatus] | None = None,
        value_default: ValueStatus | None = None,
    ) -> Finding:
        """Validate `payload` with its contract model and build the finding. `severity` and
        `confidence` default to `severity_for` / `confidence_for` (parity needs the factory's
        `parity_cuts`). Every finding must cite evidence (the verifier drops it otherwise)."""
        if not evidence_ids:
            raise ValueError(f"{type_} finding cites no evidence")
        parsed = PAYLOAD_MODELS[type_].model_validate(dict(payload))
        data: dict[str, Any] = parsed.model_dump(mode="json")
        stored: dict[str, Any] = parsed.model_dump(mode="json", exclude_unset=True)
        family = subject_family_for(type_, data)
        sids = ids.subject_ids_for(type_, data)
        ident = (family, core_ids.canonical_json(sids), type_)
        if ident in self._subjects:
            raise DuplicateSubjectError(f"duplicate {type_} finding for {sids}")
        if confidence is None:
            row: Mapping[str, Any] = data.get("row") or {}
            confidence = confidence_for(
                type_,
                check_id=data.get("check_id"),
                n_items=row.get("n_items"),
                cuts=self._parity_cuts,
            )
        evs = list(evidence_ids)
        finding = Finding(
            finding_id=core_ids.finding_id(type_, sids, evs),
            subject_key=core_ids.subject_key(family, sids),
            type=type_,
            statement=statement,
            severity=severity or severity_for(type_, data),
            values=values_for(type_, data, evs, value_status, value_default),
            confidence=confidence,
            evidence_ids=evs,
            reviewer_role=REVIEWER_ROLE[type_],
            payload=stored,
        )
        self._subjects.add(ident)
        return finding
