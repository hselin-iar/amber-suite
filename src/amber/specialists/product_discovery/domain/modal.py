"""Classify clause modal words without a model."""

import re
from dataclasses import dataclass

from amber.core.contract.tasks.product_discovery import RequirementClass

_REQUIRED = re.compile(r"\b(?:shall|must|minimum|not less than|maximum|not more than)\b", re.I)
_PREFERRED = re.compile(r"\b(?:should|preferred|recommended)\b", re.I)


@dataclass(frozen=True)
class ModalVerdict:
    requirement_class: RequirementClass
    words: tuple[str, ...]
    conflict: bool


def class_from_modal(text: str) -> ModalVerdict:
    required = tuple(match.group().casefold() for match in _REQUIRED.finditer(text))
    preferred = tuple(match.group().casefold() for match in _PREFERRED.finditer(text))
    level: RequirementClass = (
        "REQUIRED" if required else "PREFERRED" if preferred else "INFORMATIONAL"
    )
    return ModalVerdict(level, required + preferred, bool(required and preferred))
