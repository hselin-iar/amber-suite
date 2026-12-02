"""B8 integration tests: locked splits, sealed guard, ablation refusals, and Track B eval."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from amber.eval import splits
from amber.eval.ablations import AblationUnsupported, RunConfig, get_ablation
from amber.eval.harness import get_runner, load_scorers, run_eval
from amber.eval.scorecard import build_rows


def test_track_b_splits_verify_against_lockfile_and_sealed_refused() -> None:
    dev_cases, dev_hash = splits.materialise("dev")
    adv_cases, adv_hash = splits.materialise("adversarial")
    ood_cases, ood_hash = splits.materialise("ood")
    assert dev_hash.startswith("sha256:")
    assert adv_hash.startswith("sha256:")
    assert ood_hash.startswith("sha256:")
    assert {c.specialist for c in dev_cases} >= {
        "spec_submittal_compliance",
        "schedule_delivery_risk",
        "bid_leveling",
    }
    assert len(adv_cases) >= 9
    assert len(ood_cases) >= 9
    with pytest.raises(splits.SealedSplitRefused):
        splits.materialise("sealed")


@pytest.mark.asyncio
async def test_track_b_runners_refuse_unsupported_ablation_flags() -> None:
    load_scorers()
    cases, _ = splits.materialise("dev")
    by_sp = {c.specialist: c for c in cases}
    for sp_id in ("spec_submittal_compliance", "schedule_delivery_risk", "bid_leveling"):
        runner = get_runner(sp_id)
        for ablation_id in ("A3", "A4", "A5", "A6", "A7"):
            cfg = get_ablation(ablation_id).apply(RunConfig(mode="pipeline", profile="cloud"))
            with pytest.raises(AblationUnsupported):
                await runner(by_sp[sp_id], cfg, 1)


def test_track_b_dev_subset_scores_cleanly_in_pipeline_and_agentic(tmp_path: Path) -> None:
    load_scorers()
    cases, digest = splits.materialise("dev")
    # Pick 1 representative case per specialist to verify full harness end-to-end quickly
    by_sp: dict[str, list[object]] = {}
    for c in cases:
        by_sp.setdefault(c.specialist, []).append(c)
    sample = [
        by_sp["spec_submittal_compliance"][0],
        by_sp["schedule_delivery_risk"][0],
        by_sp["bid_leveling"][0],
    ]
    for mode in ("pipeline", "agentic"):
        cfg = RunConfig(mode=mode, profile="cloud")  # type: ignore[arg-type]
        eval_run = asyncio.run(
            run_eval(
                sample,  # type: ignore[arg-type]
                split="dev",
                case_set_hash=digest,
                config=cfg,
                repeats=1,
                reports=tmp_path / mode,
            )
        )
        rows = build_rows([eval_run])
        assert rows
        for row in rows:
            assert int(row["dangerous_errors"]) == 0
            assert int(row["unsupported_claims"]) == 0
            assert int(row["failed_runs"]) == 0
        assert all(r.status not in ("error", "blocked") for r in eval_run.results)
