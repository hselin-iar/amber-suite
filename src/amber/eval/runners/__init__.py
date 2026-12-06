"""Eval runners per specialist (DOC4 B8, SP7).

Importing this package or any `amber.eval.scorers.<folder>` module registers the Track B
specialist runners (`spec_submittal_compliance`, `schedule_delivery_risk`, `bid_leveling`).
"""

from __future__ import annotations

import importlib
import pkgutil

__all__ = ["load_runners"]


def load_runners() -> None:
    """Import every runner module under `amber.eval.runners`."""
    for mod in pkgutil.iter_modules(__path__):
        if not mod.name.startswith("_"):
            importlib.import_module(f"{__name__}.{mod.name}")
