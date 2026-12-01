"""Normalize US address fields using the source parser's own tags."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import cast
from unicodedata import normalize

from usaddress import (  # pyright: ignore[reportMissingTypeStubs]
    RepeatedLabelError,  # pyright: ignore[reportAttributeAccessIssue,reportUnknownVariableType]
    tag,  # pyright: ignore[reportUnknownVariableType]
)

_tag = cast("Callable[[str], tuple[dict[str, str], str]]", tag)


@dataclass(frozen=True)
class NormalisedAddress:
    street: str
    city: str | None
    state: str | None
    postal_code: str | None


def normalise_address(text: str) -> NormalisedAddress | None:
    cleaned = " ".join(normalize("NFKC", text).split())
    if not cleaned:
        return None
    try:
        fields, kind = _tag(cleaned)
    except RepeatedLabelError:
        return None
    if kind == "Ambiguous":
        return None
    street = " ".join(
        value
        for key, value in fields.items()
        if key not in {"PlaceName", "StateName", "ZipCode", "Recipient"}
    )
    if not street:
        return None
    state = fields.get("StateName")
    return NormalisedAddress(
        street=street.casefold(),
        city=fields.get("PlaceName"),
        state=state.upper() if state else None,
        postal_code=fields.get("ZipCode"),
    )
