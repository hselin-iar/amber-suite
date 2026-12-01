"""Versioned synonym list loader (DOC3 §P.1, §P.3.3 BL-11)."""

from __future__ import annotations

from pathlib import Path

from amber.specialists.bid_leveling.config import SynonymEntry, load_bl_config

__all__ = ["load_synonyms"]


def load_synonyms(config_dir: str | Path) -> dict[str, SynonymEntry]:
    """Return validated taxonomy-code -> SynonymEntry map from `synonyms.yaml`."""
    return load_bl_config(config_dir).synonyms
