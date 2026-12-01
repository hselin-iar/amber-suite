"""Scorecard (DOC2 §2.9): `reports/scorecard.md` and `reports/scorecard.json` from eval runs.

One row per (specialist, split, ablation, mode). A case is correct in one repeat when every gold
item is correct and no dangerous error occurred (an unanswerable case is correct when the run
abstained). Headlines come first: dangerous errors and unsupported claims (target 0). Gaps are
reported, not hidden: failed runs and abstentions have their own columns.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from statistics import median
from typing import Any

from amber.eval.harness import EvalRun
from amber.eval.results import EvalCaseResult
from amber.eval.stats import cluster_bootstrap_ci, pass_hat_k, seed_from, wilson_ci

__all__ = ["build_rows", "load_run", "write_scorecard"]

RESAMPLES = 2000


def case_correct(r: EvalCaseResult) -> bool:
    if not r.case_answerable:
        return r.abstained
    gold = [i for i in r.items if i.correct is not None]
    return (
        r.status in ("complete", "partial")
        and all(i.correct for i in gold)
        and not any(i.dangerous_error for i in r.items)
    )


def _p95(values: Sequence[int]) -> int:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round(0.95 * len(ordered)) - 1))]


def _row(run: EvalRun, specialist: str, results: list[EvalCaseResult]) -> dict[str, Any]:
    by_case: dict[str, list[EvalCaseResult]] = defaultdict(list)
    for r in results:
        by_case[r.case_id].append(r)
    for runs in by_case.values():
        runs.sort(key=lambda r: r.repeat)
    k = min(len(v) for v in by_case.values())
    p3 = pass_hat_k({c: [case_correct(r) for r in v] for c, v in by_case.items()}, k=k)
    fields = [s for r in results for i in r.items for s in i.field_scores]
    good = sum(1 for s in fields if s.score in ("exact", "tolerance_ok"))
    field_ci = wilson_ci(good, len(fields))
    per_case_field: dict[str, list[float]] = {
        c: [
            1.0 if s.score in ("exact", "tolerance_ok") else 0.0
            for r in v
            for i in r.items
            for s in i.field_scores
        ]
        or [0.0]
        for c, v in by_case.items()
    }
    point, lo, hi = cluster_bootstrap_ci(
        per_case_field, RESAMPLES, seed_from(run.manifest.case_set_hash, specialist, run.ablation)
    )
    run_ms = [r.latency.specialist_run_ms for r in results]
    return {
        "specialist": specialist,
        "split": run.split,
        "ablation": run.ablation,
        "mode": results[0].mode,
        "eval_run_id": run.manifest.eval_run_id,
        "case_set_hash": run.manifest.case_set_hash,
        "n_cases": len(by_case),
        "repeats": k,
        "dangerous_errors": sum(1 for r in results for i in r.items if i.dangerous_error),
        "unsupported_claims": sum(i.unsupported_claims for r in results for i in r.items),
        "claims_total": sum(i.claims_total for r in results for i in r.items),
        "pass_hat_k": p3.model_dump(),
        "field_accuracy": field_ci.model_dump(),
        "field_accuracy_cluster_ci": {"point": point, "lo": lo, "hi": hi},
        "omitted_fields": sum(1 for s in fields if s.score == "omitted"),
        "hallucinated_fields": sum(1 for s in fields if s.score == "hallucinated"),
        "abstained_runs": sum(1 for r in results if r.abstained),
        "failed_runs": sum(1 for r in results if r.status in ("error", "blocked")),
        "runs": len(results),
        "run_ms_p50": int(median(run_ms)),
        "run_ms_p95": _p95(run_ms),
    }


def build_rows(runs: Sequence[EvalRun]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for run in runs:
        per_spec: dict[str, list[EvalCaseResult]] = defaultdict(list)
        for r in run.results:
            per_spec[r.specialist].append(r)
        rows.extend(_row(run, s, rs) for s, rs in sorted(per_spec.items()))
    return sorted(rows, key=lambda r: (r["specialist"], r["split"], r["ablation"], r["mode"]))


def _pct(ci: dict[str, Any]) -> str:
    return f"{ci['k']}/{ci['n']} = {ci['rate']:.0%} [{ci['ci_low']:.0%}, {ci['ci_high']:.0%}]"


def _markdown(rows: list[dict[str, Any]]) -> str:
    out = [
        "# Scorecard",
        "",
        "Wilson 95% intervals; field accuracy also with a case-clustered bootstrap. "
        "Headline targets: dangerous errors 0, unsupported claims 0.",
        "",
        "## Headlines",
        "",
        "| specialist | split | ablation | mode | dangerous errors | unsupported claims / claims |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        out.append(
            f"| {r['specialist']} | {r['split']} | {r['ablation']} | {r['mode']} | "
            f"{r['dangerous_errors']} | {r['unsupported_claims']} / {r['claims_total']} |"
        )
    out += [
        "",
        "## Outcomes",
        "",
        "| specialist | split | ablation | mode | cases x repeats | pass^k | field accuracy "
        "| cluster CI | omitted / hallucinated | abstained / failed runs | run ms p50 / p95 |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        c = r["field_accuracy_cluster_ci"]
        out.append(
            f"| {r['specialist']} | {r['split']} | {r['ablation']} | {r['mode']} | "
            f"{r['n_cases']} x {r['repeats']} | {_pct(r['pass_hat_k'])} | "
            f"{_pct(r['field_accuracy'])} | [{c['lo']:.0%}, {c['hi']:.0%}] | "
            f"{r['omitted_fields']} / {r['hallucinated_fields']} | "
            f"{r['abstained_runs']} / {r['failed_runs']} | {r['run_ms_p50']} / {r['run_ms_p95']} |"
        )
    out += ["", "Eval runs: " + ", ".join(sorted({f"`{r['eval_run_id']}`" for r in rows})), ""]
    return "\n".join(out)


def write_scorecard(runs: Sequence[EvalRun], reports: Path = Path("reports")) -> tuple[Path, Path]:
    rows = build_rows(runs)
    reports.mkdir(parents=True, exist_ok=True)
    md, js = reports / "scorecard.md", reports / "scorecard.json"
    md.write_text(_markdown(rows))
    js.write_text(json.dumps({"rows": rows}, sort_keys=True, indent=2) + "\n")
    return md, js


def load_run(out_dir: Path) -> EvalRun:
    from amber.eval.results import EvalRunManifest

    manifest = EvalRunManifest.model_validate_json((out_dir / "manifest.json").read_text())
    results = [
        EvalCaseResult.model_validate_json(line)
        for line in (out_dir / "cases.jsonl").read_text().splitlines()
        if line
    ]
    side = json.loads((out_dir / "run.json").read_text())
    return EvalRun(out_dir, manifest, results, side["split"], side["ablation"])
