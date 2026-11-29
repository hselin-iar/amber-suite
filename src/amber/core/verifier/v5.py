"""V5 hook: judgment claims go to the reviewer/checker (DOC3-overall §3.4).

Only the hook lives here. `verify()` never calls it and specialists never call it inline: the
coordinator routes judgment claims to the reviewer (A10) or the CPU checker through this hook.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from amber.core.contract.evidence import Evidence

__all__ = ["V5Hook", "clear_v5_hook", "register_v5_hook", "v5_hook"]

V5Hook = Callable[[str, list[Evidence]], Any]
"""(claim statement, cited evidence) -> the reviewer's or checker's judgment."""

_hook: V5Hook | None = None


def register_v5_hook(hook: V5Hook) -> None:
    global _hook
    if _hook is not None and _hook is not hook:
        raise ValueError("a V5 hook is already registered")
    _hook = hook


def v5_hook() -> V5Hook | None:
    return _hook


def clear_v5_hook() -> None:
    """Tests only."""
    global _hook
    _hook = None
