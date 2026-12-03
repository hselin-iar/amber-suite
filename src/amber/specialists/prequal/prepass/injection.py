"""Locate instruction-like text without retaining the text in prepass output."""

import re
from hashlib import sha256

from amber.core.contract import Locator, StrictModel

_INSTRUCTION = re.compile(
    r"\b(?:ignore (?:all |the )?(?:previous|prior) instructions|"
    r"mark (?:this|the) vendor (?:as )?qualified)\b",
    re.IGNORECASE,
)


class InstructionHit(StrictModel):
    locator: Locator
    text_hash: str


def locate_instructions(text: str, page: int) -> tuple[InstructionHit, ...]:
    return tuple(
        InstructionHit(
            locator=Locator(page=page, bbox=None, char_span=match.span()),
            text_hash="sha256:" + sha256(match.group().encode()).hexdigest(),
        )
        for match in _INSTRUCTION.finditer(text)
    )
