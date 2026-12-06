"""A13 row 16: deployment/compare/*, steps/compare_runs, eval/parity_recompute, the `parity`
generator family, the private_deployment scorer, ParityReportRepo and `amber-deploy compare`
(DOC3-private_deployment §P.3.8, §P.10, §P.11; DOC4 §A13 item 4)."""

from __future__ import annotations

import ast
import io
import json
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from amber.core.contract.envelope import Envelope
from amber.core.contract.finding import Confidence, Finding, Value
from amber.core.contract.registries import ErrorCode
from amber.core.contract.tasks.deployment import (
    EvalCaseResult,
    EvalFieldScore,
    EvalHardwareProfile,
    EvalItemResult,
    EvalModelEntryView,
    EvalRunManifest,
    LatencySample,
    ParityReport,
)
from amber.core.store import open_store, sqlite_url
from amber.core.store.repos.deployment import ParityReportRepo
from amber.deployment import outcome_digest as dp_outcome_digest
from amber.deployment.cli import main as cli_main
from amber.deployment.compare import (
    CompareRefused,
    EvalRun,
    align_by_subject_key,
    build_report,
    case_aggs,
    disclosure,
    item_right,
    lint_disclosure,
    load_eval_run,
    outcome_digest,
    paired_cluster_delta,
    parity_rules,
    seed_for,
    to_markdown,
)
from amber.deployment.config import load_rulepack
from amber.deployment.steps.compare_runs import Comparison, compute
from amber.eval.digest import outcome_digest as eval_outcome_digest
from amber.eval.harness import load_scorers
from amber.eval.scorers import get_scorer
from amber.eval.scorers.deployment import score_disclosure_lint_pass, score_parity_row_agreement
from amber.generator.case import Case
from amber.generator.families.deployment.parity import FAMILY, SCENARIOS, ParityParams

REPO_ROOT = Path(__file__).resolve().parents[3]
RULES = parity_rules(load_rulepack(REPO_ROOT / "config" / "rulepacks" / "deployment.yaml"))
SHA_CASE = "sha256:" + "a" * 64
SHA_PROF_A = "sha256:" + "1" * 64
SHA_PROF_B = "sha256:" + "2" * 64
NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
SPEC = "spec_submittal_compliance"
SCOPES = ["per_llm_call", "per_specialist_run", "end_to_end"]
FIXTURE = REPO_ROOT / "tests" / "fixtures" / "deployment" / "parity"


def _item(
    case_id: str,
    *,
    correct: bool | None = True,
    dangerous: bool = False,
    digest: str = "sha256:" + "9" * 64,
    finding: bool = True,
    score: str = "exact",
) -> EvalItemResult:
    return EvalItemResult(
        subject_key=f"SK-{case_id.replace('-', '')[:26].ljust(26, 'A')}",
        finding_type="spec_mismatch" if finding else None,
        severity="blocking" if finding else None,
        outcome_digest=digest if finding else None,
        correct=correct,
        dangerous_error=dangerous,
        field_scores=[EvalFieldScore(field_type="requirement_id", score=score)],  # type: ignore[arg-type]
        claims_total=2,
        claims_first_pass_verified=2,
        json_valid_first_try=True,
        json_valid_after_repair=True,
        wrong_valid_schema=False,
    )


def _case(
    eval_run_id: str,
    case_id: str,
    *,
    repeat: int = 1,
    profile_hash: str = SHA_PROF_A,
    cold: bool = False,
    run_ms: int = 800,
    abstained: bool = False,
    items: list[EvalItemResult] | None = None,
    **item_kw: Any,
) -> EvalCaseResult:
    return EvalCaseResult(
        eval_run_id=eval_run_id,
        case_id=case_id,
        specialist=SPEC,
        repeat=repeat,
        case_answerable=True,
        status="abstained" if abstained else "complete",
        abstained=abstained,
        run_id=f"RUN-{eval_run_id}-{case_id}-{repeat}",
        correlation_id=f"COR-{eval_run_id}-{case_id}-{repeat}",
        profile_hash=profile_hash,
        prompt_version="sc@v1",
        rule_pack_version="sc-0.1.0",
        mode="pipeline",
        items=items if items is not None else [_item(case_id, **item_kw)],
        latency=LatencySample(
            per_llm_call_ms=[200, 300],
            specialist_run_ms=run_ms,
            end_to_end_ms=run_ms + 100,
            cold=cold,
        ),
    )


