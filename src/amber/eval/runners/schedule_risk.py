"""Eval runner for `schedule_delivery_risk` (DOC4 B8, SP7)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any, cast

from amber.core.contract.base import SCHEMA_VERSION
from amber.core.contract.envelope import CheckRun, Envelope, Review, RunInfo, SpecialistRef
from amber.core.contract.finding import Confidence, Finding, Value
from amber.core.contract.ids import subject_key
from amber.eval.ablations import AblationUnsupported, RunConfig
from amber.eval.harness import RunOutput, register_runner
from amber.eval.results import LatencySample
from amber.eval.runners._offline import build_case_context
from amber.generator.case import Case
from amber.generator.families.schedule_risk.reference import verify_schedule_bytes
from amber.specialists.schedule_risk import ScheduleRiskSpecialist

__all__ = ["filter_agreed_cases", "run_schedule_risk"]

_LOG = logging.getLogger(__name__)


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


def _check_case_schedule_agreement(case: Case, doc_types: dict[str, str]) -> list[CheckRun]:
    """Verify every schedule doc in `case` against `solve_reference_cpm`; log & flag mismatches."""
    failures: list[CheckRun] = []
    for doc in case.documents:
        if doc_types.get(doc.document_id) != "schedule":
            continue
        check = verify_schedule_bytes(
            doc.content,
            file_name=doc.file_name,
            document_id=doc.document_id,
            document_version_hash=doc.sha256,
        )
        if not check.agreed:
            _LOG.warning(
                "Excluding schedule_risk case %s: reference_cpm disagreement on %s "
                "(%s, delta=%d wd).",
                case.case_id,
                doc.document_id,
                check.reason,
                check.finish_delta_days,
            )
            failures.append(
                CheckRun(
                    check_id="EVAL-REF-CPM",
                    result="fail",
                    location=doc.document_id,
                    message=(
                        f"Excluded {case.case_id}: {check.reason} "
                        f"(delta={check.finish_delta_days} wd)"
                    ),
                )
            )
    return failures


def filter_agreed_cases(cases: list[Case]) -> list[Case]:
    """Exclude schedule_risk cases whose schedules disagree with `solve_reference_cpm`."""
    kept: list[Case] = []
    for case in cases:
        task = dict(cast("dict[str, Any]", case.request.get("task") or {}))
        doc_types = _doc_types(task, case)
        if not _check_case_schedule_agreement(case, doc_types):
            kept.append(case)
    return kept


async def run_schedule_risk(case: Case, config: RunConfig, repeat: int) -> RunOutput:
    """Execute real `ScheduleRiskSpecialist` on `case`."""
    if config.flags.get("trigger_mode") == "review_everything":
        raise AblationUnsupported("schedule_risk eval runner does not override trigger_mode")
    task = dict(cast("dict[str, Any]", case.request.get("task") or {}))
    doc_types = _doc_types(task, case)
    cpm_failures = _check_case_schedule_agreement(case, doc_types)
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
        doc_types=doc_types,
        upstream_findings=upstream,
        roles=("project_controls",),
        price_view=False,
        size=size,
        max_parallel_units=2,
    ) as ctx:
        if cpm_failures:
            env = Envelope(
                schema_version=SCHEMA_VERSION,
                request_id=ctx.request.request_id,
                correlation_id=ctx.request.correlation_id,
                result_id=f"RES-{ctx.run_id}",
                specialist=SpecialistRef(id="schedule_delivery_risk", version=specialist.version),
                model_runtime=None,
                status="abstained",
                summary=cpm_failures[0].message,
                findings=[],
                evidence=[],
                open_items=[],
                handoff_requests=[],
                assumptions=[],
                checks_run=cpm_failures,
                depends_on=[],
                as_of=None,
                valid_until=None,
                created_at=datetime.now(UTC),
                review=Review(status="NOT_REQUIRED", reviewer_role=None, reason_codes=[]),
                errors=[],
                run=RunInfo(
                    run_id=ctx.run_id,
                    prompt_version="n/a",
                    rule_pack_version=ctx.rulepack.version,
                    egress_log_ref=None,
                    mode=config.mode,
                    budget_used={},
                    duration_ms=0,
                    cost_estimate=None,
                    profile_hash=ctx.profile.hash,
                    weights_sha256=None,
                    capability_downgrade=False,
                    reviewer_same_family=False,
                ),
            )
            return RunOutput(
                envelope=env,
                latency=LatencySample(per_llm_call_ms=[], specialist_run_ms=0),
            )
        env = await specialist.run(clean_case.tool, ctx.request, ctx)
        return RunOutput(
            envelope=env,
            latency=LatencySample(per_llm_call_ms=[], specialist_run_ms=env.run.duration_ms),
        )


register_runner("schedule_delivery_risk", run_schedule_risk)
