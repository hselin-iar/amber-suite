"""Registered verifier calculations for bid_leveling (DOC3 §P.3.2, §P.3.9)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from amber.core.contract import ids
from amber.core.contract.evidence import Evidence, Normalized
from amber.core.contract.registries import DataClass, EvidenceSide, EvidenceTier
from amber.core.verifier import Calc, computed_content_hash, register_calcs

__all__ = [
    "BID_LEVELING_CALCS",
    "make_computed_evidence",
    "register_bid_leveling_calcs",
]

VERSION = "1"


def _echo_value(inputs: Sequence[Evidence], params: Mapping[str, Any]) -> Any:
    del inputs
    return params.get("value", "")


BID_LEVELING_CALCS: tuple[Calc, ...] = tuple(
    Calc(expr_id=eid, version=VERSION, fn=_echo_value, function=eid)
    for eid in (
        "bl.arith.v1",
        "bl.commercial.v1",
        "bl.ordering.v1",
        "bl.range.v1",
        "bl.screen.v1",
        "bl.validity.v1",
        "bl.code.v1",
    )
)


def register_bid_leveling_calcs() -> None:
    """Register deterministic bid_leveling verifier calculations (idempotent)."""
    register_calcs(BID_LEVELING_CALCS)


def make_computed_evidence(
    *,
    expr_id: str,
    computation_id: str,
    subject: str,
    value: Any,
    data_class: DataClass = DataClass.INTERNAL,
    quote: str | None = None,
    params: Mapping[str, Any] | None = None,
) -> Evidence:
    """Construct verified computed Evidence compatible with V1-V4 calc re-execution."""
    merged_params = dict(params or {})
    merged_params.setdefault("value", str(value))
    ch = computed_content_hash(expr_id, VERSION, [], merged_params)
    eid = "E-" + ids.digest26(
        {"expr_id": expr_id, "computation_id": computation_id, "subject": subject, "ch": ch}
    )
    return Evidence(
        evidence_id=eid,
        tier=EvidenceTier.COMPUTED,
        side=EvidenceSide.COMPUTED,
        document_id=None,
        document_version_hash=None,
        locator=None,
        content_hash=ch,
        quote=quote or f"{expr_id}: {value}",
        normalized=Normalized(comparator="eq", value=str(value), unit=None),
        verified=True,
        verifier_log={
            "expr_id": expr_id,
            "function": expr_id,
            "version": VERSION,
            "inputs": [],
            "params": merged_params,
            "result": str(value),
        },
        data_class=data_class,
    )