def _manifest(
    eval_run_id: str,
    profile_hash: str,
    *,
    n_cases: int = 4,
    repeats: int = 3,
    gpu: str | None = "SYN-GPU",
    case_set_hash: str = SHA_CASE,
    superseded_by: str | None = None,
) -> EvalRunManifest:
    return EvalRunManifest(
        eval_run_id=eval_run_id,
        case_set_hash=case_set_hash,
        protocol_hash=None,
        profile_hash=profile_hash,
        models=[
            EvalModelEntryView(
                alias="mid",
                location="LOCAL",
                provider="llamacpp",
                model_id="syn-mid",
                weights_sha256="sha256:" + "d" * 64,
                quant="Q4_K_M",
            )
        ],
        hardware=EvalHardwareProfile(gpu=gpu, vram_mb=24576) if gpu else None,
        n_cases=n_cases,
        repeats=repeats,
        specialists=[SPEC],
        created_at=NOW,
        superseded_by=superseded_by,
    )


def _no_mut(i: int, r: int) -> dict[str, Any]:
    return {}


def _wrong4(i: int, r: int) -> dict[str, Any]:
    return {"correct": False, "score": "wrong"} if i == 4 else {}


def _runs(
    cand_mut: Callable[[int, int], dict[str, Any]] = _no_mut, n: int = 4, repeats: int = 3
) -> tuple[EvalRun, EvalRun]:
    base = [
        _case("EVAL-BASE", f"SYN-C-{i}", repeat=r)
        for i in range(1, n + 1)
        for r in range(1, repeats + 1)
    ]
    cand = [cand_mut(i, r) for i in range(1, n + 1) for r in range(1, repeats + 1)]
    cand_cases = [
        _case("EVAL-CAND", f"SYN-C-{i}", repeat=r, profile_hash=SHA_PROF_B, **kw)
        for (i, r), kw in zip(
            [(i, r) for i in range(1, n + 1) for r in range(1, repeats + 1)], cand, strict=True
        )
    ]
    return (
        EvalRun(
            _manifest("EVAL-BASE", SHA_PROF_A, n_cases=n, repeats=repeats),
            tuple(base),
            "sha256:" + "b" * 64,
            "sha256:" + "b" * 64,
        ),
        EvalRun(
            _manifest("EVAL-CAND", SHA_PROF_B, n_cases=n, repeats=repeats),
            tuple(cand_cases),
            "sha256:" + "c" * 64,
            "sha256:" + "c" * 64,
        ),
    )


def _compute(base: EvalRun, cand: EvalRun, **kw: Any) -> Comparison:
    args: dict[str, Any] = {
        "case_set_hash": SHA_CASE,
        "comparison_kind": "cloud_vs_private",
        "specialists": None,
        "latency_scopes": SCOPES,
        "resamples": 200,
        "rules": RULES,
    }
    args.update(kw)
    return compute(base, cand, **args)


def _row(comp: Comparison, metric: str, **kw: Any) -> Any:
    assert comp.flags is not None
    for r in comp.flags.rows:
        if r.metric == metric and all(getattr(r, k) == v for k, v in kw.items()):
            return r
    raise AssertionError(f"no row {metric} {kw}")


# --- outcome digest, alignment, item_right ------------------------------------------------------


def test_outcome_digest_ignores_evidence_ids() -> None:
    f1 = Finding(
        finding_id="FND-11111111111111111111111111",
        subject_key="SK-AAAAAAAAAAAAAAAAAAAAAAAAAA",
        type="spec_mismatch",
        statement="first wording",
        severity="blocking",
        values=[Value(field="b", value="2", status="ok", evidence_ids=["EV-1"])],
        confidence=Confidence(
            band="high", kind="extraction", method="rule", calibration="uncalibrated"
        ),
        evidence_ids=["EV-1"],
        reviewer_role="operator",
        payload={"note": "one"},
    )
    f2 = f1.model_copy(
        update={
            "finding_id": "FND-22222222222222222222222222",
            "statement": "completely different wording",
            "evidence_ids": ["EV-2"],
            "values": [Value(field="b", value="2", status="ok", evidence_ids=["EV-2"])],
            "payload": {"note": "two"},
        }
    )
    f3 = f1.model_copy(update={"severity": "review"})
    assert outcome_digest(f1) == outcome_digest(f2)
    assert outcome_digest(f1) != outcome_digest(f3)
    # the public export and the harness digest agree (DOC3 §P.2.7 seam)
    assert dp_outcome_digest(f1) == eval_outcome_digest(f1) == outcome_digest(f1)


