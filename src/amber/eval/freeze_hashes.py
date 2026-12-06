"""Freeze hashes for the pre-registration file (DOC4 open item "Location of the freeze-hash
script"; C14 and B11 call it, never copy it).

`python -m amber.eval.freeze_hashes [--specialist <folder> ...]` prints one line per frozen input,
`<sha256 hex>  <kind>  <repo-relative path>`, in a fixed order: per specialist (all when none is
named) its prompt directory `src/amber/specialists/<folder>/prompts`, its rule pack
`config/rulepacks/<folder>.yaml`, and for lead_time `config/lead_time/pool_method.yaml`.

A file hash is the sha256 of its bytes. A directory hash is the sha256 of one
`<relative posix path>\\0<file sha256>\\n` line per regular file, sorted by path, so it covers
names and contents and not file times or creation order; `__pycache__` directories are build
output and left out. A missing input, an empty directory or a symlink is an error (exit 2,
nothing printed): an input is never skipped.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal, TextIO

from amber.core.wiring import CONFIG_ROOT

__all__ = [
    "SPECIALIST_FOLDERS",
    "FreezeInputMissing",
    "FrozenInput",
    "Roots",
    "freeze_hashes",
    "main",
]

SPECIALIST_FOLDERS: Final = (
    "bid_leveling",
    "compliance",
    "schedule_risk",
    "lead_time",
    "prequal",
    "product_discovery",
    "vendor_discovery",
    "reviewer",
)
"""The `src/amber/specialists/<folder>` names (AGENTS.md `tasks/<folder>.py` list, less
`deployment`, which has no specialist prompt directory)."""

Kind = Literal["prompts", "rulepack", "pool_method"]

_EXTRA: Final[dict[str, tuple[tuple[Kind, tuple[str, ...]], ...]]] = {
    "lead_time": (("pool_method", ("lead_time", "pool_method.yaml")),),
}
"""Config files frozen with a specialist, relative to the config root."""

_SKIP_DIRS: Final = frozenset({"__pycache__"})


class FreezeInputMissing(FileNotFoundError):
    """An input to freeze is missing, empty or a symlink."""


@dataclass(frozen=True)
class Roots:
    specialists: Path
    config: Path

    @property
    def repo(self) -> Path:
        return self.config.parent


DEFAULT_ROOTS: Final = Roots(
    specialists=Path(__file__).resolve().parents[1] / "specialists", config=CONFIG_ROOT
)


@dataclass(frozen=True)
class FrozenInput:
    kind: Kind
    path: str
    """Relative to the repo root (the config root's parent), posix separators."""
    sha256: str


def _file_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _rel(path: Path, roots: Roots) -> str:
    try:
        return path.relative_to(roots.repo).as_posix()
    except ValueError:
        return path.as_posix()


def _hash_file(path: Path, roots: Roots) -> str:
    rel = _rel(path, roots)
    if path.is_symlink():
        raise FreezeInputMissing(f"{rel} is a symlink")
    if not path.is_file():
        raise FreezeInputMissing(f"{rel} is missing")
    return _file_sha(path)


def _hash_dir(path: Path, roots: Roots) -> str:
    rel = _rel(path, roots)
    if path.is_symlink():
        raise FreezeInputMissing(f"{rel} is a symlink")
    if not path.is_dir():
        raise FreezeInputMissing(f"{rel} is missing")
    lines: list[str] = []
    for item in path.rglob("*"):
        inner = item.relative_to(path)
        if _SKIP_DIRS.intersection(inner.parts):
            continue
        if item.is_symlink():
            raise FreezeInputMissing(f"{rel}/{inner.as_posix()} is a symlink")
        if item.is_file():
            lines.append(f"{inner.as_posix()}\0{_file_sha(item)}\n")
    if not lines:
        raise FreezeInputMissing(f"{rel} has no files")
    return hashlib.sha256("".join(sorted(lines)).encode("utf-8")).hexdigest()


def freeze_hashes(
    specialists: Sequence[str] | None = None, roots: Roots = DEFAULT_ROOTS
) -> list[FrozenInput]:
    """The frozen inputs of `specialists` (every folder when None), in output order. Raises
    `FreezeInputMissing` on the first gap and ValueError for an unknown folder."""
    names = list(SPECIALIST_FOLDERS if specialists is None else specialists)
    unknown = [n for n in names if n not in SPECIALIST_FOLDERS]
    if unknown:
        raise ValueError(f"unknown specialist folder(s): {', '.join(unknown)}")
    rows: list[FrozenInput] = []
    for name in dict.fromkeys(names):
        prompts = roots.specialists / name / "prompts"
        rows.append(FrozenInput("prompts", _rel(prompts, roots), _hash_dir(prompts, roots)))
        pack = roots.config / "rulepacks" / f"{name}.yaml"
        rows.append(FrozenInput("rulepack", _rel(pack, roots), _hash_file(pack, roots)))
        for kind, parts in _EXTRA.get(name, ()):
            extra = roots.config.joinpath(*parts)
            rows.append(FrozenInput(kind, _rel(extra, roots), _hash_file(extra, roots)))
    return rows


def main(
    argv: Sequence[str] | None = None,
    *,
    roots: Roots = DEFAULT_ROOTS,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    parser = argparse.ArgumentParser(prog="python -m amber.eval.freeze_hashes")
    parser.add_argument(
        "--specialist",
        action="append",
        choices=SPECIALIST_FOLDERS,
        help="specialist folder to freeze (repeatable; default: every specialist)",
    )
    args = parser.parse_args(argv)
    try:
        rows = freeze_hashes(args.specialist, roots)
    except (FreezeInputMissing, ValueError) as exc:
        err.write(f"freeze_hashes: {exc}\n")
        return 2
    out.writelines(f"{r.sha256}  {r.kind}  {r.path}\n" for r in rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
