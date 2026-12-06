"""Versioned prompts and few-shot examples for lead_time_prediction (DOC3 §P.4, DOC4 C8)."""

from __future__ import annotations

import json
from pathlib import Path

from amber.core.agent import PromptRegistry

PROMPTS_V1_DIR = Path(__file__).resolve().parent / "v1"
FEWSHOT_DIR = PROMPTS_V1_DIR / "fewshot"
LT_PROMPTS = PromptRegistry(PROMPTS_V1_DIR)


def load_fewshot(name: str) -> dict[str, object]:
    """Load one synthetic few-shot example by stem or filename."""
    filename = name if name.endswith(".json") else f"{name}.json"
    return json.loads((FEWSHOT_DIR / filename).read_text(encoding="utf-8"))


__all__ = ["FEWSHOT_DIR", "LT_PROMPTS", "PROMPTS_V1_DIR", "load_fewshot"]