def test_item_right_rules() -> None:
    right, wrong = _item("SYN-C-1"), _item("SYN-C-1", correct=False)
    assert item_right([right, right, wrong], "majority") is True
    assert item_right([right, right, wrong], "all") is False
    assert item_right([right, wrong, None], "majority") is False
    assert item_right([right, right, right], "all") is True
    assert item_right([], "majority") is False


def test_align_disagreement_lands_on_the_same_key() -> None:
    base = [_case("B", "SYN-C-1", repeat=r) for r in (1, 2, 3)]
    cand = [
        _case("C", "SYN-C-1", repeat=r, digest="sha256:" + "8" * 64, correct=False)
        for r in (1, 2, 3)
    ]
    aligned = align_by_subject_key(base, cand)
    assert len(aligned) == 1
    (item,) = aligned.values()
    assert item.kind == "both"


def test_align_omission_and_extra() -> None:
    base = [_case("B", "SYN-C-1", repeat=r) for r in (1, 2, 3)]
    extra = _item("SYN-C-1-EXTRA", correct=None)
    cand = [
        _case(
            "C", "SYN-C-1", repeat=r, items=[_item("SYN-C-1", finding=False, correct=False), extra]
        )
        for r in (1, 2, 3)
    ]
    kinds = sorted(i.kind for i in align_by_subject_key(base, cand).values())
    assert kinds == ["extra", "omission"]


def test_align_refuses_two_items_for_one_subject() -> None:
    dup = [_case("B", "SYN-C-1", items=[_item("SYN-C-1"), _item("SYN-C-1")])]
    with pytest.raises(ValueError, match="two items"):
        case_aggs(dup)


# --- metrics (hand computed) ----------


def test_metrics_hand_computed() -> None:
    # case 4, repeat 2: candidate wrong; case 1 repeat 1 is cold in both runs
    def mut(i: int, r: int) -> dict[str, Any]:
        kw: dict[str, Any] = {"cold": i == 1 and r == 1, "run_ms": 1000}
        if i == 4 and r == 2:
            kw |= {"correct": False, "score": "wrong", "digest": "sha256:" + "7" * 64}
        return kw

    base, cand = _runs(mut)
    base = EvalRun(
        base.manifest,
        tuple(
            c.model_copy(
                update={
                    "latency": c.latency.model_copy(
                        update={"cold": c.case_id == "SYN-C-1" and c.repeat == 1}
                    )
                }
            )
            for c in base.cases
        ),
        base.manifest_sha256,
        base.cases_sha256,
    )
    comp = _compute(base, cand)
    acc = _row(comp, "per_field_accuracy", field_type="_all")
    assert acc.baseline_value == Decimal("1.000000")
    assert acc.candidate_value == Decimal("0.916667")  # 11 of 12 field scores
    assert acc.delta == Decimal("-0.083333")
    assert acc.flag == "none"
    assert acc.n_items == 4
    assert _row(comp, "pass3_rate").candidate_value == Decimal("0.750000")
    assert _row(comp, "agreement_2x2").counts == {
        "both_right": 4,
        "baseline_only": 0,
        "candidate_only": 0,
        "both_wrong": 0,
    }  # majority rule: case 4 is right in 2 of 3 repeats
    assert _row(comp, "per_item_agreement").candidate_value == Decimal("1.000000")
    warm = _row(comp, "latency_p50_ms", scope="per_specialist_run", cold=False)
    assert warm.baseline_value == Decimal("800.000000")
    assert warm.candidate_value == Decimal("1000.000000")
    cold = _row(comp, "latency_p50_ms", scope="per_specialist_run", cold=True)
    assert cold.n_items == 4
    assert cold.candidate_value == Decimal("1000.000000")
    dang = _row(comp, "dangerous_error_rate")
    assert dang.counts == {"baseline": 0, "candidate": 0, "items": 4}
    assert dang.flag == "none"
    assert not any(r.metric == "tool_calls_per_item" for r in comp.flags.rows)  # type: ignore[union-attr]


