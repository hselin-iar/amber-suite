"""Commitment vocabulary checks for generated language and task keys."""

import re
from collections.abc import Mapping, Sequence
from typing import cast
from unicodedata import normalize


def lint_commitment_words(text: str, words: Sequence[str]) -> tuple[str, ...]:
    folded = normalize("NFKC", text).casefold()
    return tuple(
        word
        for word in words
        if re.search(rf"(?<![^\W_]){re.escape(word.casefold())}(?![^\W_])", folded)
    )


def scan_task_keys(task: Mapping[str, object], words: Sequence[str]) -> tuple[str, ...]:
    hits: list[str] = []

    def visit(value: object, path: str) -> None:
        if isinstance(value, Mapping):
            for key, child in cast("Mapping[object, object]", value).items():
                if not isinstance(key, str):
                    continue
                pointer = path + "/" + key.replace("~", "~0").replace("/", "~1")
                if lint_commitment_words(key, words):
                    hits.append(pointer)
                visit(child, pointer)
        elif isinstance(value, list):
            for index, child in enumerate(cast("list[object]", value)):
                visit(child, f"{path}/{index}")

    visit(task, "")
    return tuple(hits)
