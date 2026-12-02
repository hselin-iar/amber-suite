"""FindingFactory and code-lane evidence (DOC3-RC §P.1 `findings.py`, §P.2.3-§P.2.5).

The only place that builds reviewer `Finding`s: the payload is validated by the contract model for
(type, check kind), `values[]` comes from that payload (`to_values`), and `subject_key` /
`finding_id` from `ids.subject_ids_for` (R4). Code-lane findings cite computed evidence whose calc
the verifier re-runs (`rv.rc13.v1` re-compares the pair, `rv.gate.v1` re-derives a gate reason).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from amber.core.contract import ids as core_ids
from amber.core.contract.base import Severity
from amber.core.contract.evidence import Evidence, Normalized
from amber.core.contract.finding import Confidence, Finding
from amber.core.contract.registries import DataClass, EvidenceSide, EvidenceTier
from amber.core.contract.tasks.reviewer import (
    ReviewFindingType,
    Tolerance,
    payload_model_for,
    subject_family_for,
)
from amber.core.verifier import Calc, computed_content_hash, register_calcs
from amber.specialists.reviewer import ids
from amber.specialists.reviewer.consistency.registry import ConsistencyRow
from amber.specialists.reviewer.domain.compare import compare_values
from amber.specialists.reviewer.models import Extracted
from amber.specialists.reviewer.rules.gates import gate_reason

__all__ = [
    "CALC_VERSION",
    "GATE_CALC",
    "RC13_CALC",
    "REVIEWER_CALCS",
    "FindingFactory",
    "code_evidence",
    "pair_params",
    "register_reviewer_calcs",
]

CALC_VERSION = "1"
RC13_CALC = "rv.rc13.v1"
GATE_CALC = "rv.gate.v1"


def pair_params(
    row: ConsistencyRow,
    a: Extracted,
    b: Extracted,
    tol: Tolerance | None,
    name_bands: tuple[Decimal, Decimal],
) -> dict[str, Any]:
    """Everything `compare_values` needs, as JSON (bound into the evidence content hash)."""
    return {
        "row": row.model_dump(mode="json"),
        "a": a.model_dump(mode="json"),
        "b": b.model_dump(mode="json"),
        "tolerance": None if tol is None else tol.model_dump(mode="json"),
        "name_bands": [str(name_bands[0]), str(name_bands[1])],
    }


def _rc13(inputs: Sequence[Evidence], params: Mapping[str, Any]) -> str:
    del inputs
    tol_raw = params.get("tolerance")
    result, _, _ = compare_values(
        ConsistencyRow.model_validate(params["row"]),
        Extracted.model_validate(params["a"]),
        Extracted.model_validate(params["b"]),
        None if tol_raw is None else Tolerance.model_validate(tol_raw),
        name_bands=(Decimal(params["name_bands"][0]), Decimal(params["name_bands"][1])),
    )
    return result


def _gate(inputs: Sequence[Evidence], params: Mapping[str, Any]) -> str:
    del inputs
    return gate_reason(params)


REVIEWER_CALCS: tuple[Calc, ...] = (
    Calc(expr_id=RC13_CALC, version=CALC_VERSION, fn=_rc13, function=RC13_CALC),
    Calc(expr_id=GATE_CALC, version=CALC_VERSION, fn=_gate, function=GATE_CALC),
)


def register_reviewer_calcs() -> None:
    """Idempotent; called when the specialist module imports."""
    register_calcs(REVIEWER_CALCS)


def code_evidence(expr_id: str, params: Mapping[str, Any], value: str, *, quote: str) -> Evidence:
    """Verified computed evidence the verifier re-runs (V1-V2 recompute `value` from `params`)."""
    merged = dict(params)
    content_hash = computed_content_hash(expr_id, CALC_VERSION, [], merged)
    return Evidence(
        evidence_id="E-" + core_ids.digest26({"expr_id": expr_id, "ch": content_hash}),
        tier=EvidenceTier.COMPUTED,
        side=EvidenceSide.COMPUTED,
        document_id=None,
        document_version_hash=None,
        locator=None,
        content_hash=content_hash,
        quote=quote,
        normalized=Normalized(comparator="eq", value=value, unit=None),
        verified=True,
        verifier_log={
            "expr_id": expr_id,
            "function": expr_id,
            "version": CALC_VERSION,
            "inputs": [],
            "params": merged,
            "result": value,
        },
        data_class=DataClass.INTERNAL,
    )


class FindingFactory:
    """Builds findings and enforces the §P.2.5 uniqueness rules within one envelope."""

    def __init__(self) -> None:
        self._subjects: set[tuple[str, str, str]] = set()
        self._outcomes: set[tuple[str, str]] = set()

    def build(
        self,
        type_: ReviewFindingType,
        payload: Mapping[str, Any],
        *,
        statement: str,
        severity: Severity,
        confidence: Confidence,
        evidence_ids: Sequence[str],
        target_finding_ids: Sequence[str],
        reviewer_role: str,
    ) -> Finding:
        if not target_finding_ids:
            raise ValueError("every reviewer finding names its target_finding_ids")
        model = payload_model_for(type_, str(payload["check_kind"]))
        parsed = model.model_validate(dict(payload))
        data = parsed.model_dump(mode="json")
        family = subject_family_for(type_, data)
        sids = ids.subject_ids_for(type_, data)
        key = ids.subject_key_for(type_, data)
        ident = (family, core_ids.canonical_json(sids), type_)
        if ident in self._subjects:
            raise ValueError(f"duplicate reviewer finding {type_} for {sids}")
        if type_ in ids.OUTCOME_TYPES:
            outcome = (key, str(data["check_kind"]))
            if outcome in self._outcomes:
                raise ValueError(f"a second outcome for {sids} (one per target and check kind)")
            self._outcomes.add(outcome)
        self._subjects.add(ident)
        return Finding(
            finding_id=ids.finding_id_for(type_, data, list(evidence_ids)),
            subject_key=key,
            type=type_,
            statement=statement,
            severity=severity,
            values=parsed.to_values({}),
            confidence=confidence,
            evidence_ids=list(evidence_ids),
            reviewer_role=reviewer_role,
            target_finding_ids=sorted(set(target_finding_ids)),
            payload=data,
        )
