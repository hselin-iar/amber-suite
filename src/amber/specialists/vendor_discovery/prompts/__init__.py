"""Versioned agent prompts for vendor_discovery (DOC3 §P.4, DOC4 C8)."""

from __future__ import annotations

from pathlib import Path

from amber.core.agent import PromptRegistry

PROMPTS_V1_DIR = Path(__file__).resolve().parent / "v1"
VD_PROMPTS = PromptRegistry(PROMPTS_V1_DIR)

__all__ = ["PROMPTS_V1_DIR", "VD_PROMPTS"]
