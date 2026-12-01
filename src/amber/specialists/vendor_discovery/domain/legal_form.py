"""Separate normalized company-name components with supplied suffixes."""

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass

from cleanco import basename  # pyright: ignore[reportMissingTypeStubs]


@dataclass(frozen=True)
class NameParts:
    core: str
    legal_form: str | None
    aliases: tuple[str, ...]
    normaliser_version: str


def _normalize(raw: str) -> str:
    normalized = unicodedata.normalize("NFKC", raw).casefold().replace("&", " and ")
    normalized = re.sub(r"[^\w\s-]|(?<!\w)-|-(?!\w)", " ", normalized)
    return " ".join(normalized.split())


def split_name(raw: str, suffixes: Mapping[str, str], *, version: str) -> NameParts:
    parts = re.split(r"\s+(?:d/b/a|dba|t/a)\s+", raw, flags=re.I)
    original = _normalize(parts[0]) or raw.strip()
    core = original.removeprefix("the ") or original
    legal_form = None
    for suffix in sorted(suffixes, key=len, reverse=True):
        prefix = core.removesuffix(" " + suffix)
        if prefix != core:
            core, legal_form = prefix, suffixes[suffix]
            break
    if legal_form is None:
        base = basename(core)
        if base and base != core and core.startswith(base + " "):
            legal_form, core = core[len(base) + 1 :], base
    aliases = tuple(dict.fromkeys(alias for part in parts[1:] if (alias := _normalize(part))))
    return NameParts(core, legal_form, aliases, version)
