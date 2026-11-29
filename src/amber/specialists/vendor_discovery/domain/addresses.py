"""Parse address corroboration without inferring missing fields."""

from dataclasses import dataclass

import usaddress  # pyright: ignore[reportMissingTypeStubs]


@dataclass(frozen=True)
class NormalisedAddress:
    street_key: str | None
    postal5: str | None
    city: str | None
    state: str | None


def normalise_address(text: str) -> NormalisedAddress:
    try:
        tags = usaddress.tag(text.upper())[0]  # pyright: ignore[reportUnknownMemberType]
    except usaddress.RepeatedLabelError:  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]
        return NormalisedAddress(None, None, None, None)
    street = None
    if tags.get("AddressNumber") and tags.get("StreetName"):
        street = " ".join(
            tags[key].rstrip(".")
            for key in (
                "AddressNumber",
                "StreetNamePreDirectional",
                "StreetName",
                "StreetNamePostType",
                "StreetNamePostDirectional",
            )
            if key in tags
        )
    postal = tags.get("ZipCode", "")[:5]
    return NormalisedAddress(
        street,
        postal if postal.isdigit() and len(postal) == 5 else None,
        tags.get("PlaceName"),
        tags.get("StateName"),
    )
