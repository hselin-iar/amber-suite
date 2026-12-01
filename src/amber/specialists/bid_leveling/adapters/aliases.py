"""Index alias config loader (DOC3 §P.1, §P.5)."""

from __future__ import annotations

from pathlib import Path

from amber.specialists.bid_leveling.config import IndexAliasEntry, load_bl_config

__all__ = ["load_aliases"]


def load_aliases(config_dir: str | Path) -> dict[str, IndexAliasEntry]:
    """Return validated alias -> IndexAliasEntry map from `index_aliases.yaml`."""
    return load_bl_config(config_dir).index_aliases
