"""HumanDecision and its per-kind payload registry (DOC3-overall §3.13 L-8). LOCKED.

Append-only. A kind's payload model is defined by the owning track in its contract module and
registered here with `register_decision_payload`; `HumanDecision.decision` is then validated
against it. Owners (CRs accepted in A2, docs/adr/0001):
  policy_change: tasks/deployment.py PolicyChangePayload
    (Track A, CR-DOC3-private_deployment-03)
  link_confirmation: tasks/schedule_risk.py LinkConfirmationDecision
    (Track B, CR-DOC3-schedule_risk-04)
  identity_confirmation: tasks/vendor_discovery.py IdentityConfirmationDecision
    (Track C, CR-DOC3-vendor_discovery-03)
A kind with no registered model keeps a free-form object payload.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, model_validator

from amber.core.contract.base import StrictModel
from amber.core.contract.registries import DecisionKind

__all__ = ["DECISION_PAYLOADS", "HumanDecision", "register_decision_payload"]

DECISION_PAYLOADS: dict[DecisionKind, type[BaseModel]] = {}
"""DecisionKind -> payload model, filled by the owners' contract modules."""


def register_decision_payload(kind: DecisionKind, model: type[BaseModel]) -> None:
    """Register the payload model for one decision kind. A second, different model is an error."""
    existing = DECISION_PAYLOADS.get(kind)
    if existing is not None and existing is not model:
        raise ValueError(f"decision kind {kind.value!r} already has payload {existing.__name__}")
    DECISION_PAYLOADS[kind] = model


class HumanDecision(StrictModel):
    decision_id: str
    kind: DecisionKind
    subject_ref: str
    subject_hash: str
    decided_by: str
    decided_at: datetime
    decision: dict[str, Any]
    """The kind's payload, validated against DECISION_PAYLOADS[kind] when registered."""
    reasons: list[str]

    @model_validator(mode="after")
    def _validate_payload(self) -> HumanDecision:
        model = DECISION_PAYLOADS.get(self.kind)
        if model is not None:
            model.model_validate(self.decision)
        return self

    def payload(self) -> BaseModel | dict[str, Any]:
        """The decision as its registered payload model, or the raw object if none is registered."""
        model = DECISION_PAYLOADS.get(self.kind)
        return model.model_validate(self.decision) if model is not None else self.decision
