"""Steps of `deployment.compare_runs` (DOC3-private_deployment §P.3.8, §P.3.9): load, align,
metrics, bootstrap, flags, report. Zero model calls; no answer key or price is read.

`compute()` is the pure comparison of two loaded eval runs, shared by the steps and by
`amber-deploy compare`. The eval-run pair is read from the bound eval report root
(`bind_eval_root`, `reports/eval/` by default in the CLI); the single run pair
(`baseline_run_id`/`candidate_run_id`) needs the ledger fingerprint and is refused as not built.
A refused comparison (`CompareRefused`) is `blocked` with its code and field; nothing partial is
reported as a measured gap.
"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from contextvars import Token
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from amber.core.agent.pipeline import UnitState
from amber.core.contract import ids as core_ids
from amber.core.contract.envelope import DependsOn, ErrorItem, OpenItem
from amber.core.contract.registries import DataClass, ErrorCode, OpenItemReason
from amber.core.contract.tasks.deployment import (
    CompareRunsTask,
    ComparisonKind,
    LatencyScope,
    ParityReport,
    ParityRow,
    PolicyAnswerCapability,
)
from amber.core.specialist import RunContext
from amber.deployment import artefacts
from amber.deployment.compare.align import AlignedItem, CaseAgg, align_by_subject_key, case_aggs
from amber.deployment.compare.bootstrap import bootstrap_cells, seed_for
from amber.deployment.compare.metrics import MetricCell, compute_metrics
from amber.deployment.compare.report import build_report, to_markdown
from amber.deployment.compare.sources import (
    BASELINE_FIELD,
    CompareRefused,
    EvalRun,
    check_pair,
    load_eval_run,
)
from amber.deployment.compare.tolerances import Flags, ParityRules, evaluate_flags
from amber.deployment.findings import FindingFactory
from amber.deployment.runtime import DeploymentRuntime

__all__ = [
    "CompareRunState",
    "Comparison",
    "align",
    "bind_eval_root",
    "bootstrap",
    "compute",
    "current_eval_root",
    "flags",
    "load",
    "metrics",
    "pd20_open_item",
    "report",
]

RUN_PAIR_NOT_BUILT: Final = (
    "compare_runs on a single run pair needs the ledger fingerprint, which is not built; "
    "compare two eval runs"
)

_ROOT_LOCK = threading.Lock()
_BOUND: dict[str, Path | None] = {"eval_root": None}


def bind_eval_root(root: Path | None) -> None:
    """Where the harness writes `reports/eval/<eval_run_id>/` (set by the serving wiring)."""
    with _ROOT_LOCK:
        _BOUND["eval_root"] = root


def current_eval_root() -> Path | None:
    with _ROOT_LOCK:
        return _BOUND["eval_root"]


# --- the pure comparison ------------------------------------------------------------------------


@dataclass
class Comparison:
    specialists: list[str]
    base_aggs: dict[str, list[CaseAgg]] = field(default_factory=dict[str, list[CaseAgg]])
    cand_aggs: dict[str, list[CaseAgg]] = field(default_factory=dict[str, list[CaseAgg]])
    aligned: dict[str, list[AlignedItem]] = field(default_factory=dict[str, list[AlignedItem]])
    cells: dict[str, list[MetricCell]] = field(default_factory=dict[str, list[MetricCell]])
    rows: list[ParityRow] = field(default_factory=list[ParityRow])
    flags: Flags | None = None


def do_align(base: EvalRun, cand: EvalRun, specialists: Sequence[str]) -> Comparison:
    comp = Comparison(list(specialists))
    try:
        b_all, c_all = case_aggs(base.cases), case_aggs(cand.cases)
        aligned = align_by_subject_key(base.cases, cand.cases)
    except ValueError as exc:
        raise CompareRefused(ErrorCode.SCHEMA_INVALID, BASELINE_FIELD, str(exc)) from None
    for s in specialists:
        keys = sorted(k for k in b_all if k[1] == s)
        comp.base_aggs[s] = [b_all[k] for k in keys]
        comp.cand_aggs[s] = [c_all[k] for k in keys]
        comp.aligned[s] = [v for k, v in aligned.items() if k[1] == s]
    return comp


def do_metrics(
    comp: Comparison,
    *,
    comparison_kind: ComparisonKind,
    latency_scopes: Sequence[LatencyScope],
    rules: ParityRules,
) -> None:
    for s in comp.specialists:
        comp.cells[s] = compute_metrics(
            s,
            comp.base_aggs[s],
            comp.cand_aggs[s],
            comp.aligned[s],
            comparison_kind=comparison_kind,
            latency_scopes=latency_scopes,
            item_rule=rules.item_right,
            dangerous_any_repeat=rules.dangerous_any_repeat,
        )


def do_bootstrap(comp: Comparison, *, resamples: int, seed: int) -> None:
    comp.rows = [
        row
        for s in comp.specialists
        for row in bootstrap_cells(
            comp.cells[s], comp.base_aggs[s], comp.cand_aggs[s], resamples=resamples, seed=seed
        )
    ]


def compute(
    base: EvalRun,
    cand: EvalRun,
    *,
    case_set_hash: str,
    comparison_kind: ComparisonKind,
    specialists: Sequence[str] | None,
    latency_scopes: Sequence[LatencyScope],
    resamples: int,
    rules: ParityRules,
) -> Comparison:
    """check -> align -> metrics -> bootstrap -> flags; raises `CompareRefused`."""
    chosen = check_pair(
        base,
        cand,
        case_set_hash=case_set_hash,
        comparison_kind=comparison_kind,
        specialists=specialists,
        min_repeats=rules.min_repeats,
    )
    comp = do_align(base, cand, chosen)
    do_metrics(comp, comparison_kind=comparison_kind, latency_scopes=latency_scopes, rules=rules)
    seed = seed_for(case_set_hash, base.manifest.eval_run_id, cand.manifest.eval_run_id)
    do_bootstrap(comp, resamples=resamples, seed=seed)
    comp.flags = evaluate_flags(comp.rows, rules)
    return comp


def pd20_open_item(specialist: str, finding_ids: Sequence[str]) -> OpenItem:
    """§P.3.8: a person decides on the specialist's private capability (PolicyAnswerCapability)."""
    return OpenItem(
        open_item_id="OI-" + core_ids.digest26(["pd20", specialist, *finding_ids]),
        reason_code=OpenItemReason.POLICY_DECISION_NEEDED,
        needed=f"decision on the private capability of {specialist}",
        from_role="integration_owner",
        question=(
            f"PD-20: the candidate run made more dangerous errors than the baseline for "
            f"{specialist} on the same items. Set {specialist} to not_validated in "
            "private_capabilities.yaml (set_private_capability), or keep it with a reason."
        ),
        answer_schema=PolicyAnswerCapability.model_json_schema(),
        blocking=True,
        deadline=None,
        finding_ids=list(finding_ids),
        owner_role="it_security_owner",
    )


