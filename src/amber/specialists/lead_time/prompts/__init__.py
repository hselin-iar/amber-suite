"""Versioned prompts for lead_time_prediction (DOC3 §P.4, DOC4 C13)."""

from __future__ import annotations

from pathlib import Path

from amber.core.agent import PromptRegistry

PROMPTS_V1_DIR = Path(__file__).resolve().parent / "v1"
LT_PROMPTS = PromptRegistry(PROMPTS_V1_DIR)

__all__ = ["LT_PROMPTS", "PROMPTS_V1_DIR"]
