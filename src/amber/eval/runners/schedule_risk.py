"""Eval runner for `schedule_delivery_risk` (DOC4 B8, SP7)."""

from __future__ import annotations

from typing import Any, cast

from amber.core.contract.finding import Confidence, Finding, Value
from amber.core.contract.ids import subject_key
from amber.eval.ablations import AblationUnsupported, RunConfig
from amber.eval.harness import RunOutput, register_runner
from amber.eval.results import LatencySample
from amber.eval.runners._offline import build_case_context
from amber.generator.case import Case
from amber.specialists.schedule_risk import ScheduleRiskSpecialist

__all__ = ["run_schedule_risk"]


def _doc_types(task: dict[str, Any], case: Case) -> dict[str, str]:
    types: dict[str, str] = {}
    sched_id = task.get("schedule_document_id")
    if sched_id:
        types[str(sched_id)] = "schedule"
    for did in cast("list[str]", task.get("submittal_register_document_ids") or []):
        types[str(did)] = "submittal_register"
    for d in case.documents:
        if d.document_id not in types:
            lower = d.file_name.lower()
            types[d.document_id] = (
                "schedule" if lower.endswith((".xer", ".xml", ".csv")) else "submittal_register"
            )
    return types


def _synthetic_upstream(task: dict[str, Any]) -> list[Finding]:
    """Build in-memory upstream findings for lead_time and compliance inputs."""
    findings: list[Finding] = []
    conf = Confidence(band="high", kind="extraction", calibration="uncalibrated", method="eval")
    for raw in cast("list[dict[str, Any]]", task.get("upstream_fixtures") or []):
        fid = str(raw["finding_id"])
        ftype = str(raw["type"])
        payload = dict(cast("dict[str, Any]", raw.get("payload") or {}))
        values = [
            Value(field=k, value=v, status="ok") for k, v in payload.items() if k != "item_id"
        ]
        findings.append(
            Finding(
                finding_id=fid,
                subject_key=subject_key("eval_upstream", {"finding_id": fid}),
                type=ftype,
                statement=f"Upstream {ftype} fixture {fid}",
                severity=cast("Any", raw.get("severity") or "info"),
                values=values,
                payload=payload,
                confidence=conf,
                evidence_ids=[],
            )
        )
    return findings


async def run_schedule_risk(case: Case, config: RunConfig, repeat: int) -> RunOutput:
    """Execute real `ScheduleRiskSpecialist` on `case`."""
    if config.flags.get("trigger_mode") == "review_everything":
        raise AblationUnsupported("schedule_risk eval runner does not override trigger_mode")
    task = dict(cast("dict[str, Any]", case.request.get("task") or {}))
    upstream = _synthetic_upstream(task)
    # Strip eval-only helper key before request validation in Specialist.run
    clean_task = {k: v for k, v in task.items() if k != "upstream_fixtures"}
    clean_case = case.model_copy(update={"request": {**case.request, "task": clean_task}})
    size = "small" if case.tool == "schedule_risk.check_schedule_health" else "medium"
    specialist = ScheduleRiskSpecialist()
    async with build_case_context(
        clean_case,
        config,
        repeat,
        specialist_folder="schedule_risk",
        doc_types=_doc_types(task, case),
        upstream_findings=upstream,
        roles=("project_controls",),
        price_view=False,
        size=size,
        max_parallel_units=2,
    ) as ctx:
        env = await specialist.run(clean_case.tool, ctx.request, ctx)
        return RunOutput(
            envelope=env,
            latency=LatencySample(per_llm_call_ms=[], specialist_run_ms=env.run.duration_ms),
        )


register_runner("schedule_delivery_risk", run_schedule_risk)
