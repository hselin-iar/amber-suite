"""Normalize text and locate exact model tokens in stored evidence."""

import re
import unicodedata
from dataclasses import dataclass

_HYPHENS = dict.fromkeys((*range(0x2010, 0x2016), 0x2212), " ")
_TOKEN = re.compile(r"[^\W_]+")


@dataclass(frozen=True)
class TokenSpan:
    start: int
    end: int


def normalize_text(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().translate(_HYPHENS).split())


def find_model_span(text: str, model: str) -> TokenSpan | None:
    normalized = normalize_text(text)
    target = "".join(_TOKEN.findall(normalize_text(model)))
    if not target:
        return None
    tokens = list(_TOKEN.finditer(normalized))
    for start, first in enumerate(tokens):
        combined = ""
        previous_end = first.start()
        for index in range(start, len(tokens)):
            token = tokens[index]
            if any(
                character not in " -_./" for character in normalized[previous_end : token.start()]
            ):
                break
            combined += token.group()
            if combined == target:
                return TokenSpan(first.start(), token.end())
            if not target.startswith(combined):
                break
            previous_end = token.end()
    return None
