"""Eval runner for `bid_leveling` (DOC4 B8, SP7)."""

from __future__ import annotations

from typing import Any, cast

from amber.eval.ablations import AblationUnsupported, RunConfig
from amber.eval.harness import RunOutput, register_runner
from amber.eval.results import LatencySample
from amber.eval.runners._offline import build_case_context
from amber.generator.case import Case
from amber.specialists.bid_leveling import BidLevelingSpecialist

__all__ = ["run_bid_leveling"]


def _doc_scopes_and_types(
    task: dict[str, Any], case: Case
) -> tuple[dict[str, str], dict[str, str]]:
    scopes: dict[str, str] = {}
    types: dict[str, str] = {}
    est_id = task.get("owner_estimate_document_id")
    if est_id:
        scopes[str(est_id)] = "SCOPE-1"
        types[str(est_id)] = "owner_estimate"
    rfq_id = task.get("rfq_document_id")
    if rfq_id:
        scopes[str(rfq_id)] = "SCOPE-1"
        types[str(rfq_id)] = "rfq"
    for did in cast("list[str]", task.get("spec_document_ids") or []):
        scopes[str(did)] = "SCOPE-1"
        types[str(did)] = "spec"
    for ad in cast("list[dict[str, Any]]", task.get("addenda_log") or []):
        did = str(ad["document_id"])
        scopes[did] = "SCOPE-1"
        types[did] = "addendum"
    for bid in cast("list[dict[str, Any]]", task.get("bids") or []):
        bidder_id = str(bid["bidder_id"])
        scope_id = f"SCOPE-{bidder_id}"
        for did in cast("list[str]", bid.get("document_ids") or []):
            scopes[str(did)] = scope_id
            types[str(did)] = "bid"
    for d in case.documents:
        scopes.setdefault(d.document_id, "SCOPE-1")
        types.setdefault(d.document_id, "spec")
    return scopes, types


async def run_bid_leveling(case: Case, config: RunConfig, repeat: int) -> RunOutput:
    """Execute real `BidLevelingSpecialist` on `case`."""
    if config.flags.get("trigger_mode") == "review_everything":
        raise AblationUnsupported("bid_leveling eval runner does not override trigger_mode")
    task = dict(cast("dict[str, Any]", case.request.get("task") or {}))
    scopes, types = _doc_scopes_and_types(task, case)
    price_view = case.tool != "bid_leveling.build_scope_baseline"
    size = "small" if case.tool == "bid_leveling.build_scope_baseline" else "medium"
    specialist = BidLevelingSpecialist()
    async with build_case_context(
        case,
        config,
        repeat,
        specialist_folder="bid_leveling",
        doc_scopes=scopes,
        doc_types=types,
        roles=("buyer",),
        price_view=price_view,
        size=size,
        max_parallel_units=3,
    ) as ctx:
        env = await specialist.run(case.tool, ctx.request, ctx)
        return RunOutput(
            envelope=env,
            latency=LatencySample(per_llm_call_ms=[], specialist_run_ms=env.run.duration_ms),
        )


register_runner("bid_leveling", run_bid_leveling)
