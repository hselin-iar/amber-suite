"""Prompt registry and version/local-safe schema helpers for compliance (DOC3 §P.4)."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Literal

from pydantic import Field

from amber.core.agent import PromptRegistry
from amber.core.contract import OpenModel

__all__ = [
    "COMPLIANCE_PROMPTS",
    "PROMPTS_V1_DIR",
    "PROMPT_VERSION_FAMILY",
    "LocalClaimDraft",
    "LocalRequiredValue",
    "LocalRequirementDraft",
    "examples_hash",
]

PROMPT_VERSION_FAMILY = "sc-p-1.0"
PROMPTS_V1_DIR = Path(__file__).resolve().parent / "v1"

COMPLIANCE_PROMPTS = PromptRegistry(PROMPTS_V1_DIR)


def examples_hash() -> str:
    """Return SHA-256 hash over prompt examples directory for trace provenance (§P.4)."""
    h = hashlib.sha256()
    ex_dir = PROMPTS_V1_DIR / "examples"
    if ex_dir.is_dir():
        for path in sorted(ex_dir.glob("*.md")):
            h.update(path.name.encode("utf-8"))
            h.update(path.read_bytes())
    return h.hexdigest()


class LocalRequiredValue(OpenModel):
    """Constrained local-safe schema for RequiredValue (§P.4 line 1001)."""

    value_kind: Literal["number", "text", "range", "set"]
    number: float | None = None
    text: str | None = None
    lo: float | None = None
    hi: float | None = None
    items: list[str] = Field(default_factory=list)


class LocalRequirementDraft(OpenModel):
    source_kind: str
    section: str
    article: str
    span_evidence_id: str
    parent_evidence_id: str | None = None
    term: str
    parameter: str
    operator: str
    value: LocalRequiredValue
    unit: str | None = None
    obligation_word: str


class LocalClaimDraft(OpenModel):
    document_id: str
    evidence_id: str
    document_type: str
    maker: str | None = None
    model: str | None = None
    parameter: str
    value: LocalRequiredValue
    unit: str | None = None
    qualifier: str = "unstated"
    column_header: str | None = None
    is_assertion_only: bool = False