def test_metrics_omission_is_not_hallucination() -> None:
    def mut(i: int, r: int) -> dict[str, Any]:
        return (
            {"score": "omitted", "correct": False}
            if i == 1
            else {"score": "hallucinated", "correct": None}
            if i == 2
            else {}
        )

    comp = _compute(*_runs(mut))
    hall = _row(comp, "hallucinated_field_rate")
    assert hall.baseline_value == Decimal("0.000000")
    assert hall.candidate_value == Decimal("0.333333")  # 3 hallucinated of 9 emitted
    acc = _row(comp, "per_field_accuracy", field_type="requirement_id")
    assert acc.candidate_value == Decimal("0.666667")  # 6 right of 9 gold (omitted counts)


def test_process_metrics_only_for_agentic_vs_pipeline() -> None:
    comp = _compute(*_runs(), comparison_kind="agentic_vs_pipeline")
    row = _row(comp, "tool_calls_per_item")
    assert row.baseline_value is None  # tool_calls not recorded: missing, never zero


# --- bootstrap ----------


def test_bootstrap_paired_reproducible() -> None:
    seed = seed_for(SHA_CASE, "EVAL-BASE", "EVAL-CAND")
    assert (
        seed
        == seed_for(SHA_CASE, "EVAL-BASE", "EVAL-CAND")
        != seed_for(SHA_CASE, "EVAL-CAND", "EVAL-BASE")
    )
    base = [1.0, 0.0, 1.0, 1.0, 0.0]

    def mean(xs: Any) -> float:
        return sum(xs) / len(xs)

    a = paired_cluster_delta(base, base, mean, 500, seed)
    assert a == paired_cluster_delta(base, base, mean, 500, seed)
    assert a == (0.0, 0.0, 0.0)  # pairing kept: same indices on both sides
    c1 = _compute(*_runs(_wrong4))
    c2 = _compute(*_runs(_wrong4))
    r1, r2 = (
        _row(c1, "per_field_accuracy", field_type="_all"),
        _row(c2, "per_field_accuracy", field_type="_all"),
    )
    assert r1.delta_ci95 is not None
    assert r1.delta_ci95 == r2.delta_ci95


def test_single_case_has_no_interval() -> None:
    comp = _compute(
        *_runs(n=1),
    )
    assert _row(comp, "per_field_accuracy", field_type="_all").delta_ci95 is None


# --- flags, PD-20 ----------


def test_pd20_count_rule() -> None:
    fired = _compute(*_runs(lambda i, r: {"dangerous": True, "correct": False} if i == 1 else {}))
    assert fired.flags is not None
    assert fired.flags.pd20_specialists == [SPEC]
    row = _row(fired, "dangerous_error_rate")
    assert row.flag == "blocking"
    assert row.tolerance == "candidate<=baseline"
    assert [g.gap_kind for g in fired.flags.gaps if g.pd20_fired] == ["dangerous_error_excess"]

    def both(i: int, r: int) -> dict[str, Any]:
        return {"dangerous": True, "correct": False} if i == 1 else {}

    base, cand = _runs(both)
    base = EvalRun(
        base.manifest,
        tuple(
            _case("EVAL-BASE", c.case_id, repeat=c.repeat, **both(int(c.case_id[-1]), c.repeat))
            for c in base.cases
        ),
        base.manifest_sha256,
        base.cases_sha256,
    )
    equal = _compute(base, cand)
    assert equal.flags is not None
    assert equal.flags.pd20_specialists == []
    assert _row(equal, "dangerous_error_rate").flag == "none"


def test_review_flags_use_rulepack_tolerances() -> None:
    def abstain(i: int, r: int) -> dict[str, Any]:
        # the harness writes the gold key the abstaining run did not emit as an omission entry
        omitted = _item(f"SYN-C-{i}", finding=False, correct=False, score="omitted")
        return {"abstained": True, "items": [omitted]} if i <= 2 else {}

    comp = _compute(*_runs(abstain))
    abst = _row(comp, "abstention_rate_answerable")
    assert abst.delta == Decimal("0.500000")
    assert abst.flag == "review"
    assert abst.tolerance == Decimal("0.2")
    assert any(g.gap_kind == "abstention_above_tolerance" for g in comp.flags.gaps)  # type: ignore[union-attr]


def test_unsupported_claims_are_blocking() -> None:
    def mut(i: int, r: int) -> dict[str, Any]:
        if i != 1:
            return {}
        item = _item("SYN-C-1").model_copy(
            update={"unsupported_claims": 1, "claims_first_pass_verified": 1}
        )
        return {"items": [item]}

    comp = _compute(*_runs(mut))
    assert _row(comp, "unsupported_claim_rate").flag == "blocking"


