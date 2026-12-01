"""Versioned neutral clarification question templates (DOC3 §P.3.3, §P.4)."""

from __future__ import annotations

from amber.specialists.bid_leveling.config import BlConfig

__all__ = ["render_template"]


def render_template(cfg: BlConfig, issue_kind: str, **fields: str) -> str:
    """Render configured template for `issue_kind` without any other bidder facts."""
    entry = cfg.clarify_templates.get(issue_kind)
    if entry is None:
        raise KeyError(f"unknown clarify template kind: {issue_kind!r}")
    return entry.text.format(**fields)
