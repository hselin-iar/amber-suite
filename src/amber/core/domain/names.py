"""Company-name normalisation and matching (DOC3-prequalification, DOC3-vendor_discovery CR-01).

One implementation for prequal and vendor discovery, so both agree on a pair. The legal-suffix
table in `config/shared/legal_suffixes.yaml` takes precedence over cleanco.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from functools import cache
from pathlib import Path
from typing import Final, Literal

import yaml
from cleanco import basename as _cleanco_basename  # pyright: ignore[reportMissingTypeStubs]
from rapidfuzz import fuzz

__all__ = [
    "LegalSuffixRow",
    "LegalSuffixTable",
    "NameMatch",
    "NameParts",
    "load_legal_suffixes",
    "name_match",
    "normalise_company_name",
    "split_name",
]

_DEFAULT_PATH: Final = Path(__file__).resolve().parents[4] / "config/shared/legal_suffixes.yaml"


@dataclass(frozen=True, slots=True)
class LegalSuffixRow:
    suffix: str
    form: str
    basis: str


@dataclass(frozen=True, slots=True)
class LegalSuffixTable:
    version: str
    rows: tuple[LegalSuffixRow, ...]


@dataclass(frozen=True, slots=True)
class NameMatch:
    score: Decimal
    normalised_a: str
    normalised_b: str
    basis: Literal["name"] = "name"


@dataclass(frozen=True, slots=True)
class NameParts:
    core: str
    legal_form: str | None
    aliases: tuple[str, ...]
    normaliser_version: str


@cache
def _load(path: Path) -> LegalSuffixTable:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    version = str(data["version"])
    rows: list[LegalSuffixRow] = []
    for item in data["suffixes"]:
        basis = str(item.get("basis") or "").strip()
        if not basis:
            raise ValueError(f"legal_suffixes row without basis: {item!r}")
        rows.append(LegalSuffixRow(str(item["suffix"]), str(item["form"]), basis))
    return LegalSuffixTable(version, tuple(rows))


def load_legal_suffixes(path: Path | None = None) -> LegalSuffixTable:
    """Load (and cache) the suffix table; the default is the repo's shared config file."""
    return _load((path or _DEFAULT_PATH).resolve())


_DROP: Final = re.compile(r"[.'\u2019`]")
_DBA: Final = re.compile(
    r"(?<!\w)(?:d\s*/\s*b\s*/\s*a|d\.\s*b\.\s*a\.?|dba|t\s*/\s*a)(?!\w)", re.IGNORECASE
)


def _clean(text: str, *, keep_hyphen: bool) -> str:
    out = unicodedata.normalize("NFKC", text).casefold()
    out = unicodedata.normalize("NFKC", out).replace("&", " and ")
    out = _DROP.sub("", out)
    pattern = r"[^\w\s-]|_" if keep_hyphen else r"[^\w\s]|_"
    out = re.sub(pattern, " ", out)
    out = " ".join(out.split())
    if keep_hyphen:
        out = " ".join(t.strip("-") for t in out.split() if t.strip("-"))
    return out


def _strip_once(name: str, table: LegalSuffixTable) -> tuple[str, str] | None:
    """Remove one trailing legal form: our table first, then cleanco. None if none matched."""
    tokens = name.split()
    for row in sorted(table.rows, key=lambda r: -len(r.suffix.split())):
        k = len(row.suffix.split())
        if len(tokens) > k and tokens[-k:] == row.suffix.split():
            return " ".join(tokens[:-k]), row.form
    stripped = " ".join(_cleanco_basename(name).split())
    if stripped and stripped != name and name.startswith(stripped + " "):
        return stripped, name[len(stripped) :].strip()
    return None


def _strip_legal(name: str, table: LegalSuffixTable) -> tuple[str, str | None]:
    legal: str | None = None
    while (hit := _strip_once(name, table)) is not None:
        name, form = hit
        legal = form if legal is None else f"{form} {legal}"
    return name, legal


def normalise_company_name(name: str) -> str:
    """NFKC, casefold, `&` to `and`, punctuation strip, legal-suffix strip, whitespace collapse."""
    return _strip_legal(_clean(name, keep_hyphen=False), load_legal_suffixes())[0]


def name_match(a: str, b: str) -> NameMatch:
    """rapidfuzz token_set_ratio of the normalised names / 100, quantised to 0.01."""
    na, nb = normalise_company_name(a), normalise_company_name(b)
    score = (Decimal(repr(fuzz.token_set_ratio(na, nb))) / 100).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    return NameMatch(score=score, normalised_a=na, normalised_b=nb)


def _core(text: str, table: LegalSuffixTable) -> tuple[str, str | None]:
    cleaned = _clean(text, keep_hyphen=True)
    tokens = cleaned.split()
    if len(tokens) > 1 and tokens[0] == "the":
        cleaned = " ".join(tokens[1:])
    return _strip_legal(cleaned, table)


def split_name(raw: str) -> NameParts:
    """Split a raw vendor name into core, trailing legal form and `d/b/a` aliases."""
    table = load_legal_suffixes()
    first, *rest = _DBA.split(unicodedata.normalize("NFKC", raw))
    core, legal_form = _core(first, table)
    aliases = tuple(a for a in (_core(part, table)[0] for part in rest) if a)
    return NameParts(core, legal_form, aliases, table.version)