# --- pipeline state and steps -------------------------------------------------------------------


@dataclass
class CompareRunState:
    """Run state of one compare_runs call (`UnitState.data`)."""

    task: CompareRunsTask
    rt: DeploymentRuntime
    rules: ParityRules
    eval_root: Path
    run_id: str
    token: Token[str | None]
    factory: FindingFactory = field(default_factory=FindingFactory)
    refusal: ErrorItem | None = None
    base: EvalRun | None = None
    cand: EvalRun | None = None
    comp: Comparison | None = None
    report: ParityReport | None = None
    blob_refs: list[str] = field(default_factory=list[str])
    severities: dict[str, str] = field(default_factory=dict[str, str])
    parents: list[DependsOn] = field(default_factory=list[DependsOn])

    @property
    def case_set_hash(self) -> str:
        assert self.task.case_set_hash is not None
        return self.task.case_set_hash


def _refuse(run: CompareRunState, code: ErrorCode, field_: str, message: str) -> int:
    run.refusal = ErrorItem(code=code, message=message, field=field_, retryable=False)
    return 0


def _live(run: CompareRunState) -> Comparison | None:
    return None if run.refusal is not None else run.comp


def load(ctx: RunContext, state: UnitState) -> int:
    run: CompareRunState = state.data
    task = run.task
    if task.baseline_eval_run_id is None or task.candidate_eval_run_id is None:
        return _refuse(run, ErrorCode.POLICY_BLOCKED, "/task/baseline_run_id", RUN_PAIR_NOT_BUILT)
    try:
        run.base = load_eval_run(run.eval_root, task.baseline_eval_run_id, field=BASELINE_FIELD)
        run.cand = load_eval_run(
            run.eval_root, task.candidate_eval_run_id, field="/task/candidate_eval_run_id"
        )
        chosen = check_pair(
            run.base,
            run.cand,
            case_set_hash=run.case_set_hash,
            comparison_kind=task.comparison_kind,
            specialists=task.specialists,
            min_repeats=run.rules.min_repeats,
        )
    except CompareRefused as exc:
        return _refuse(run, exc.code, exc.field, exc.message)
    run.comp = Comparison(chosen)
    for side in (run.base, run.cand):
        run.parents.append(
            DependsOn(
                ref_id=f"eval:{side.manifest.eval_run_id}",
                kind="result",
                version=side.manifest.case_set_hash,
                content_hash=side.manifest_sha256,
            )
        )
    return len(run.base.cases) + len(run.cand.cases)


