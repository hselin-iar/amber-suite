"""Eval pipeline runners for Track C dev runs (DOC4 C10, MODE=pipeline)."""

from __future__ import annotations

import tempfile
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from amber.core.contract import Request
from amber.core.contract.tasks.prequal import TradeScope
from amber.core.specialist import BaseSpecialist, RunContext
from amber.core.store import ScopeGuard, open_store, sqlite_url
from amber.core.store.schema import metadata
from amber.core.wiring import StoreHandle
from amber.eval.ablations import AblationUnsupported, RunConfig
from amber.eval.harness import RunOutput, register_runner
from amber.eval.reextract import page_text
from amber.eval.results import LatencySample
from amber.generator.case import Case
from amber.specialists.lead_time.specialist import LeadTimeSpecialist
from amber.specialists.prequal.models import CriteriaSet
from amber.specialists.prequal.repo import PrequalRepo, criteria_set_hash
from amber.specialists.prequal.specialist import PrequalSpecialist
from amber.specialists.product_discovery.specialist import ProductDiscoverySpecialist
from amber.specialists.vendor_discovery.specialist import VendorDiscoverySpecialist
from tests.integration.toy.toy import SCOPE_A, make_context

_SPECIALISTS: dict[str, BaseSpecialist] = {
    "lead_time_prediction": LeadTimeSpecialist(),
    "product_discovery": ProductDiscoverySpecialist(),
    "vendor_discovery": VendorDiscoverySpecialist(),
    "vendor_prequalification": PrequalSpecialist(),
}


def _doc_text(content: bytes, media_type: str) -> str:
    if media_type == "application/pdf":
        text = page_text(content, media_type, 1)
        return text or content.decode("latin-1", errors="replace")
    return content.decode("utf-8", errors="replace")


async def _run_track_c(case: Case, config: RunConfig, repeat: int) -> RunOutput:
    if config.profile != "cloud":
        raise AblationUnsupported(
            f"track C pipeline runner expects cloud profile, not {config.profile}"
        )
    del repeat
    texts = {
        doc.document_id: (SCOPE_A, _doc_text(doc.content, doc.media_type)) for doc in case.documents
    }
    raw_req = dict(case.request)
    h = make_context(dict(raw_req.get("task") or {}), mode=config.mode, texts=texts)
    req = Request.model_validate({**raw_req, "access": h.ctx.access.model_dump(mode="python")})
    specialist = _SPECIALISTS[case.specialist]

    with tempfile.TemporaryDirectory() as td:
        store = await open_store(sqlite_url(Path(td) / "eval.db"))
        try:
            guard = ScopeGuard.for_run(
                {SCOPE_A}, h.ctx.access.model_copy(update={"price_view": False})
            )
            if case.specialist == "vendor_prequalification":
                task_data: dict[str, Any] = dict(raw_req["task"])
                cs_id = str(task_data["criteria_set_id"])
                cs_hash = str(task_data["criteria_set_hash"])
                repo = PrequalRepo(store, guard, tables=metadata.tables)
                now = datetime(2026, 11, 20, tzinfo=UTC)
                criteria = CriteriaSet(
                    criteria_set_id=cs_id,
                    package_id=str(raw_req.get("package_id") or "PKG-SYN-PQ"),
                    version=1,
                    policy_profile_id="prequal_default_us",
                    policy_profile_hash=cs_hash,
                    jurisdiction_profile_id="us_federal_default",
                    work_states=("VA",),
                    package_value_usd=Decimal("2500000"),
                    naics_code="238210",
                    trade_scope=TradeScope(
                        csi_sections=["26 32 13"],
                        trade_codes=["ELECTRICAL"],
                        work_states=["VA"],
                    ),
                    criteria=(),
                    source_document_hashes={},
                    restricted_templates={},
                    frozen_at=None,
                    hash=None,
                    created_by_result_id="RES-CS-EVAL",
                )
                digest = criteria_set_hash(criteria)
                await repo.save_criteria_set(criteria, scope_id=SCOPE_A, created_at=now)
                await repo.freeze_criteria_set(cs_id, digest, scope_id=SCOPE_A, at=now)
                raw_req["task"] = {**task_data, "criteria_set_hash": digest}
                req = Request.model_validate(
                    {**raw_req, "access": h.ctx.access.model_dump(mode="python")}
                )

            ctx: RunContext = replace(
                h.ctx,
                specialist_id=case.specialist,
                tool=case.tool,
                scope_ids=frozenset({SCOPE_A}),
                store=StoreHandle(store, guard, SCOPE_A),
                request=req,
            )
            env = await specialist.run(case.tool, req, ctx)
            env = env.model_copy(update={"request_id": case.case_id})
        finally:
            await store.stop()

    return RunOutput(
        envelope=env,
        latency=LatencySample(per_llm_call_ms=[], specialist_run_ms=env.run.duration_ms),
    )


for _sid in _SPECIALISTS:
    register_runner(_sid, _run_track_c)