# --- refusals (fail closed) ----------


def _refused(base: EvalRun, cand: EvalRun, **kw: Any) -> CompareRefused:
    with pytest.raises(CompareRefused) as info:
        _compute(base, cand, **kw)
    return info.value


def test_unequal_case_set_is_refused() -> None:
    assert _refused(*_runs(), case_set_hash="sha256:" + "f" * 64).field == "/task/case_set_hash"


def test_missing_case_is_refused() -> None:
    base, cand = _runs()
    short = EvalRun(cand.manifest, tuple(c for c in cand.cases if c.case_id != "SYN-C-4"), "", "")
    assert _refused(base, short).code == ErrorCode.SCHEMA_INVALID


def test_missing_repeat_and_too_few_repeats_are_refused() -> None:
    base, cand = _runs()
    gap = EvalRun(cand.manifest, cand.cases[:-1], "", "")
    assert "repeats" in _refused(base, gap).message
    assert "min_repeats" in _refused(*_runs(repeats=2)).message


def test_profile_mismatch_is_refused() -> None:
    base, cand = _runs()
    odd = EvalRun(
        cand.manifest,
        (*cand.cases[:-1], cand.cases[-1].model_copy(update={"profile_hash": SHA_PROF_A})),
        "",
        "",
    )
    assert "another profile" in _refused(base, odd).message


def test_superseded_and_cpu_only_are_refused() -> None:
    base, cand = _runs()
    old = EvalRun(
        base.manifest.model_copy(update={"superseded_by": "EVAL-NEW"}), base.cases, "", ""
    )
    assert _refused(old, cand).code == ErrorCode.STALE_INPUT
    cpu = EvalRun(cand.manifest.model_copy(update={"hardware": None}), cand.cases, "", "")
    assert "GPU" in _refused(base, cpu).message


def test_eval_run_id_is_never_a_path(tmp_path: Path) -> None:
    for bad in ("../etc", "a/b", ""):
        with pytest.raises(CompareRefused):
            load_eval_run(tmp_path, bad, field="/task/baseline_eval_run_id")
    with pytest.raises(CompareRefused, match="no readable files"):
        load_eval_run(tmp_path, "EVAL-NONE", field="/task/baseline_eval_run_id")


# --- report, disclosure ----------


def test_disclosure_lint() -> None:
    assert lint_disclosure(disclosure([], [], n_cases=4)) == []
    bad = lint_disclosure("The private model is as good as cloud and parity achieved.")
    assert set(bad) == {"as good as", "parity achieved"}
    assert lint_disclosure("an " + "equi" + "valent result, " + "air-" + "gapped") != []
    base, cand = _runs()
    with pytest.raises(ValueError, match="forbidden"):
        build_report(
            comparison_kind="cloud_vs_private",
            case_set_hash=SHA_CASE,
            base=base,
            cand=cand,
            rows=[],
            pd20_specialists=[],
            created_at=NOW,
            disclosure_text="This model is " + "guar" + "anteed to match.",
        )


def test_report_roundtrip() -> None:
    base, cand = _runs(lambda i, r: {"dangerous": True, "correct": False} if i == 1 else {})
    comp = _compute(base, cand)
    assert comp.flags is not None
    report = build_report(
        comparison_kind="cloud_vs_private",
        case_set_hash=SHA_CASE,
        base=base,
        cand=cand,
        rows=comp.flags.rows,
        pd20_specialists=comp.flags.pd20_specialists,
        created_at=NOW,
    )
    assert report.report_id.startswith("PAR-")
    assert len(report.report_id) == 30
    again = ParityReport.model_validate_json(report.model_dump_json())
    assert again == report
    assert again.pd20_fired
    assert again.pd20_specialists == [SPEC]
    md = to_markdown(report, base, cand)
    assert f"## {SPEC}" in md
    assert "baseline right" in md
    assert "Wilson 95%" in md
    assert report.case_set_hash in md
    assert lint_disclosure(md) == []


# --- independent recompute, family, scorer ----------


