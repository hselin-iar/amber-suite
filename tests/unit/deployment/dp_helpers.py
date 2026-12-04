"""Shared helpers for the deployment unit tests: a writable copy of the shipped config and
synthetic policy decisions. Synthetic data only; no clock reads (`NOW` is fixed)."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from amber.core.contract.decisions import HumanDecision
from amber.core.contract.registries import DecisionKind

REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG = REPO_ROOT / "config"
NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
SHA = "sha256:" + "a" * 64


def copy_config(tmp: Path) -> Path:
    """Copy the deployment-relevant config into `tmp/config` and return that root."""
    root = tmp / "config"
    for sub in ("profiles", "deployment", "egress_manifests"):
        shutil.copytree(CONFIG / sub, root / sub)
    (root / "rulepacks").mkdir(parents=True)
    shutil.copy(CONFIG / "rulepacks" / "deployment.yaml", root / "rulepacks" / "deployment.yaml")
    return root


def read(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data


def write(path: Path, data: dict[str, Any]) -> None:
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def decision(
    decision_id: str,
    *,
    change_kind: str,
    subject_id: str,
    approve: bool = True,
    decided_by: str = "human:synthetic_owner",
    subject_hash: str = SHA,
    new_profile_hash: str | None = None,
) -> HumanDecision:
    payload: dict[str, Any] = {
        "change_kind": change_kind,
        "subject_id": subject_id,
        "approve": approve,
        "reason": "synthetic",
    }
    if new_profile_hash is not None:
        payload["new_profile_hash"] = new_profile_hash
    return HumanDecision(
        decision_id=decision_id,
        kind=DecisionKind.POLICY_CHANGE,
        subject_ref=subject_id,
        subject_hash=subject_hash,
        decided_by=decided_by,
        decided_at=NOW,
        decision=payload,
        reasons=["synthetic"],
    )


class FakeDecisions:
    """In-memory DecisionSource (12d wires the store's DecisionRepo)."""

    def __init__(self, *decisions: HumanDecision) -> None:
        self._by_id = {d.decision_id: d for d in decisions}

    def get(self, decision_id: str) -> HumanDecision | None:
        return self._by_id.get(decision_id)
