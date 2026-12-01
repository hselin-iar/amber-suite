"""Synthetic names with a `SYN-` prefix, screened against registry snapshots (DOC3 §3.11).

Names come from Faker seeded per call (`seed_instance` with a `seed.derive_seed` value), so a
name is a pure function of `(kind, seed, *labels)` and the snapshots. A draw whose normalised
form matches a registry row is rejected and re-drawn under the next attempt label, which is
itself deterministic. Faker is imported lazily: it is an optional `gen` dependency.
"""

from __future__ import annotations

import csv
import functools
import re
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from amber.generator.seed import derive_seed

if TYPE_CHECKING:
    from faker import Faker

__all__ = [
    "DEFAULT_SNAPSHOTS",
    "NAME_COLUMNS",
    "PREFIX",
    "NameKind",
    "company_name",
    "make_name",
    "model_number",
    "normalise",
    "person_name",
    "product_name",
    "screen",
]

PREFIX = "SYN-"
NameKind = Literal["company", "product", "person", "model_number"]
NAME_COLUMNS = frozenset({"name", "legal_name", "company_name", "entity_name"})
"""Registry columns that hold an entity name (prequal's snapshot calls it `entity_name`)."""

_REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_SNAPSHOTS: tuple[Path, ...] = tuple(
    p
    for p in (
        _REPO_ROOT / "fixtures/prequal/synthetic_registry.csv",
        _REPO_ROOT / "fixtures/vendor_discovery/synthetic_registry.csv",
    )
    if p.is_file()
)
_MAX_ATTEMPTS = 100
_MODEL_LETTERS = "ABCDEFGHJKLMNPRSTUVWXYZ"
_PRODUCT_LINES = ("Series", "Line", "Pro", "Max", "Plus", "Compact")


def normalise(name: str) -> str:
    """Casefold, drop the `SYN-` prefix, remove every non-alphanumeric run."""
    folded = name.casefold().removeprefix(PREFIX.casefold())
    return re.sub(r"[\W_]+", "", folded)


def _registry_names(snapshot_paths: Sequence[Path]) -> frozenset[str]:
    names: set[str] = set()
    for path in snapshot_paths:
        with path.open(newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            columns = [c for c in reader.fieldnames or () if c in NAME_COLUMNS]
            for row in reader:
                names.update(normalise(row[c]) for c in columns if row[c])
    return frozenset(names)


def screen(names: Iterable[str], snapshot_paths: Sequence[Path] | None = None) -> list[str]:
    """Keep the names whose normalised form matches no name column of the registry snapshots."""
    taken = _registry_names(DEFAULT_SNAPSHOTS if snapshot_paths is None else snapshot_paths)
    return [n for n in names if normalise(n) not in taken]


@functools.cache
def _faker() -> Faker:
    from faker import Faker

    return Faker("en_US")


def _draw(kind: NameKind, fake: Faker) -> str:
    match kind:
        case "company":
            return fake.company()
        case "person":
            return fake.name()
        case "product":
            line = fake.random_element(_PRODUCT_LINES)
            return f"{fake.word().capitalize()} {line} {fake.random_int(100, 999)}"
        case "model_number":
            return fake.bothify("??-####", letters=_MODEL_LETTERS)


def make_name(
    kind: NameKind, seed: int, *labels: str, snapshot_paths: Sequence[Path] | None = None
) -> str:
    """A `SYN-` name for `(kind, seed, *labels)` that passes `screen`; re-drawn on collision."""
    taken = _registry_names(DEFAULT_SNAPSHOTS if snapshot_paths is None else snapshot_paths)
    fake = _faker()
    for attempt in range(_MAX_ATTEMPTS):
        fake.seed_instance(derive_seed(seed, "names", kind, *labels, str(attempt)))
        candidate = PREFIX + _draw(kind, fake)
        if normalise(candidate) not in taken:
            return candidate
    raise ValueError(f"no unscreened {kind} name after {_MAX_ATTEMPTS} draws (seed {seed})")


def company_name(seed: int, *labels: str, snapshot_paths: Sequence[Path] | None = None) -> str:
    return make_name("company", seed, *labels, snapshot_paths=snapshot_paths)


def product_name(seed: int, *labels: str, snapshot_paths: Sequence[Path] | None = None) -> str:
    return make_name("product", seed, *labels, snapshot_paths=snapshot_paths)


def person_name(seed: int, *labels: str, snapshot_paths: Sequence[Path] | None = None) -> str:
    return make_name("person", seed, *labels, snapshot_paths=snapshot_paths)


def model_number(seed: int, *labels: str, snapshot_paths: Sequence[Path] | None = None) -> str:
    return make_name("model_number", seed, *labels, snapshot_paths=snapshot_paths)
