"""Posture-check inputs over fixture probe and host-facts files (synthetic). `stack()` writes a
fully passing stack; tests then make one fact stale, missing, forged or failing."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from amber.core.contract.decisions import HumanDecision
from amber.deployment.config import load_rulepack
from amber.deployment.models import LoadedProfile, PostureInputs
from amber.deployment.profile import load_profile
from tests.unit.deployment.dp_helpers import CONFIG

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "deployment"
NOW = datetime(2026, 12, 4, 10, 1, tzinfo=UTC)
PACK = load_rulepack(CONFIG / "rulepacks" / "deployment.yaml")
PROBE_MAX = float(PACK["posture.probe_max_age_s"])
HOSTFACTS_MAX = float(PACK["posture.hostfacts_max_age_s"])
REQUIRED_ENV: dict[str, str] = dict(PACK["posture.required_env"])
ROUTE_OK = (
    "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\n"
    "eth0\t0014A8C0\t00000000\t0001\t0\t0\t0\t00FFFFFF\n"
)
"""An api route table with only its subnet route (no `00000000` destination)."""
ROUTE_DEFAULT = ROUTE_OK + "eth0\t00000000\t0114A8C0\t0003\t0\t0\t0\t00000000\n"
GPU = [{"name": "SYN-GPU-24G", "memory_total_mb": 24576, "driver_version": "570.1"}]


class NoDecisions:
    def get(self, decision_id: str) -> HumanDecision | None:
        return None


def loaded(kind: str = "private", *, approved: bool = False) -> LoadedProfile:
    p = load_profile(CONFIG / "profiles" / f"{kind}.yaml", NoDecisions(), now=NOW)
    if approved:
        p = replace(p, decision_refs=tuple(replace(r, issue=None) for r in p.decision_refs))
    return p


def fixture(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / name).read_text())
    return data


def stamp(age_s: float) -> str:
    return (NOW - timedelta(seconds=age_s)).isoformat().replace("+00:00", "Z")


def place(path: Path, data: Mapping[str, Any], *, age_s: float = 60) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**data, "ts": stamp(age_s)}))


def probe(tmp: Path, name: str, *, age_s: float = 60, **changes: Any) -> None:
    data = fixture(f"probe_{name}.json")
    if name == "llm":
        data["gpu"] = GPU
        data["env_present"] = {"HF_HUB_OFFLINE": True, **data["env_present"]}
    place(tmp / "probes" / f"{name}.json", {**data, **changes}, age_s=age_s)


def hostfact(tmp: Path, name: str, *, age_s: float = 60, **changes: Any) -> None:
    place(
        tmp / "hostfacts" / f"{name}.json",
        {**fixture(f"hostfacts_{name}.json"), **changes},
        age_s=age_s,
    )


def stack(tmp: Path) -> None:
    """Every fact file fresh and passing, licences.yaml copied, the console CI result passed."""
    probe(tmp, "llm")
    probe(tmp, "checker")
    for name in ("edge_rule", "compose_ps", "runtime"):
        hostfact(tmp, name)
    (tmp / "config").mkdir(exist_ok=True)
    shutil.copy(CONFIG / "licences.yaml", tmp / "config" / "licences.yaml")
    console = tmp / "reports" / "gates" / "console_offline.json"
    console.parent.mkdir(parents=True, exist_ok=True)
    console.write_text(json.dumps({"passed": True}))


def inputs(
    tmp: Path,
    *,
    profile: LoadedProfile | None = None,
    environ: Mapping[str, str] | None = None,
    verified: Callable[[str], bool] = lambda _alias: True,
    mode: str = "OFFLINE_SNAPSHOT",
    snapshot_id: str | None = None,
    route_table: str | None = ROUTE_OK,
    socket_mode: str | None = "strict",
) -> PostureInputs:
    return PostureInputs(
        profile=profile or loaded(),
        now=NOW,
        probe_dir=tmp / "probes",
        hostfacts_dir=tmp / "hostfacts",
        config_root=tmp / "config",
        probe_max_age_s=PROBE_MAX,
        hostfacts_max_age_s=HOSTFACTS_MAX,
        required_env=REQUIRED_ENV,
        environ=REQUIRED_ENV if environ is None else environ,
        weights_verified=verified,
        request_mode=mode,
        snapshot_id=snapshot_id,
        api_route_table=route_table,
        socket_guard_mode=socket_mode,
    )
