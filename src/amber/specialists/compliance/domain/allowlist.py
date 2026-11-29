from pathlib import Path

import yaml
from pydantic import Field

from amber.core.contract.tasks.compliance import StrictModel


class StandardEntry(StrictModel):
    designation: str
    organization: str
    editions: list[str] = Field(default_factory=list)
    source: str


class StandardAllowlist(StrictModel):
    entries: list[StandardEntry]
    version: str


def standard(
    designation: str, entries: list[StandardEntry], spec_references: list[StandardEntry] | None = None
) -> StandardEntry | None:
    normalized = _normalize(designation)
    for entry in [*(spec_references or []), *entries]:
        if _normalize(entry.designation) == normalized:
            return entry
    return None


def load(path: str | Path) -> StandardAllowlist:
    document = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ValueError("standards allowlist must be a mapping")
    return StandardAllowlist.model_validate(document)


def _normalize(value: str) -> str:
    return " ".join(value.casefold().split())
