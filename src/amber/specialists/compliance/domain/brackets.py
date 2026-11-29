import re
from dataclasses import dataclass


@dataclass(frozen=True)
class BracketHit:
    text: str
    start: int
    end: int
    kind: str


_BRACKET = re.compile(r"\[([^\]]*)\]")
_BLANK = re.compile(r"^(?:_{2,}|\s*)$")


def find(quote: str) -> list[BracketHit]:
    groups = list(_BRACKET.finditer(quote))
    hits: list[BracketHit] = []
    for index, match in enumerate(groups):
        content = match.group(1)
        kind: str | None = None
        if _BLANK.fullmatch(content):
            kind = "blank"
        elif index + 1 < len(groups) and not quote[match.end() : groups[index + 1].start()].strip():
            kind = "bracket_option"
        elif index > 0 and not quote[groups[index - 1].end() : match.start()].strip():
            kind = "bracket_option"
        if kind is not None:
            hits.append(BracketHit(match.group(0), match.start(), match.end(), kind))
    return hits
