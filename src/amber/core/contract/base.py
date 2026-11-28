"""Model bases, ID types and the contract version (DOC3-overall §3.2, §3.13 L-1).

Inputs are strict (`StrictModel`: unknown fields rejected, frozen); outputs are tolerant
(`OpenModel`: unknown fields from a newer minor version are ignored).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

__all__ = [
    "PRICE_FIELDS",
    "SCHEMA_VERSION",
    "CompanyId",
    "DocumentId",
    "EvidenceId",
    "FindingId",
    "Mode",
    "OpenModel",
    "PriceFieldSpec",
    "ProductId",
    "ResultId",
    "Severity",
    "SpecialistId",
    "Status",
    "StrictModel",
    "SubjectKey",
    "TaskSize",
    "register_price_fields",
]

SCHEMA_VERSION = "1.0.0"
"""Semver of the shared contract: minor = additive, a breaking change = a new tool name."""


class StrictModel(BaseModel):
    """Input model: unknown fields are rejected and instances are immutable."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class OpenModel(BaseModel):
    """Output model: unknown fields (from a newer minor version) are ignored on read."""

    model_config = ConfigDict(extra="ignore")


# L-1 IDs and scalar types
SpecialistId = Literal[
    "bid_leveling",
    "spec_submittal_compliance",
    "schedule_delivery_risk",
    "lead_time_prediction",
    "vendor_prequalification",
    "product_discovery",
    "vendor_discovery",
    "reviewer_challenger",
    "private_deployment",
]
DocumentId = str
"""Amber-minted; "WEB-<26>" (coordinator-minted for fetched pages); "SYS-<26>" (minted by
amber.deployment for system artefacts, doc_type "system_artefact";
CR-DOC3-private_deployment-01)."""
FindingId = str
""""F-<26>" = h(type, subject_ids, evidence_ids)."""
SubjectKey = str
""""SK-<26>" = h(subject_family, subject_ids); outcome-free (ruling R4)."""
EvidenceId = str
""""E-<26>"."""
ResultId = str
""""R-<26>"."""
CompanyId = str
"""Minted by vendor_discovery (one per legal entity)."""
ProductId = str
"""Minted by product_discovery."""
TaskSize = Literal["small", "medium", "large"]
Status = Literal["complete", "partial", "abstained", "needs_human", "blocked", "error"]
Severity = Literal["info", "review", "blocking"]
Mode = Literal["ONLINE", "OFFLINE_SNAPSHOT"]


class PriceFieldSpec(StrictModel):
    """Which fields of one finding type carry prices (CR-DOC3-bid_leveling-01).

    The store serializer redacts these when `access.price_view` is false and fails closed when a
    registered finding type has no spec. Evidence quotes are covered by `Evidence.data_class`.
    """

    finding_type: str
    value_fields: tuple[str, ...] = ()
    """`Value.field` names whose value is a price."""
    payload_fields: tuple[str, ...] = ()
    """Field paths inside `Finding.payload` that are prices (dot-separated)."""
    evidence_quotes: bool = False
    """True when the evidence quotes cited by this finding type are price text."""


PRICE_FIELDS: dict[str, PriceFieldSpec] = {}
"""finding type -> PriceFieldSpec, filled by the owning specialist's contract module."""


def register_price_fields(spec: PriceFieldSpec) -> None:
    """Register a finding type's price fields. Re-registering a different spec is an error."""
    existing = PRICE_FIELDS.get(spec.finding_type)
    if existing is not None and existing != spec:
        raise ValueError(f"price fields for {spec.finding_type!r} already registered differently")
    PRICE_FIELDS[spec.finding_type] = spec
