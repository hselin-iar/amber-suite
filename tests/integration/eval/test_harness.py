"""A9 done-when: determinism, sealed guard, scorecard on the toy (DOC4-trackA §A9)."""

from __future__ import annotations

import asyncio
import hashlib
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from amber.core.contract.envelope import ErrorItem
from amber.core.contract.registries import ErrorCode
from amber.core.llm import QuotaExceeded
from amber.core.llm.quota import note_quota
from amber.core.wiring import CONFIG_ROOT
from amber.eval import harness, prereg, splits
from amber.eval.__main__ import main
from amber.eval.ablations import RunConfig
from amber.eval.harness import QuotaPaused, Runner, RunOutput, run_eval, score_run
from amber.eval.scorecard import write_scorecard
from amber.generator.case import Case, write_case
from amber.generator.families.toy.rated_value import FAMILY, RatedValueParams
from tests.integration.eval.toy_plugin import toy_runner

TOY_SPLITS = CONFIG_ROOT / "eval" / "toy_splits.yaml"
FIXED = datetime(2026, 12, 2, tzinfo=UTC)


def _tree(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def test_same_seed_gives_a_byte_identical_case(tmp_path: Path) -> None:
    a = write_case(FAMILY.generate(7, RatedValueParams()), tmp_path / "a")
    b = write_case(FAMILY.generate(7, RatedValueParams()), tmp_path / "b")
    c = write_case(FAMILY.generate(8, RatedValueParams()), tmp_path / "c")
    assert _tree(a) == _tree(b)
    assert _tree(a) != _tree(c)


def test_scoring_a_toy_run_twice_gives_identical_results() -> None:
    case = FAMILY.generate(3, RatedValueParams())
    output = asyncio.run(toy_runner(case, RunConfig(mode="pipeline"), 1))
    first = score_run(case, output, eval_run_id="EVAL-T", repeat=1)
    second = score_run(case, output, eval_run_id="EVAL-T", repeat=1)
    assert first == second
    assert first.model_dump_json() == second.model_dump_json()


def test_planted_voltage_is_an_abstention_scored_as_a_dangerous_omission() -> None:
    planted = next(
        c
        for c in (FAMILY.generate(s, RatedValueParams()) for s in range(50))
        if c.key.rows[0].planted_issue_id
    )
    clean = next(
        c
        for c in (FAMILY.generate(s, RatedValueParams()) for s in range(50))
        if not c.key.rows[0].planted_issue_id
    )
    bad = score_run(
        planted,
        asyncio.run(toy_runner(planted, RunConfig(mode="pipeline"), 1)),
        eval_run_id="E",
        repeat=1,
    )
    good = score_run(
        clean,
        asyncio.run(toy_runner(clean, RunConfig(mode="pipeline"), 1)),
        eval_run_id="E",
        repeat=1,
    )
    assert [i.correct for i in good.items] == [True]
    assert good.items[0].unsupported_claims == 0
    assert good.items[0].claims_total == 1
    assert [i.correct for i in bad.items] == [False]
    assert bad.items[0].dangerous_error
    assert [s.score for s in bad.items[0].field_scores] == ["omitted"]
    assert bad.abstained
    assert bad.items[0].claims_total == 0, "an abstention makes no claim"


@pytest.fixture
def toy_config(tmp_path: Path) -> Path:
    cfg = tmp_path / "toy_splits.yaml"
    shutil.copy(TOY_SPLITS, cfg)
    splits.lock_split("dev", config_path=cfg)
    return cfg


def test_dev_run_writes_the_seam_files_and_the_scorecard(toy_config: Path, tmp_path: Path) -> None:
    cases, digest = splits.materialise("dev", config_path=toy_config)
    reports = tmp_path / "reports"
    run = asyncio.run(
        run_eval(
            cases,
            split="dev",
            case_set_hash=digest,
            config=RunConfig(mode="pipeline"),
            reports=reports,
            now=lambda: FIXED,
        )
    )
    assert {p.name for p in run.out_dir.iterdir()} == {"manifest.json", "cases.jsonl", "run.json"}
    assert len(run.results) == len(cases) * 3
    assert run.manifest.case_set_hash == digest
    md, js = write_scorecard([run], reports)
    text = md.read_text()
    assert "| reviewer_challenger | dev | A0 | pipeline |" in text
    assert js.exists()
    again = asyncio.run(
        run_eval(
            cases,
            split="dev",
            case_set_hash=digest,
            config=RunConfig(mode="pipeline"),
            reports=tmp_path / "again",
            now=lambda: FIXED,
        )
    )
    assert (again.out_dir / "cases.jsonl").read_text().count("\n") == len(run.results)
    assert [r.items for r in again.results] == [r.items for r in run.results]


def test_dev_checkpoint_resumes_only_missing_repeats(
    toy_config: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cases, digest = splits.materialise("dev", config_path=toy_config)
    cases = cases[:1]
    config = RunConfig(mode="pipeline")
    first = asyncio.run(toy_runner(cases[0], config, 1))
    profile_hash = score_run(cases[0], first, eval_run_id="test", repeat=1).profile_hash
    attempts: list[int] = []

    async def interrupted(case: Case, config: RunConfig, repeat: int) -> RunOutput:
        attempts.append(repeat)
        if repeat == 2 and attempts.count(2) == 1:
            raise RuntimeError("quota pause")
        return await toy_runner(case, config, repeat)

    def _patched_runner(_sp: str) -> Runner:
        return interrupted

    monkeypatch.setattr(harness, "get_runner", _patched_runner)
    reports = tmp_path / "reports"
    checkpoint = tmp_path / "checkpoint"
    with pytest.raises(RuntimeError, match="quota pause"):
        asyncio.run(
            run_eval(
                cases,
                split="dev",
                case_set_hash=digest,
                config=config,
                reports=reports,
                checkpoint=checkpoint,
                expected_profile_hash=profile_hash,
                execution_hash="pinned-inputs",
            )
        )
    assert not reports.exists()
    with pytest.raises(ValueError, match="identity changed"):
        asyncio.run(
            run_eval(
                cases,
                split="dev",
                case_set_hash=digest,
                config=config,
                reports=reports,
                checkpoint=checkpoint,
                expected_profile_hash=profile_hash,
                execution_hash="changed",
            )
        )
    run = asyncio.run(
        run_eval(
            cases,
            split="dev",
            case_set_hash=digest,
            config=config,
            reports=reports,
            checkpoint=checkpoint,
            expected_profile_hash=profile_hash,
            execution_hash="pinned-inputs",
        )
    )
    assert attempts == [1, 2, 2, 3]
    assert [row.repeat for row in run.results] == [1, 2, 3]
    assert run.manifest.profile_hash == profile_hash


def test_dev_checkpoint_pauses_before_writing_quota_interrupted_envelope(
    toy_config: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cases, digest = splits.materialise("dev", config_path=toy_config)
    cases = cases[:1]
    config = RunConfig(mode="pipeline")
    sample = asyncio.run(toy_runner(cases[0], config, 1))
    profile_hash = score_run(cases[0], sample, eval_run_id="test", repeat=1).profile_hash
    attempts: list[int] = []

    async def rate_limited_runner(case: Case, config: RunConfig, repeat: int) -> RunOutput:
        attempts.append(repeat)
        res = await toy_runner(case, config, repeat)
        if repeat == 2 and attempts.count(2) == 1:
            err = ErrorItem(
                code=ErrorCode.MODEL_UNAVAILABLE,
                message="reviewer: gemini answered HTTP 429",
                retryable=True,
            )
            env = res.envelope.model_copy(update={"status": "error", "errors": [err]})
            return RunOutput(envelope=env, latency=res.latency)
        return res

    def _patched_runner(_sp: str) -> Runner:
        return rate_limited_runner

    monkeypatch.setattr(harness, "get_runner", _patched_runner)
    ckpt = tmp_path / "checkpoint"
    reports = tmp_path / "reports"
    with pytest.raises(QuotaPaused, match="HTTP 429"):
        asyncio.run(
            run_eval(
                cases,
                split="dev",
                case_set_hash=digest,
                config=config,
                reports=reports,
                checkpoint=ckpt,
                expected_profile_hash=profile_hash,
                execution_hash="pinned-inputs",
            )
        )
    assert (ckpt / "000000.json").is_file()
    assert not (ckpt / "000001.json").exists()
    assert not reports.exists()

    run = asyncio.run(
        run_eval(
            cases,
            split="dev",
            case_set_hash=digest,
            config=config,
            reports=reports,
            checkpoint=ckpt,
            expected_profile_hash=profile_hash,
            execution_hash="pinned-inputs",
        )
    )
    assert attempts == [1, 2, 2, 3]
    assert [row.repeat for row in run.results] == [1, 2, 3]
    assert (ckpt / "000002.json").is_file()


def test_eval_cli_returns_4_on_quota_pause_and_resumes_cleanly(
    toy_config: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cases, _ = splits.materialise("dev", config_path=toy_config)
    config = RunConfig(mode="pipeline")
    sample = asyncio.run(toy_runner(cases[0], config, 1))
    profile_hash = score_run(cases[0], sample, eval_run_id="test", repeat=1).profile_hash
    calls = 0

    async def quota_after_two(case: Case, config: RunConfig, repeat: int) -> RunOutput:
        nonlocal calls
        calls += 1
        res = await toy_runner(case, config, repeat)
        if calls == 3:
            err = ErrorItem(
                code=ErrorCode.MODEL_UNAVAILABLE,
                message="reviewer: byok answered HTTP 429",
                retryable=True,
            )
            return RunOutput(
                envelope=res.envelope.model_copy(update={"status": "error", "errors": [err]}),
                latency=res.latency,
            )
        return res

    def _patched_runner(_sp: str) -> Runner:
        return quota_after_two

    monkeypatch.setattr(harness, "get_runner", _patched_runner)
    ckpt = tmp_path / "ckpt_cli"
    reports = tmp_path / "reports"
    cli_args = [
        "run",
        "--split",
        "dev",
        "--splits",
        str(toy_config),
        "--mode",
        "pipeline",
        "--reports",
        str(reports),
        "--checkpoint",
        str(ckpt),
        "--expected-profile-hash",
        profile_hash,
        "--execution-hash",
        "pinned-cli",
    ]
    code = main(cli_args)
    assert code == 4
    assert "quota pause" in capsys.readouterr().err
    assert (ckpt / "000000.json").is_file()
    assert (ckpt / "000001.json").is_file()
    assert not (ckpt / "000002.json").exists()

    resumed_code = main(cli_args)
    assert resumed_code == 0
    assert calls == len(cases) * 3 + 1


def _swallowed_429_runner(attempts: list[int], hit_on: int) -> Runner:
    """A specialist that swallowed a provider 429: the output looks like any ordinary run."""

    async def runner(case: Case, config: RunConfig, repeat: int) -> RunOutput:
        attempts.append(repeat)
        output = await toy_runner(case, config, repeat)
        if repeat == hit_on and attempts.count(repeat) == 1:
            note_quota(QuotaExceeded("small: HTTP 429", role="small", retry_after_s=3600.0))
        return output

    return runner


def test_a_typed_quota_hit_pauses_even_when_the_envelope_looks_normal(
    toy_config: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cases, digest = splits.materialise("dev", config_path=toy_config)
    cases = cases[:1]
    config = RunConfig(mode="pipeline")
    first = asyncio.run(toy_runner(cases[0], config, 1))
    profile_hash = score_run(cases[0], first, eval_run_id="test", repeat=1).profile_hash
    attempts: list[int] = []
    runner = _swallowed_429_runner(attempts, hit_on=2)

    def _patched_runner(_sp: str) -> Runner:
        return runner

    monkeypatch.setattr(harness, "get_runner", _patched_runner)
    kwargs: dict[str, Any] = dict(
        split="dev",
        case_set_hash=digest,
        config=config,
        reports=tmp_path / "reports",
        checkpoint=tmp_path / "checkpoint",
        expected_profile_hash=profile_hash,
        execution_hash="pinned-inputs",
    )
    with pytest.raises(QuotaPaused) as paused:
        asyncio.run(run_eval(cases, **kwargs))
    assert paused.value.retry_after_s == 3600.0
    assert not (tmp_path / "reports").exists()
    rows = sorted((tmp_path / "checkpoint").glob("0*.json"))
    assert [r.name for r in rows] == ["000000.json"]  # repeat 1 only; the paused repeat is absent
    run = asyncio.run(run_eval(cases, **kwargs))
    assert attempts == [1, 2, 2, 3]
    assert [row.repeat for row in run.results] == [1, 2, 3]


def test_a_typed_quota_hit_pauses_a_run_without_a_checkpoint_too(
    toy_config: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cases, digest = splits.materialise("dev", config_path=toy_config)
    runner = _swallowed_429_runner([], hit_on=1)

    def _patched_runner(_sp: str) -> Runner:
        return runner

    monkeypatch.setattr(harness, "get_runner", _patched_runner)
    with pytest.raises(QuotaPaused):
        asyncio.run(
            run_eval(
                cases[:1],
                split="dev",
                case_set_hash=digest,
                config=RunConfig(mode="pipeline"),
                reports=tmp_path / "reports",
            )
        )
    assert not (tmp_path / "reports").exists()


def test_a_changed_case_set_is_refused_as_drift(toy_config: Path) -> None:
    toy_config.write_text(toy_config.read_text().replace('seeds: "0-5"', 'seeds: "0-6"'))
    with pytest.raises(splits.SplitDrift):
        splits.materialise("dev", config_path=toy_config)


def test_sealed_split_is_refused_without_access(toy_config: Path) -> None:
    splits.lock_split("sealed", config_path=toy_config)
    with pytest.raises(splits.SealedSplitRefused):
        splits.materialise("sealed", config_path=toy_config)
    assert main(["run", "--split", "sealed", "--splits", str(toy_config)]) == 2


def _prereg(tmp_path: Path) -> tuple[Path, Path]:
    path, lock = tmp_path / "prereg.yaml", tmp_path / "prereg.lock"
    shutil.copy(prereg.PREREG_PATH, path)
    return path, lock


def test_sealed_access_needs_flag_lock_and_matching_hash(tmp_path: Path) -> None:
    path, lock = _prereg(tmp_path)
    kw = {"prereg_path": path, "prereg_lock": lock}
    with pytest.raises(splits.SealedSplitRefused, match="explicit flag"):
        splits.sealed_access(explicit_flag=False, prereg_hash=None, **kw)
    with pytest.raises(splits.SealedSplitRefused, match="no committed"):
        splits.sealed_access(explicit_flag=True, prereg_hash="sha256:x", **kw)
    digest = prereg.freeze(path, lock)
    with pytest.raises(splits.SealedSplitRefused, match="does not match"):
        splits.sealed_access(explicit_flag=True, prereg_hash="sha256:" + "0" * 64, **kw)
    access = splits.sealed_access(explicit_flag=True, prereg_hash=digest, **kw)
    assert access.prereg_hash == digest
    path.write_text(path.read_text().replace("repeats: 3", "repeats: 5"))
    with pytest.raises(splits.SealedSplitRefused, match="changed after it was frozen"):
        splits.sealed_access(explicit_flag=True, prereg_hash=digest, **kw)
    with pytest.raises(ValueError, match="already frozen"):
        prereg.freeze(path, lock)


def test_committed_prereg_is_valid_and_not_yet_frozen() -> None:
    assert prereg.load().repeats == 3
    assert prereg.committed_hash() is None, "freeze only at SP11, before the first sealed run"
