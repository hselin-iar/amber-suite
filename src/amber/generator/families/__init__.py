"""Family registry: `families/<specialist>/<family>.py` ends with `register_family(FAMILY)`.

`load_families()` imports every module under this package so those registration lines run;
specialist tracks add families without touching this file.
"""

from __future__ import annotations

import importlib
import pkgutil

from amber.generator.case import Family

__all__ = ["all_families", "get_family", "load_families", "register_family", "unregister_family"]

_REGISTRY: dict[str, Family] = {}


def register_family(family: Family) -> Family:
    """Register `family` under its name; re-registering the same object is a no-op."""
    existing = _REGISTRY.get(family.name)
    if existing is not None and existing is not family:
        raise ValueError(f"family {family.name!r} is already registered by another object")
    _REGISTRY[family.name] = family
    return family


def unregister_family(name: str) -> None:
    _REGISTRY.pop(name, None)


def get_family(name: str) -> Family:
    try:
        return _REGISTRY[name]
    except KeyError:
        raise KeyError(f"unknown family {name!r} (registered: {sorted(_REGISTRY)})") from None


def all_families() -> list[Family]:
    return [_REGISTRY[name] for name in sorted(_REGISTRY)]


def load_families() -> None:
    """Import every `amber.generator.families.<specialist>.<module>`."""
    for info in pkgutil.walk_packages(__path__, prefix=f"{__name__}."):
        importlib.import_module(info.name)
