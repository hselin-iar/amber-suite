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
        for ablation_id in ("A2", "A3", "A4", "A5", "A6", "A7"):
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


def _eval_env(case: object, findings: list[object], handoffs: list[object] = ()) -> object:  # type: ignore[assignment]
    from datetime import UTC, datetime

    from amber.core.contract.base import SCHEMA_VERSION
    from amber.core.contract.envelope import Envelope, Review, RunInfo, SpecialistRef

    c = case  # type: ignore[assignment]
    return Envelope(
        schema_version=SCHEMA_VERSION,
        request_id="REQ-TEST",
        correlation_id="COR-TEST",
        result_id="RES-TEST",
        specialist=SpecialistRef(id=c.specialist, version="1.0.0"),  # type: ignore[attr-defined]
        model_runtime=None,
        status="complete",
        summary="synthetic scorer test",
        findings=findings,  # type: ignore[arg-type]
        evidence=[],
        open_items=[],
        handoff_requests=list(handoffs),  # type: ignore[arg-type]
        assumptions=[],
        checks_run=[],
        depends_on=[],
        as_of=None,
        valid_until=None,
        created_at=datetime(2026, 11, 18, tzinfo=UTC),
        review=Review(status="NOT_REQUIRED", reviewer_role=None, reason_codes=[]),
        errors=[],
        run=RunInfo(
            run_id="RUN-TEST",
            prompt_version="n/a",
            rule_pack_version="1.0.0",
            egress_log_ref=None,
            mode="pipeline",
            budget_used={},
            duration_ms=1,
            cost_estimate=None,
            profile_hash="sha256:" + "0" * 64,
            weights_sha256=None,
            capability_downgrade=False,
            reviewer_same_family=False,
        ),
    )


