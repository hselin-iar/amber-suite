"""Check stored source text against configured quarantine patterns."""

import re
from collections.abc import Mapping, Sequence
from typing import Literal

type Signal = Literal[
    "instruction_like", "ranking_request", "hidden", "off_page", "white_on_white", "tiny_text"
]


def scan_page(
    text: str,
    patterns: Mapping[Signal, Sequence[str]],
    hidden: Sequence[Signal] = (),
) -> Signal | None:
    if hidden:
        return hidden[0]
    for kind, expressions in patterns.items():
        if any(re.search(pattern, text, flags=re.IGNORECASE) for pattern in expressions):
            return kind
    return None
