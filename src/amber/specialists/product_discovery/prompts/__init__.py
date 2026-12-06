"""Versioned agent prompts for product_discovery (DOC3 §P.4, DOC4 C8)."""

from __future__ import annotations

from pathlib import Path

from amber.core.agent import PromptRegistry

PROMPTS_V1_DIR = Path(__file__).resolve().parent / "v1"
PD_PROMPTS = PromptRegistry(PROMPTS_V1_DIR)

__all__ = ["PD_PROMPTS", "PROMPTS_V1_DIR"]