def align(ctx: RunContext, state: UnitState) -> int:
    run: CompareRunState = state.data
    comp = _live(run)
    if comp is None:
        return 0
    assert run.base is not None
    assert run.cand is not None
    try:
        run.comp = do_align(run.base, run.cand, comp.specialists)
    except CompareRefused as exc:
        return _refuse(run, exc.code, exc.field, exc.message)
    return sum(len(v) for v in run.comp.aligned.values())


def metrics(ctx: RunContext, state: UnitState) -> int:
    run: CompareRunState = state.data
    comp = _live(run)
    if comp is None:
        return 0
    do_metrics(
        comp,
        comparison_kind=run.task.comparison_kind,
        latency_scopes=run.task.latency_scope,
        rules=run.rules,
    )
    return sum(len(v) for v in comp.cells.values())


def bootstrap(ctx: RunContext, state: UnitState) -> int:
    run: CompareRunState = state.data
    comp = _live(run)
    if comp is None:
        return 0
    assert run.base is not None
    assert run.cand is not None
    seed = seed_for(run.case_set_hash, run.base.manifest.eval_run_id, run.cand.manifest.eval_run_id)
    do_bootstrap(comp, resamples=run.task.bootstrap_resamples, seed=seed)
    return len(comp.rows)


def _facts(type_: str, run: CompareRunState, row: ParityRow, extra: str = "") -> str:
    assert run.base is not None
    assert run.cand is not None
    scope = "" if row.scope is None else f" scope={row.scope} cold={row.cold}"
    return (
        f"{type_} case_set_hash={run.case_set_hash} specialist={row.specialist} "
        f"field_type={row.field_type}{scope} metric={row.metric} "
        f"baseline_value={row.baseline_value} candidate_value={row.candidate_value} "
        f"delta={row.delta} tolerance={row.tolerance} n_items={row.n_items} flag={row.flag}"
        f"{extra} baseline_manifest={run.base.manifest_sha256} "
        f"candidate_manifest={run.cand.manifest_sha256}"
    )


