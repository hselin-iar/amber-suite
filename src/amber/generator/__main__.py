"""`python -m amber.generator` (used by `make gen`): write cases for one family or all.

The sealed split is refused unless `--sealed-ok` is passed; only `make eval-sealed`'s path
passes it (AP-22: sealed cases are never generated during tuning).
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from pathlib import Path

from amber.generator.case import Family, write_case
from amber.generator.families import all_families, get_family, load_families

__all__ = ["main", "parse_seeds"]

_SEED_PART = re.compile(r"^(\d+)(?:-(\d+))?$")


def parse_seeds(text: str) -> list[int]:
    """`0-39`, `7` or `1,3,5-8` -> sorted unique seeds."""
    seeds: set[int] = set()
    for part in text.split(","):
        match = _SEED_PART.match(part.strip())
        if match is None:
            raise ValueError(f"bad seed spec {part!r} in {text!r} (use N, N-M or a comma list)")
        lo = int(match.group(1))
        hi = int(match.group(2)) if match.group(2) is not None else lo
        if hi < lo:
            raise ValueError(f"bad seed range {part!r}: end before start")
        seeds.update(range(lo, hi + 1))
    return sorted(seeds)


def _seeds_arg(text: str) -> list[int]:
    try:
        return parse_seeds(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m amber.generator", description=__doc__)
    p.add_argument("--family", required=True, help="family name, or 'all'")
    p.add_argument("--split", required=True, choices=["dev", "adversarial", "ood", "sealed"])
    p.add_argument("--seeds", required=True, type=_seeds_arg, help="e.g. 0-39 or 1,3,5")
    p.add_argument("--out", required=True, type=Path, help="cases root, e.g. cases/")
    p.add_argument("--sealed-ok", action="store_true", help="allow --split sealed")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    split: str = args.split
    seeds: list[int] = args.seeds
    out: Path = args.out
    if split == "sealed" and not args.sealed_ok:
        print(
            "refusing --split sealed without --sealed-ok (make eval-sealed only)", file=sys.stderr
        )
        return 2
    load_families()
    try:
        chosen: list[Family] = all_families() if args.family == "all" else [get_family(args.family)]
    except KeyError as exc:
        print(f"error: {exc.args[0]}", file=sys.stderr)
        return 2
    for family in chosen:
        params = family.params_model.model_validate({"split": split})
        for seed in seeds:
            case = family.generate(seed, params)
            if case.split != split:
                print(
                    f"error: family {family.name!r} returned split {case.split!r} for {split!r}",
                    file=sys.stderr,
                )
                return 1
            path = write_case(case, out)
            print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
