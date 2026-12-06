"""Deterministic SYN-DC1-GEN hero package composer (DOC3-overall §3.11, DOC4 A14)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from amber.generator.hero.syn_dc1_gen import (
        HERO_COMPONENTS,
        HERO_DESCRIPTION,
        HERO_GAPS,
        HERO_GENERATOR_VERSION,
        HERO_PACKAGE_ID,
        HERO_SEED,
        HERO_STATUS,
        HERO_UFGS_SECTIONS,
        HeroCaseEntry,
        HeroComponentSpec,
        HeroDocumentEntry,
        HeroManifest,
        HeroProvenance,
        generate_hero_package,
    )

__all__ = [
    "HERO_COMPONENTS",
    "HERO_DESCRIPTION",
    "HERO_GAPS",
    "HERO_GENERATOR_VERSION",
    "HERO_PACKAGE_ID",
    "HERO_SEED",
    "HERO_STATUS",
    "HERO_UFGS_SECTIONS",
    "HeroCaseEntry",
    "HeroComponentSpec",
    "HeroDocumentEntry",
    "HeroManifest",
    "HeroProvenance",
    "generate_hero_package",
]


def __getattr__(name: str) -> Any:
    if name not in __all__:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from amber.generator.hero import syn_dc1_gen

    return getattr(syn_dc1_gen, name)
