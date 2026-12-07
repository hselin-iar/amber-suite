"""Wiring for the keyless hero demo server (`tests/e2e/hero_server.py`).

The real `ProductionRunWiring` and `Coordinator` over a temp SQLite store holding the registered
SYN-DC1-GEN hero originals. Specialists run in deterministic pipeline mode on an in-process offline
gateway (no model call, no API key, no socket). The profile id carries the honesty label.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar, cast

from amber.core.contract.base import SCHEMA_VERSION
from amber.core.contract.tasks.deployment import ProfileView
from amber.core.coordinator import Coordinator
from amber.core.events import StoreEventLog
from amber.core.ingest import OriginalStore, Provenance, register_document
from amber.core.specialist import SPECIALISTS, RunContext
from amber.core.store import Store, StoreDocumentRepoPort, open_store, sqlite_url
from amber.core.store import schema as t
from amber.core.wiring import ProductionRunWiring
from amber.eval.runners._offline import OfflineEvalGateway, offline_models
from tests.integration.toy.toy import profile as toy_profile
from tests.unit.deployment.dp_runtime import FakeClock

HERO_ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "hero" / "dev"
PROFILE_LABEL = (
    "Synthetic documents. Deterministic pipeline mode (no model calls). Not a live model."
)
"""The `/v1/profile` id the console shows."""
NOT_SHOWN = ("lead_time_prediction", "vendor_prequalification", "reviewer_challenger")


@dataclass(frozen=True)
class HeroCase:
    """One shown hero case: its request body (without ids) and the route it is posted to."""

    case_id: str
    path: str
    project_id: str
    body: dict[str, Any]


@dataclass
class HeroEnv:
    store: Store
    coordinator: Coordinator
    originals: dict[str, tuple[bytes, str]]
    """document_id -> (original bytes, media type), as registered."""
    cases: list[HeroCase]


class HeroWiring(ProductionRunWiring):
    """Production wiring forced to pipeline mode with an offline gateway (never a live model)."""

    label: ClassVar[str] = PROFILE_LABEL
    """The `/v1/profile` id; requests must name it (`deployment_profile_id`)."""
    with_reviewer: ClassVar[bool] = False
    """The keyless server leaves the reviewer out; it needs a model."""

    def profile(self, profile_id: str) -> ProfileView:
        _ = profile_id
        return toy_profile().model_copy(
            update={"id": self.label, "flags": {"eval_mode": "pipeline"}}
        )

    def context(self, **kwargs: Any) -> RunContext:
        gateway = OfflineEvalGateway(offline_models("cloud"), "cloud", environ={})
        return replace(super().context(**kwargs), llm=gateway)


def _load(case_dir: Path) -> dict[str, Any]:
    meta = cast("dict[str, Any]", json.loads((case_dir / "case.json").read_text()))
    request = cast("dict[str, Any]", json.loads((case_dir / "request.json").read_text()))
    return {"meta": meta, "request": request, "dir": case_dir}


def _compliance_types(task: dict[str, Any], doc_ids: list[str]) -> dict[str, str]:
    claims = {str(d) for d in cast("list[str]", task.get("submittal_document_ids") or [])}
    return {d: "claim" if d in claims else "requirement" for d in doc_ids}


def _bid_leveling_scopes_and_types(
    task: dict[str, Any], doc_ids: list[str]
) -> tuple[dict[str, str], dict[str, str]]:
    """Shared documents in `SCOPE-1`; each bid in its own scope (`SCOPE-BID-x`)."""
    scopes = {d: "SCOPE-1" for d in doc_ids}
    types = {d: "requirement" for d in doc_ids}
    types[str(task["owner_estimate_document_id"])] = "owner_estimate"
    for bid in cast("list[dict[str, Any]]", task["bids"]):
        for did in cast("list[str]", bid["document_ids"]):
            scopes[str(did)] = str(bid["scope_id"])
            types[str(did)] = "bid"
    return scopes, types


async def build_env(data_dir: Path, wiring_cls: type[HeroWiring] = HeroWiring) -> HeroEnv:
    """Temp store + scope rows + registered hero documents (flushed) + the real Coordinator."""
    store = await open_store(sqlite_url(data_dir / "amber.db"))
    repo = StoreDocumentRepoPort(store)
    originals_dir = data_dir / "data" / "originals"
    originals_dir.mkdir(parents=True, exist_ok=True)
    originals = OriginalStore(originals_dir)
    prov = Provenance(origin="synthetic", generator_version="hero", seed=2026)
    served: dict[str, tuple[bytes, str]] = {}
    cases: list[HeroCase] = []

    shown = (
        ("BL-GENSET-dev-2026", "PRJ-HERO-BL", "/v1/suite/assess_package"),
        ("SC-HEROCO-dev-2026", "PRJ-HERO-SC", "/v1/spec_submittal_compliance/check_submittal"),
        ("SR-PA-dev-2026", "PRJ-HERO-SR", "/v1/schedule_delivery_risk/assess_delivery_risk"),
    )
    for case_id, project_id, path in shown:
        loaded = _load(HERO_ROOT / case_id)
        meta, request = loaded["meta"], loaded["request"]
        task = dict(request["task"])
        task.pop("upstream_fixtures", None)
        docs = {d["document_id"]: d for d in meta["documents"]}
        if case_id.startswith("BL"):
            scopes, types = _bid_leveling_scopes_and_types(task, list(docs))
        elif case_id.startswith("SC"):
            types = _compliance_types(task, list(docs))
            scopes = {d: "SCOPE-SC-1" for d in docs}
        else:
            types = {d: "schedule" for d in docs}
            scopes = {d: "SCOPE-SR-1" for d in docs}
        for sid in sorted(set(scopes.values())):
            await store.write(
                lambda c, sid=sid, pid=project_id: c.execute(
                    t.scope.insert().values(scope_id=sid, project_id=pid, bidder_or_vendor_id=None)
                )
            )
        for did, d in docs.items():
            raw = (loaded["dir"] / "documents" / d["file_name"]).read_bytes()
            register_document(
                repo,
                originals,
                scope_id=scopes[did],
                data=raw,
                doc_type=types[did],
                document_id=did,
                provenance=prov,
            )
            served[did] = (raw, d["media_type"])
        body = {
            "schema_version": SCHEMA_VERSION,
            "request_id": f"REQ-{case_id}",
            "caller": "amber",
            "correlation_id": f"COR-{case_id}",
            "project_id": project_id,
            "document_ids": request["document_ids"],
            "task": task,
            "jurisdiction_profile_id": "us_federal_default",
            "deployment_profile_id": wiring_cls.label,
        }
        body["package_id"] = request.get("package_id") or f"PKG-{case_id}"
        cases.append(HeroCase(case_id, path, project_id, body))
    await store.write(lambda c: None)

    wiring = wiring_cls(
        store=store,
        data_dir=data_dir / "data",
        clock=FakeClock(datetime(2026, 12, 5, 12, tzinfo=UTC)),
        active_profile_id="cloud",
    )
    registry = {
        k: v
        for k, v in SPECIALISTS.items()
        if wiring_cls.with_reviewer or k != "reviewer_challenger"
    }
    coordinator = Coordinator(
        wiring, log=StoreEventLog(store), active_profile=wiring_cls.label, registry=registry
    )
    return HeroEnv(store=store, coordinator=coordinator, originals=served, cases=cases)
