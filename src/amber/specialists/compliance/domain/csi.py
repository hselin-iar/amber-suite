import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class OutlineNode:
    kind: str
    heading: str
    page: int


@dataclass(frozen=True)
class RefStd:
    org: str
    designation: str
    edition_printed: str | None
    title: str | None


_PART = re.compile(r"^\s*PART\s+([123])\b", re.IGNORECASE)
_ARTICLE = re.compile(r"^\s*(\d+\.\d+(?:\.\d+)?)\b")
_SECTION_SEPARATORS = re.compile(r"[\s-]+")
_REFERENCE = re.compile(
    r"(?P<org>ASTM|ANSI|IEEE|UL|NFPA|NEMA|ISO|IEC|EGSA)\s+"
    r"(?P<designation>[A-Z0-9][A-Z0-9./:-]*)(?:\s*,?\s*(?:Ed\.?|Edition)\s*"
    r"(?P<edition>\d{4}(?:/\d{4})?))?(?:\s*[-:]\s*(?P<title>[^;\n]+))?",
    re.IGNORECASE,
)


def outline(pages: list[dict[str, Any]]) -> list[OutlineNode]:
    nodes: list[OutlineNode] = []
    for page in pages:
        page_number = int(page["page"])
        for line in str(page["text"]).splitlines():
            part = _PART.match(line)
            article = _ARTICLE.match(line)
            if part:
                nodes.append(OutlineNode("part", line.strip(), page_number))
            elif article:
                nodes.append(OutlineNode("article", line.strip(), page_number))
    return nodes


def parse_references(text: str) -> list[RefStd]:
    references: list[RefStd] = []
    for match in _REFERENCE.finditer(text):
        references.append(
            RefStd(
                org=match.group("org").upper(),
                designation=match.group("designation"),
                edition_printed=match.group("edition"),
                title=match.group("title").strip() if match.group("title") else None,
            )
        )
    return references


def normalize_section(section: str) -> str:
    digits = re.sub(r"\D", "", section)
    if len(digits) != 6:
        raise ValueError(f"MasterFormat section must contain six digits: {section!r}")
    return " ".join((digits[:2], digits[2:4], digits[4:]))
