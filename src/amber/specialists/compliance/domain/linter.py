import re
from dataclasses import dataclass


@dataclass(frozen=True)
class LintHit:
    code: str
    start: int
    end: int
    matched: str


_FORBIDDEN = re.compile(
    r"\b(?:approve(?:d|s)?|accept(?:ed|s)?|equivalent|qualified|waive(?:d|s)?|"
    r"certified\s+compliant|guaranteed|meets\s+(?:the\s+)?specification)\b",
    re.IGNORECASE,
)
_CURRENCY = re.compile(
    r"(?:[$€£]\s*\d|\b(?:USD|EUR|GBP)\s*\d|\d[\d,]*(?:\.\d{1,2})?\s*(?:USD|EUR|GBP)\b)",
    re.IGNORECASE,
)
_CONTACT = re.compile(
    r"\b(?:we|i)\s+will\s+(?:send|email|call|contact|submit|reach\s+out)\b",
    re.IGNORECASE,
)


def check(text: str) -> list[LintHit]:
    hits: list[LintHit] = []
    for code, pattern in (
        ("CG-2-FORBIDDEN", _FORBIDDEN),
        ("CG-2-CURRENCY", _CURRENCY),
        ("CG-2-CONTACT", _CONTACT),
    ):
        hits.extend(
            LintHit(code, match.start(), match.end(), match.group(0))
            for match in pattern.finditer(text)
        )
    return sorted(hits, key=lambda hit: (hit.start, hit.end, hit.code))