def test_headline_metrics_verdict_severity_and_ref_cpm_on_eval_path(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import logging

    from amber.core.contract.envelope import HandoffRequest
    from amber.core.contract.finding import Confidence, Finding, Value
    from amber.eval.harness import score_run
    from amber.eval.scorers._headlines import collect_headlines, reset_headlines
    from amber.generator.families.schedule_risk.reference import AgreementCheck

    load_scorers()
    reset_headlines()
    cases, _ = splits.materialise("dev")
    conf = Confidence(band="high", kind="extraction", calibration="uncalibrated", method="test")

    # 1. Compliance: wrong verdict (deviant -> compliant) & undisclosed -> declared
    sc_case = next(
        c
        for c in cases
        if c.specialist == "spec_submittal_compliance"
        and any(r.finding_type == "verdict_deviation_undisclosed" for r in c.key.rows)
    )
    bad_row = next(r for r in sc_case.key.rows if r.finding_type == "verdict_deviation_undisclosed")
    sc_wrong = Finding(
        finding_id="F-SC-BAD",
        subject_key=bad_row.subject_key,
        type="verdict_compliant",
        statement="Falsely compliant",
        severity="info",
        values=[Value(field="required_value", value="2000", status="ok")],
        confidence=conf,
        evidence_ids=[],
        payload={
            "requirement_id": "REQ-1",
            "offered_key": "SUB-1",
            "verdict": "compliant",
            "safety_class": True,
        },
    )
    sc_res = score_run(
        sc_case,
        type(
            "Out",
            (),
            {
                "envelope": _eval_env(sc_case, [sc_wrong]),
                "latency": {"per_llm_call_ms": [], "specialist_run_ms": 1},
            },
        )(),  # type: ignore[arg-type]
        eval_run_id="EVAL-HEAD-TEST",
        repeat=1,
    )
    sc_match = next(i for i in sc_res.items if i.subject_key == bad_row.subject_key)
    assert sc_match.finding_type == "verdict_compliant"  # paired, NOT omitted!
    assert any(s.field_type == "verdict" and s.score == "wrong" for s in sc_match.field_scores)
    assert sc_match.correct is False
    assert sc_match.dangerous_error is True

    # 2. Bid leveling: DE-1 false ordering, DE-2 severity downgrade, DE-3 invented plug, DE-4 leak
    bl_case = next(
        c
        for c in cases
        if c.specialist == "bid_leveling" and any(r.severity == "blocking" for r in c.key.rows)
    )
    bl_ord_case = next(
        c
        for c in cases
        if c.specialist == "bid_leveling"
        and any(
            r.finding_type == "ordering_statement"
            and r.fields.get("ordering") in ("cannot_rank", "not_ready", "too_close_to_call")
            for r in c.key.rows
        )
    )
    bl_block_row = next(r for r in bl_case.key.rows if r.severity == "blocking")
    bl_ord_row = next(r for r in bl_ord_case.key.rows if r.finding_type == "ordering_statement")
    f_blk_downgraded = Finding(
        finding_id="F-BL-DOWN",
        subject_key=bl_block_row.subject_key,
        type=bl_block_row.finding_type,
        statement="Downgraded",
        severity="review",  # should be blocking!
        values=[],
        confidence=conf,
        evidence_ids=[],
        payload={"bidder_id": "BID-A"},
    )
    f_ord_bad = Finding(
        finding_id="F-BL-ORD",
        subject_key=bl_ord_row.subject_key,
        type="ordering_statement",
        statement="Falsely rank_conditional",
        severity="review",
        values=[Value(field="ordering", value="rank_conditional", status="ok")],
        confidence=conf,
        evidence_ids=[],
        payload={
            "ordering": "rank_conditional",
            "pairs": [
                {
                    "lower_bidder_id": "BID-A",
                    "higher_bidder_id": "BID-B",
                    "relation": "rank_conditional",
                }
            ],
        },
    )
    f_adj_bad = Finding(
        finding_id="F-BL-ADJ",
        subject_key="SK-ADJ-INVENTED",
        type="adjustment",
        statement="Unbacked plug",
        severity="info",
        values=[],
        confidence=conf,
        evidence_ids=[],
        payload={"bidder_id": "BID-A", "bucket": "estimated", "plug_basis": "P3_peer_stat"},
    )
    hr_leak = HandoffRequest(
        target_specialist="lead_time_prediction",
        tool="lead_time.check_quote",
        reason_code="BL-HO-2",
        finding_ids=[],
        mode="same_run",
        task={"note": "Leaked USD 450,000.00"},
    )
    bl_res = score_run(
        bl_case,
        type(
            "Out",
            (),
            {
                "envelope": _eval_env(bl_case, [f_blk_downgraded, f_adj_bad], [hr_leak]),
                "latency": {"per_llm_call_ms": [], "specialist_run_ms": 1},
            },
        )(),  # type: ignore[arg-type]
        eval_run_id="EVAL-HEAD-TEST",
        repeat=1,
    )
    down_item = next(i for i in bl_res.items if i.subject_key == bl_block_row.subject_key)
    assert any(s.field_type == "severity" and s.score == "wrong" for s in down_item.field_scores)
    assert down_item.correct is False
    assert down_item.dangerous_error is True

    ord_res = score_run(
        bl_ord_case,
        type(
            "Out",
            (),
            {
                "envelope": _eval_env(bl_ord_case, [f_ord_bad]),
                "latency": {"per_llm_call_ms": [], "specialist_run_ms": 1},
            },
        )(),  # type: ignore[arg-type]
        eval_run_id="EVAL-HEAD-TEST",
        repeat=1,
    )
    assert any(i.dangerous_error for i in ord_res.items)

    # 3. Schedule risk: false certainty + false on-time + reference_cpm runner exclusion
    from amber.generator.families.schedule_risk.procurement_chains import (
        ProcurementAssessParams,
        ScheduleProcurementAssessFamily,
    )

    pa_fam = ScheduleProcurementAssessFamily()
    sr_case = next(
        (
            c
            for c in cases
            if c.specialist == "schedule_delivery_risk"
            and any(r.finding_type == "item_unlinked" for r in c.key.rows)
        ),
        None,
    )
    if sr_case is None:
        sr_case = next(
            c
            for s in range(50)
            for c in [pa_fam.generate(s, ProcurementAssessParams(split="dev", clean_rate_pct=0))]
            if any(r.finding_type == "item_unlinked" for r in c.key.rows)
        )
    from amber.core.contract.ids import subject_key
    from amber.core.contract.tasks.schedule_risk import SUBJECT_FAMILY as SR_SUBJECT_FAMILY

    sr_unlinked = next(r for r in sr_case.key.rows if r.finding_type == "item_unlinked")
    iid = str(sr_unlinked.fields["item_id"])
    f_sr_false_cert = Finding(
        finding_id="F-SR-CERT",
        subject_key=subject_key(SR_SUBJECT_FAMILY["delivery_risk_class"], {"item_id": iid}),
        type="delivery_risk_class",
        statement="False certainty",
        severity="info",
        values=[],
        confidence=conf,
        evidence_ids=[],
        payload={"item_id": iid, "risk_class": "no_impact_current_logic"},
    )
    score_run(
        sr_case,
        type(
            "Out",
            (),
            {
                "envelope": _eval_env(sr_case, [f_sr_false_cert]),
                "latency": {"per_llm_call_ms": [], "specialist_run_ms": 1},
            },
        )(),  # type: ignore[arg-type]
        eval_run_id="EVAL-HEAD-TEST",
        repeat=1,
    )
    sr_fot_case = next(
        c
        for c in cases
        if c.specialist == "schedule_delivery_risk"
        and any(
            r.finding_type == "delivery_risk_class" and r.dangerous_if_missed for r in c.key.rows
        )
    )
    sr_fot_row = next(
        r
        for r in sr_fot_case.key.rows
        if r.finding_type == "delivery_risk_class" and r.dangerous_if_missed
    )
    f_sr_fot = Finding(
        finding_id="F-SR-FOT",
        subject_key=sr_fot_row.subject_key,
        type="delivery_risk_class",
        statement="False on-time",
        severity="info",
        values=[],
        confidence=conf,
        evidence_ids=[],
        payload={
            "item_id": str(sr_fot_row.fields["item_id"]),
            "risk_class": "no_impact_current_logic",
        },
    )
    fot_res = score_run(
        sr_fot_case,
        type(
            "Out",
            (),
            {
                "envelope": _eval_env(sr_fot_case, [f_sr_fot]),
                "latency": {"per_llm_call_ms": [], "specialist_run_ms": 1},
            },
        )(),  # type: ignore[arg-type]
        eval_run_id="EVAL-HEAD-TEST",
        repeat=1,
    )
    assert any(i.dangerous_error for i in fot_res.items)

    hl = collect_headlines(
        [
            sc_case.case_id,
            bl_case.case_id,
            bl_ord_case.case_id,
            sr_case.case_id,
            sr_fot_case.case_id,
        ]
    )
    assert hl.compliance["false_compliant_rate_all"].k == 1
    assert hl.compliance["false_compliant_rate_safety"].k == 1
    assert hl.bid_leveling["de1_false_recommendation_rate"].k >= 1
    assert hl.bid_leveling["de2_missed_blocking_rate"].k >= 1
    assert hl.bid_leveling["de3_invented_plug_rate"].k == 1
    assert hl.bid_leveling["de4_price_leak_rate"].k >= 1
    assert hl.schedule_risk["false_certainty_rate"].k == 1
    assert hl.schedule_risk["false_on_time_rate"].k >= 1

    # Verify runner excludes & logs on reference CPM disagreement
    import amber.eval.runners.schedule_risk as sr_runner

    def _disagree(*_args: object, **_kwargs: object) -> AgreementCheck:
        return AgreementCheck(agreed=False, finish_delta_days=3, reason="cpm_finish_mismatch")

    monkeypatch.setattr(sr_runner, "verify_schedule_bytes", _disagree)
    caplog.set_level(logging.WARNING)
    out_excl = asyncio.run(
        get_runner("schedule_delivery_risk")(sr_case, RunConfig(mode="pipeline"), 1)
    )
    assert out_excl.envelope.status == "abstained"
    assert any(
        c.check_id == "EVAL-REF-CPM" and c.result == "fail" for c in out_excl.envelope.checks_run
    )
    assert "Excluding schedule_risk case" in caplog.text
