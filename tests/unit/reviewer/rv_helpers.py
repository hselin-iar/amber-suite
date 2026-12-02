"""Hand-built TargetViews for the reviewer unit tests (DOC4 A10 stub strategy rows 1-8)."""

from __future__ import annotations

from typing import Any

from amber.core.contract.finding import Value
from amber.specialists.reviewer.models import TargetView


def view(
    finding_id: str,
    specialist_id: Any,
    type_: str,
    *,
    payload: dict[str, Any] | None = None,
    values: dict[str, Any] | None = None,
    severity: Any = "review",
    kind: Any = "judgment",
    freshness: Any = "fresh",
    evidence_ids: list[str] | None = None,
) -> TargetView:
    return TargetView(
        finding_id=finding_id,
        subject_key=f"SK-{finding_id}",
        specialist_id=specialist_id,
        type=type_,
        statement=f"{type_} statement",
        severity=severity,
        values=[Value(field=k, value=v, status="ok") for k, v in (values or {}).items()],
        payload=payload or {},
        confidence_kind=kind,
        confidence_band="medium",
        confidence_method="test",
        freshness=freshness,
        output_hash=f"H-{finding_id}",
        evidence_ids=["E-1"] if evidence_ids is None else evidence_ids,
    )
