"""Hash-committed pre-registration (DOC2 §2.9, DOC1 F13 / bet E).

`config/eval/prereg.yaml` holds the metrics, headlines, ablations and decision rules, written
before any sealed result exists. `freeze()` writes its canonical sha256 to `prereg.lock`, which is
committed. A sealed run needs the lock and a matching hash (`splits.sealed_access`), so the
protocol cannot change after a result is seen; a change is a new `version`, frozen again.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field

from amber.core.contract.base import StrictModel
from amber.core.wiring import CONFIG_ROOT

__all__ = [
    "PREREG_LOCK",
    "PREREG_PATH",
    "Preregistration",
    "committed_hash",
    "current_hash",
    "freeze",
    "load",
]

PREREG_PATH = CONFIG_ROOT / "eval" / "prereg.yaml"
PREREG_LOCK = CONFIG_ROOT / "eval" / "prereg.lock"


class Metric(StrictModel):
    name: str
    specialist: str
    """`*` for every specialist."""
    direction: Literal["higher", "lower", "zero"]
    headline: bool = False
    target: float | None = None
    basis: str = Field(min_length=1)


class AblationPlan(StrictModel):
    id: str = Field(pattern=r"^A[0-9]$|^A-[A-Z]{2}[0-9]+$")
    priority: Literal["must", "should"]
    question: str
    decision_rule: str
    basis: str = Field(min_length=1)


class Preregistration(StrictModel):
    version: int = Field(ge=1)
    repeats: int = Field(ge=1, le=5)
    primary_split: Literal["sealed"] = "sealed"
    metrics: list[Metric]
    ablations: list[AblationPlan]
    notes: list[str] = Field(default_factory=list[str])


def load(path: Path = PREREG_PATH) -> Preregistration:
    return Preregistration.model_validate(yaml.safe_load(path.read_text()))


def current_hash(path: Path = PREREG_PATH) -> str:
    canonical = json.dumps(
        load(path).model_dump(mode="json"), sort_keys=True, separators=(",", ":")
    )
    return "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()


def committed_hash(lock: Path = PREREG_LOCK) -> str | None:
    return lock.read_text().strip() if lock.exists() else None


def freeze(path: Path = PREREG_PATH, lock: Path = PREREG_LOCK) -> str:
    """Write the lock. Refuses to overwrite a different committed hash: bump `version` and
    record why in `notes` instead of editing a frozen protocol in place."""
    digest = current_hash(path)
    old = committed_hash(lock)
    if old is not None and old != digest:
        raise ValueError(f"prereg already frozen at {old}; remove the lock only in a reviewed PR")
    lock.write_text(digest + "\n")
    return digest
