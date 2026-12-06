"""Independent deterministic company_id computation for generator answer keys (DOC3-VD §P.10)."""

from __future__ import annotations

from base64 import b32encode
from collections.abc import Sequence
from hashlib import sha256

__all__ = ["SCHEME_ORDER", "company_id_for", "primary_id_key"]

SCHEME_ORDER: dict[str, int] = {"SOS": 0, "LEI": 1, "UEI": 2, "LICENCE": 3}


def primary_id_key(identifiers: Sequence[tuple[str, str, str]]) -> tuple[str, str, str]:
    """Select the canonical `(scheme, jurisdiction, number)` key matching mint ordering."""
    ordered = sorted(
        set(identifiers),
        key=lambda key: (SCHEME_ORDER.get(key[0], len(SCHEME_ORDER)), key),
    )
    if not ordered or ordered[0][0] not in SCHEME_ORDER:
        raise ValueError("company_id_for requires at least one SOS, LEI, UEI, or LICENCE key")
    return ordered[0]


def company_id_for(
    scheme: str,
    jurisdiction: str,
    number: str,
    *,
    extended: bool = False,
) -> str:
    """Compute synthetic gold `CMP-...` ID deterministically without importing specialist code."""
    if scheme not in SCHEME_ORDER:
        raise ValueError(f"unsupported identifier scheme {scheme!r}")
    digest = b32encode(sha256(f"{scheme}:{jurisdiction}:{number}".encode()).digest()).decode(
        "ascii"
    )
    return "CMP-" + digest[: 16 if extended else 12]
