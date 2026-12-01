"""Derive discovery confidence from evidence provenance."""

from decimal import Decimal
from typing import Literal

from amber.core.contract import Confidence
from amber.core.contract.tasks.vendor_discovery import IdentityStatus, RoleBasis

type Band = Literal["low", "medium", "high"]
type Kind = Literal["extraction", "match", "judgment"]

_IDENTITY: dict[IdentityStatus, Band] = {
    IdentityStatus.REGISTRY_MATCHED: "medium",
    IdentityStatus.MULTI_SOURCE_CONFIRMED: "high",
    IdentityStatus.UNVERIFIED: "low",
    IdentityStatus.CONFLICT: "low",
}
_ROLE: dict[RoleBasis, Band] = {
    RoleBasis.MAKER_CHANNEL: "high",
    RoleBasis.REGISTRY_CLASS: "high",
    RoleBasis.PROJECT_LIST: "medium",
    RoleBasis.DIRECTORY_LISTED: "low",
    RoleBasis.SELF_CLAIMED: "low",
}
_BANDS = ("low", "medium", "high")


def confidence_for(
    finding_type: str,
    kind: Kind,
    *,
    identity: IdentityStatus | None,
    role_basis: RoleBasis | None,
    route: Literal["registry_row", "table", "text", "snapshot"] | None,
    agreement: Decimal | None,
    checker: Literal["supported", "unsupported", "skipped"] | None,
) -> Confidence:
    identity_band = _IDENTITY[identity] if identity is not None else "low"
    band: Band = "low"
    if kind == "match":
        role_band = _ROLE[role_basis] if role_basis is not None else identity_band
        band = role_band
        if identity is not None and _BANDS.index(identity_band) < _BANDS.index(role_band):
            band = identity_band
    elif kind == "extraction":
        if route in ("registry_row", "table"):
            band = "high"
        elif route == "text":
            band = "medium"
    elif checker == "supported" and agreement is not None:
        band = "high" if agreement == 1 else "medium"

    if finding_type == "vendor_candidate":
        band = identity_band if _BANDS.index(identity_band) < _BANDS.index(band) else band
    return Confidence(band=band, kind=kind, method=route or kind, calibration="uncalibrated")
