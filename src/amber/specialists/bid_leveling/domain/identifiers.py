"""Bid identifier normalization to VendorIdentifiers / regions / LT sections (D9a, D11)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from amber.core.contract.tasks.bid_leveling import BidIdentifier
from amber.core.contract.tasks.prequal import RegistryRef, VendorIdentifiers

__all__ = [
    "DroppedIdentifier",
    "to_lt_section",
    "to_registry_jurisdiction",
    "to_vendor_identifiers",
]

_UEI_RE = re.compile(r"^[A-Z0-9]{12}$")
_LEI_RE = re.compile(r"^[A-Z0-9]{20}$")
_SPEC6_RE = re.compile(r"^(\d{2}\s+\d{2}\s+\d{2})")


@dataclass(frozen=True)
class DroppedIdentifier:
    scheme: str
    value: str
    reason: str


def to_vendor_identifiers(
    ids: Sequence[BidIdentifier],
) -> tuple[VendorIdentifiers, list[DroppedIdentifier]]:
    """Convert BidIdentifiers into prequal VendorIdentifiers, dropping invalid items (D11)."""
    uei: str | None = None
    lei: str | None = None
    refs: list[RegistryRef] = []
    dropped: list[DroppedIdentifier] = []

    for ident in ids:
        val = ident.value.strip().upper()
        if ident.scheme == "UEI":
            if _UEI_RE.match(val):
                uei = val
            else:
                dropped.append(DroppedIdentifier(ident.scheme, ident.value, "uei_pattern_mismatch"))
        elif ident.scheme == "LEI":
            if _LEI_RE.match(val):
                lei = val
            else:
                dropped.append(DroppedIdentifier(ident.scheme, ident.value, "lei_pattern_mismatch"))
        elif ident.scheme == "SOS":
            refs.append(
                RegistryRef(
                    scheme="SOS",
                    jurisdiction=ident.jurisdiction.lower() if ident.jurisdiction else None,
                    number=ident.value.strip(),
                )
            )
        elif ident.scheme == "LICENCE":
            refs.append(
                RegistryRef(
                    scheme="LICENCE",
                    jurisdiction=ident.jurisdiction.lower() if ident.jurisdiction else None,
                    number=ident.value.strip(),
                )
            )
        else:
            dropped.append(DroppedIdentifier(ident.scheme, ident.value, "scheme_not_in_prequal"))

    return VendorIdentifiers(registry_refs=refs, uei=uei, lei=lei), dropped


def to_registry_jurisdiction(country: str | None, subdivision: str | None) -> str | None:
    """Convert ('US', 'US-VA') or ('US', 'VA') into prequal lowercase registry key `'us_va'`."""
    if not country or not subdivision:
        return None
    sub = subdivision.strip().lower()
    cnt = country.strip().lower()
    if "-" in sub:
        sub = sub.split("-", 1)[1]
    return f"{cnt}_{sub}"


def to_lt_section(spec_section: str) -> str:
    """Normalize `'26 32 13.16'` to six-digit MasterFormat `'26 32 13'` for lead_time (D9a)."""
    m = _SPEC6_RE.match(spec_section.strip())
    return m.group(1) if m else spec_section[:8]