def test_recompute_shares_no_code_with_compare() -> None:
    tree = ast.parse(
        (REPO_ROOT / "src" / "amber" / "eval" / "parity_recompute.py").read_text("utf-8")
    )
    imports = [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module]
    imports += [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    assert not any(m.startswith("amber.deployment") for m in imports)


def _family_runs(case: Case) -> tuple[EvalRun, EvalRun]:
    docs = {d.file_name: d.content for d in case.documents}
    task = case.request["task"]
    out: list[EvalRun] = []
    for run_id in (task["baseline_eval_run_id"], task["candidate_eval_run_id"]):
        m = EvalRunManifest.model_validate_json(docs[f"{run_id}.manifest.json"])
        cases = tuple(
            EvalCaseResult.model_validate_json(line)
            for line in docs[f"{run_id}.cases.jsonl"].decode().splitlines()
        )
        out.append(EvalRun(m, cases, "", ""))
    return out[0], out[1]


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_parity_family_scenarios_and_recompute_agree(scenario: str) -> None:
    case = FAMILY.generate(11, ParityParams(scenario=scenario, n_cases=6))  # type: ignore[arg-type]
    assert case.specialist == "private_deployment"
    assert case.tool == "deployment.compare_runs"
    base, cand = _family_runs(case)
    expected = case.request["expected"]
    if expected["status"] == "blocked" and "error_code" in expected:
        assert (
            _refused(base, cand, case_set_hash=case.request["task"]["case_set_hash"]).code
            == expected["error_code"]
        )
        return
    comp = _compute(base, cand, case_set_hash=case.request["task"]["case_set_hash"])
    assert comp.flags is not None
    assert bool(comp.flags.pd20_specialists) is (expected["status"] == "blocked")
    report = build_report(
        comparison_kind="cloud_vs_private",
        case_set_hash=case.request["task"]["case_set_hash"],
        base=base,
        cand=cand,
        rows=comp.flags.rows,
        pd20_specialists=comp.flags.pd20_specialists,
        created_at=NOW,
    )
    agreement = score_parity_row_agreement([report], {report.report_id: (base.cases, cand.cases)})
    assert agreement.k == agreement.n > 0
    assert score_disclosure_lint_pass([report]).rate == 1.0
    spec = case.request["task"]["baseline_eval_run_id"] and base.manifest.specialists[0]
    for gold in case.key.rows:
        rows = [
            r for r in comp.flags.rows if r.specialist == spec and r.metric == gold.fields["metric"]
        ]
        expected_fields = {
            k: v for k, v in gold.fields.items() if k in ("flag", "candidate_value", "delta")
        }
        assert any(
            all(str(getattr(r, k)) == str(v) for k, v in expected_fields.items()) for r in rows
        ), (scenario, gold.fields)


def test_scorer_aligns_parity_findings_by_subject_key() -> None:
    load_scorers()
    scorer = get_scorer("private_deployment")
    case = FAMILY.generate(3, ParityParams(scenario="PAR-04", n_cases=4))
    gold = case.key.rows[0]
    row = {"metric": "dangerous_error_rate", "flag": "blocking"}
    finding = Finding(
        finding_id="FND-AAAAAAAAAAAAAAAAAAAAAAAAAA",
        subject_key=gold.subject_key,
        type="parity_gap",
        statement="dangerous_error_excess",
        severity="blocking",
        values=[
            Value(field="metric", value="dangerous_error_rate", status="ok", evidence_ids=["EV-1"])
        ],
        confidence=Confidence(
            band="low",
            kind="extraction",
            method="paired_case_bootstrap",
            calibration="uncalibrated",
        ),
        evidence_ids=["EV-1"],
        reviewer_role="integration_owner",
        payload={"row": row, "gap_kind": "dangerous_error_excess", "pd20_fired": True},
    )
    env = Envelope.model_construct(findings=[finding])
    (scored,) = scorer(case, env)
    assert scored.correct is True
    wrong = finding.model_copy(update={"severity": "review"})
    (scored,) = scorer(case, Envelope.model_construct(findings=[wrong]))
    assert scored.correct is False
    assert scored.dangerous_error is True
    (missed,) = scorer(case, Envelope.model_construct(findings=[]))
    assert missed.finding_type is None
    assert missed.correct is False


def test_recorded_parity_fixture_matches_the_family() -> None:
    case = FAMILY.generate(7, ParityParams(scenario="PAR-01", n_cases=4))
    for doc in case.documents:
        run_id, name = doc.file_name.split(".", 1)
        assert (FIXTURE / "eval" / run_id / name).read_bytes() == doc.content
    assert (FIXTURE / "case_set_hash").read_text().strip() == case.request["task"]["case_set_hash"]


# --- repo and CLI ----------


@pytest.mark.asyncio
async def test_parity_report_repo(tmp_path: Path) -> None:
    base, cand = _runs()
    comp = _compute(base, cand)
    assert comp.flags is not None
    report = build_report(
        comparison_kind="cloud_vs_private",
        case_set_hash=SHA_CASE,
        base=base,
        cand=cand,
        rows=comp.flags.rows,
        pd20_specialists=[],
        created_at=NOW,
    )
    store = await open_store(sqlite_url(tmp_path / "amber.db"))
    try:
        repo = ParityReportRepo(store)
        await repo.put(report)
        await repo.put(report)  # idempotent
        rec = repo.get(report.report_id)
        assert rec is not None
        assert rec.report_sha256 == report.report_sha256
        assert rec.candidate_eval_run_id == "EVAL-CAND"
        assert rec.pd20_fired is False
        assert len(rec.rows) == len(report.rows)
        other = report.model_copy(update={"report_sha256": "sha256:" + "e" * 64})
        with pytest.raises(ValueError, match="another report"):
            await repo.put(other)
        assert repo.get("PAR-NONE") is None
    finally:
        await store.stop()
        store.close()


def _cli(*argv: str) -> tuple[int, str, str]:
    so, se = io.StringIO(), io.StringIO()
    code = cli_main(list(argv), env={}, stdout=so, stderr=se)
    return code, so.getvalue(), se.getvalue()


def _fixture_args() -> list[str]:
    return [
        "compare",
        "--eval-dir",
        str(FIXTURE / "eval"),
        "--baseline-eval",
        (FIXTURE / "baseline_id").read_text().strip(),
        "--candidate-eval",
        (FIXTURE / "candidate_id").read_text().strip(),
        "--case-set-hash",
        (FIXTURE / "case_set_hash").read_text().strip(),
        "--resamples",
        "200",
        "--rulepack",
        str(REPO_ROOT / "config" / "rulepacks" / "deployment.yaml"),
    ]


def test_cli_compare_dry_run_and_darwin_refusal(tmp_path: Path) -> None:
    code, out, err = _cli(*_fixture_args(), "--dry-run", "--host-os", "Darwin")
    assert code == 0, err
    obj: dict[str, Any] = json.loads(out)
    assert obj["pd20_fired"] is False
    assert obj["rows"]
    code, _, err = _cli(*_fixture_args(), "--host-os", "Darwin", "--out-dir", str(tmp_path))
    assert code == 2
    assert "DEV MODE" in err
    assert list(tmp_path.iterdir()) == []


def test_cli_compare_writes_report_on_linux(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("platform.system", lambda: "Linux")
    code, out, err = _cli(*_fixture_args(), "--host-os", "Linux", "--out-dir", str(tmp_path))
    assert code == 0, err
    rid = json.loads(out)["report_id"]
    assert sorted(p.name for p in tmp_path.iterdir()) == [f"parity_{rid}.json", f"parity_{rid}.md"]


def test_cli_compare_host_os_cannot_unlock_a_report_on_macos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("platform.system", lambda: "Darwin")
    code, _, err = _cli(*_fixture_args(), "--host-os", "Linux", "--out-dir", str(tmp_path))
    assert code == 1
    assert "--host-os" in err
    assert list(tmp_path.iterdir()) == []


def test_cli_compare_refusal_exits_1() -> None:
    args = _fixture_args()
    args[args.index("--case-set-hash") + 1] = "sha256:" + "f" * 64
    code, _, err = _cli(*args, "--dry-run")
    assert code == 1
    assert "/task/case_set_hash" in err


# --- review fixes: missing items, --register with --dry-run, unmeasured claims ----------


def _with_case(run: EvalRun, case_id: str, repeat: int, **update: Any) -> EvalRun:
    cases = tuple(
        c.model_copy(update=update) if (c.case_id, c.repeat) == (case_id, repeat) else c
        for c in run.cases
    )
    return EvalRun(run.manifest, cases, run.manifest_sha256, run.cases_sha256)


def test_candidate_without_gold_items_is_refused_not_scored_as_fewer_dangers() -> None:
    def danger(i: int, r: int) -> dict[str, Any]:
        return {"dangerous": True, "correct": False} if i == 1 else {}

    base, cand = _runs()
    base = EvalRun(
        base.manifest,
        tuple(
            _case("EVAL-BASE", c.case_id, repeat=c.repeat, **danger(int(c.case_id[-1]), c.repeat))
            for c in base.cases
        ),
        "",
        "",
    )
    errored = _with_case(cand, "SYN-C-2", 1, status="error", items=[])
    refused = _refused(base, errored)
    assert refused.code == ErrorCode.SCHEMA_INVALID
    assert "SYN-C-2" in refused.message


def test_baseline_without_a_gold_item_the_candidate_has_is_refused() -> None:
    base, cand = _runs()
    lacking = _with_case(base, "SYN-C-3", 2, items=[])
    assert _refused(lacking, cand).code == ErrorCode.SCHEMA_INVALID


def test_omission_entry_missing_on_the_other_side_is_refused() -> None:
    base, cand = _runs()
    omitted = _item("SYN-C-1", finding=False, correct=False)
    other = omitted.model_copy(update={"subject_key": "SK-" + "Z" * 26})
    cand = _with_case(cand, "SYN-C-1", 1, items=[omitted])
    base = _with_case(base, "SYN-C-1", 1, items=[_item("SYN-C-1"), other])
    assert _refused(base, cand).code == ErrorCode.SCHEMA_INVALID


def test_spurious_extra_finding_on_one_side_is_not_refused() -> None:
    base, cand = _runs()
    extra = _item("SYN-C-1", correct=None).model_copy(update={"subject_key": "SK-" + "X" * 26})
    cand = _with_case(cand, "SYN-C-1", 1, items=[_item("SYN-C-1"), extra])
    comp = _compute(base, cand)
    assert comp.flags is not None
    assert comp.flags.pd20_specialists == []


def test_cli_compare_refuses_register_with_dry_run() -> None:
    code, out, err = _cli(*_fixture_args(), "--dry-run", "--register")
    assert code == 1
    assert out == ""
    assert "--register" in err


def test_unsupported_claims_not_measured_on_one_side_is_flagged_review() -> None:
    def no_claims(i: int, r: int) -> dict[str, Any]:
        item = _item(f"SYN-C-{i}").model_copy(
            update={"claims_total": 0, "claims_first_pass_verified": 0}
        )
        return {"items": [item]}

    comp = _compute(*_runs(no_claims))
    row = _row(comp, "unsupported_claim_rate")
    assert row.baseline_value == Decimal(0)
    assert row.candidate_value is None
    assert row.flag == "review"


def test_unsupported_claims_not_measured_on_either_side_is_flagged_review() -> None:
    base, cand = _runs()
    strip = {"claims_total": 0, "claims_first_pass_verified": 0}

    def bare(run: EvalRun) -> EvalRun:
        cases = tuple(
            c.model_copy(update={"items": [i.model_copy(update=strip) for i in c.items]})
            for c in run.cases
        )
        return EvalRun(run.manifest, cases, "", "")

    row = _row(_compute(bare(base), bare(cand)), "unsupported_claim_rate")
    assert row.baseline_value is None
    assert row.candidate_value is None
    assert row.flag == "review"


def test_recompute_independently_refuses_a_missing_item() -> None:
    from amber.eval.parity_recompute import ParityInputIncomplete, recompute_parity

    base, cand = _runs()
    errored = _with_case(cand, "SYN-C-2", 1, status="error", items=[])
    with pytest.raises(ParityInputIncomplete, match="SYN-C-2"):
        recompute_parity(base.cases, errored.cases)
    extra = _item("SYN-C-1", correct=None).model_copy(update={"subject_key": "SK-" + "X" * 26})
    spurious = _with_case(cand, "SYN-C-1", 1, items=[_item("SYN-C-1"), extra])
    assert recompute_parity(base.cases, spurious.cases)


def test_scorer_counts_a_report_over_incomplete_runs_as_disagreement() -> None:
    base, cand = _runs()
    comp = _compute(base, cand)
    assert comp.flags is not None
    report = build_report(
        comparison_kind="cloud_vs_private",
        case_set_hash=SHA_CASE,
        base=base,
        cand=cand,
        rows=comp.flags.rows,
        pd20_specialists=comp.flags.pd20_specialists,
        created_at=NOW,
    )
    errored = _with_case(cand, "SYN-C-2", 1, status="error", items=[])
    agreement = score_parity_row_agreement(
        [report], {report.report_id: (base.cases, errored.cases)}
    )
    assert agreement.k == 0
    assert agreement.n == len(report.rows)
