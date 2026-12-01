"""Check discovery text for prohibited claims."""

import re

FORBIDDEN_TERMS = (
    "qualified",
    "licensed",
    "approved",
    "best",
    "reliable",
    "recommended",
    "preferred",
    "trusted",
    "equivalent",
)
_PATTERN = re.compile(r"\b(?:" + "|".join(FORBIDDEN_TERMS) + r")\b", re.I)


def lint_neutral(text: str) -> list[str]:
    return [match.group().lower() for match in _PATTERN.finditer(text)]
