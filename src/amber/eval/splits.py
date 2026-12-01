"""Splits, locked by hash; the sealed split behind an explicit flag (DOC3-overall §3.11).

`config/eval/splits.yaml` lists, per split, the families and seeds that make it. Cases are
regenerated from that list and their `case_set_hash` must equal `splits.lock.json`; a drift (a
family or renderer changed) fails instead of silently scoring different cases.

Why `make eval` cannot read the sealed split: `materialise("sealed")` needs a `SealedAccess`,
and `sealed_access()` only returns one when the caller passes the explicit flag AND the hash of
the committed pre-registration (`prereg.lock`), which must equal the current prereg file.
`make eval` passes neither; only `make eval-sealed` does.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import Field

from amber.core.contract.base import StrictModel
from amber.core.wiring import CONFIG_ROOT
from amber.eval import prereg
from amber.generator.case import Case, Split, canonical_bytes
from amber.generator.families import get_family, load_families

__all__ = [
    "SPLITS_PATH",
    "SealedAccess",
    "SealedSplitRefused",
    "SplitDrift",
    "case_hash",
    "case_set_hash",
    "lock_path_for",
    "lock_split",
    "materialise",
    "parse_seeds",
    "sealed_access",
]

SPLITS_PATH = CONFIG_ROOT / "eval" / "splits.yaml"


class SealedSplitRefused(PermissionError):
    pass


class SplitDrift(RuntimeError):
    pass


class FamilyRef(StrictModel):
    family: str
    seeds: str = Field(pattern=r"^\d+(-\d+)?(,\d+(-\d+)?)*$")
    params: dict[str, object] = Field(default_factory=dict[str, object])


class SplitConfig(StrictModel):
    version: int
    splits: dict[Split, list[FamilyRef]]


@dataclass(frozen=True)
class SealedAccess:
    prereg_hash: str


def sealed_access(
    *,
    explicit_flag: bool,
    prereg_hash: str | None,
    prereg_path: Path = prereg.PREREG_PATH,
    prereg_lock: Path = prereg.PREREG_LOCK,
) -> SealedAccess:
    if not explicit_flag:
        raise SealedSplitRefused("the sealed split needs the explicit flag (make eval-sealed)")
    committed = prereg.committed_hash(prereg_lock)
    if committed is None:
        raise SealedSplitRefused("no committed pre-registration (prereg.lock); freeze it first")
    if prereg_hash != committed:
        raise SealedSplitRefused("PREREG_HASH does not match the committed pre-registration")
    if prereg.current_hash(prereg_path) != committed:
        raise SealedSplitRefused("prereg.yaml changed after it was frozen; bump its version")
    return SealedAccess(prereg_hash=committed)


def parse_seeds(spec: str) -> list[int]:
    seeds: list[int] = []
    for part in spec.split(","):
        lo, _, hi = part.partition("-")
        seeds.extend(range(int(lo), int(hi or lo) + 1))
    return seeds


def case_hash(case: Case) -> str:
    h = hashlib.sha256()
    h.update(canonical_bytes(case.model_dump(mode="json", exclude={"documents"})))
    for doc in sorted(case.documents, key=lambda d: d.file_name):
        h.update(doc.file_name.encode() + b"\0" + doc.content)
    return "sha256:" + h.hexdigest()


def case_set_hash(cases: Sequence[Case]) -> str:
    lines = sorted(f"{c.case_id} {case_hash(c)}" for c in cases)
    return "sha256:" + hashlib.sha256("\n".join(lines).encode()).hexdigest()


def _config(path: Path) -> SplitConfig:
    return SplitConfig.model_validate(yaml.safe_load(path.read_text()))


def lock_path_for(config_path: Path) -> Path:
    return config_path.with_name(config_path.stem + ".lock.json")


def _generate(split: Split, config: SplitConfig) -> list[Case]:
    load_families()
    cases: list[Case] = []
    refs = config.splits.get(split, [])
    if not refs:
        raise SplitDrift(f"split {split} lists no families yet")
    for ref in refs:
        family = get_family(ref.family)
        params = family.params_model.model_validate({**ref.params, "split": split})
        cases.extend(family.generate(seed, params) for seed in parse_seeds(ref.seeds))
    ids = [c.case_id for c in cases]
    if len(ids) != len(set(ids)):
        raise SplitDrift(f"duplicate case ids in split {split}")
    return cases


def _lock(path: Path) -> dict[str, str]:
    return json.loads(path.read_text()) if path.exists() else {}


def materialise(
    split: Split,
    *,
    access: SealedAccess | None = None,
    specialist: str | None = None,
    config_path: Path = SPLITS_PATH,
) -> tuple[list[Case], str]:
    """Return (cases, case_set_hash) for `split`, refusing sealed without access."""
    if split == "sealed" and access is None:
        raise SealedSplitRefused("the sealed split is readable only through make eval-sealed")
    every = _generate(split, _config(config_path))
    digest = case_set_hash(every)
    locked = _lock(lock_path_for(config_path)).get(split)
    if locked is None:
        raise SplitDrift(
            f"split {split} has no lock; run `python -m amber.eval lock --split {split}`"
        )
    if locked != digest:
        raise SplitDrift(f"split {split} drifted: lock {locked}, generated {digest}")
    chosen = every if specialist is None else [c for c in every if c.specialist == specialist]
    return chosen, digest


def lock_split(split: Split, *, config_path: Path = SPLITS_PATH) -> str:
    """Record the split's hash. The sealed split is locked by the same command, which generates
    but never prints or writes its cases."""
    lock_path = lock_path_for(config_path)
    digest = case_set_hash(_generate(split, _config(config_path)))
    lock = _lock(lock_path)
    lock[split] = digest
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_text(json.dumps(lock, sort_keys=True, indent=2) + "\n")
    return digest