def _payload(run: CompareRunState, row: ParityRow) -> dict[str, Any]:
    return {
        "run_key": f"eval:{run.task.candidate_eval_run_id}",
        "case_set_hash": run.case_set_hash,
        "baseline_eval_run_id": run.task.baseline_eval_run_id,
        "candidate_eval_run_id": run.task.candidate_eval_run_id,
        "row": row.model_dump(mode="json"),
    }


def _add(
    run: CompareRunState,
    state: UnitState,
    type_: str,
    payload: dict[str, Any],
    statement: str,
    facts: str,
    severity: str | None = None,
) -> str:
    art = artefacts.mint(run_id=run.run_id, kind="manifest", text=facts)
    ev = artefacts.evidence(art)
    state.evidence[ev.evidence_id] = ev
    finding = run.factory.build(
        type_,  # type: ignore[arg-type]
        payload,
        statement=statement,
        evidence_ids=[ev.evidence_id],
        severity=severity,  # type: ignore[arg-type]
    )
    run.severities[finding.finding_id] = finding.severity
    state.findings.append(finding)
    return finding.finding_id


def _statement(row: ParityRow) -> str:
    where = row.specialist if row.field_type == "_all" else f"{row.specialist} {row.field_type}"
    return (
        f"{row.metric} for {where}: baseline {row.baseline_value}, candidate "
        f"{row.candidate_value}, delta {row.delta} over {row.n_items} items (flag {row.flag})."
    )


def flags(ctx: RunContext, state: UnitState) -> int:
    run: CompareRunState = state.data
    comp = _live(run)
    if comp is None:
        return 0
    comp.flags = evaluate_flags(comp.rows, run.rules)
    gap_by_index = {g.index: g for g in comp.flags.gaps}
    pd20_findings: dict[str, list[str]] = {}
    for idx, row in enumerate(comp.flags.rows):
        payload = _payload(run, row)
        severity = "blocking" if row.flag == "blocking" and idx not in gap_by_index else None
        _add(
            run,
            state,
            "parity_metric",
            payload,
            _statement(row),
            _facts("parity_metric", run, row),
            severity,
        )
        gap = gap_by_index.get(idx)
        if gap is None:
            continue
        gap_payload = {**payload, "gap_kind": gap.gap_kind, "pd20_fired": gap.pd20_fired}
        fid = _add(
            run,
            state,
            "parity_gap",
            gap_payload,
            f"{gap.gap_kind}: " + _statement(row),
            _facts("parity_gap", run, row, f" gap_kind={gap.gap_kind} pd20_fired={gap.pd20_fired}"),
        )
        if gap.pd20_fired:
            pd20_findings.setdefault(row.specialist, []).append(fid)
    for specialist in comp.flags.pd20_specialists:
        state.open_items.append(pd20_open_item(specialist, pd20_findings.get(specialist, [])))
    return len(comp.flags.rows)


def report(ctx: RunContext, state: UnitState) -> int:
    run: CompareRunState = state.data
    comp = _live(run)
    if comp is None or comp.flags is None:
        return 0
    assert run.base is not None
    assert run.cand is not None
    run.report = build_report(
        comparison_kind=run.task.comparison_kind,
        case_set_hash=run.case_set_hash,
        base=run.base,
        cand=run.cand,
        rows=comp.flags.rows,
        pd20_specialists=comp.flags.pd20_specialists,
        created_at=ctx.clock.now(),
    )
    fmt = run.task.output_format
    blobs: list[bytes] = []
    if fmt in ("json", "both"):
        blobs.append(run.report.model_dump_json(indent=2).encode())
    if fmt in ("md", "both"):
        blobs.append(to_markdown(run.report, run.base, run.cand).encode())
    for data in blobs:
        run.blob_refs.append(ctx.blobs.put(data, data_class=DataClass.SYSTEM).ref)
    return len(blobs)


def depends_on(run: CompareRunState) -> list[DependsOn]:
    return list({p.ref_id: p for p in run.parents}.values())
