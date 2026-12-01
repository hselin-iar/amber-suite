"""Detect records that may refer to private individuals."""

from collections.abc import Iterable
from typing import Literal

type PrivacySignal = Literal[
    "registry_entity_type", "residential_phrase", "sole_trader_phrase", "poi_personal_fields"
]


def possible_private_individual(
    *,
    entity_type: str | None,
    text: str,
    entity_types: Iterable[str],
    residential_phrases: Iterable[str],
    sole_trader_phrases: Iterable[str],
    personal_poi_fields: bool = False,
) -> PrivacySignal | None:
    if entity_type and entity_type.casefold() in {item.casefold() for item in entity_types}:
        return "registry_entity_type"
    folded = text.casefold()
    if any(phrase.casefold() in folded for phrase in residential_phrases if phrase):
        return "residential_phrase"
    if any(phrase.casefold() in folded for phrase in sole_trader_phrases if phrase):
        return "sole_trader_phrase"
    return "poi_personal_fields" if personal_poi_fields else None
