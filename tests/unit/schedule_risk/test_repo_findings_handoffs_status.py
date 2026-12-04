"""Unit tests for repo, findings, calcs, confidence, handoffs, output lint, and status."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from amber.core.contract.envelope import ErrorItem, OpenItem
from amber.core.contract.registries import ErrorCode, OpenItemReason
from amber.core.contract.tasks.schedule_risk import (
    DeliveryItem,
    HealthStatus,
    ItemRating,
    MitigationCode,
    RiskClass,
    ScenarioInput,
)
from amber.core.contract.tasks.vendor_discovery import Region
from amber.core.store import ScopeGuard, Store, migrate, sqlite_url
from amber.core.verifier import Verifier
from amber.specialists.schedule_risk.adapters.raw_tables import parse_xer_to_model
from amber.specialists.schedule_risk.calcs import make_computed_evidence
from amber.specialists.schedule_risk.confidence import confidence_for, min_band
from amber.specialists.schedule_risk.domain.cpm import run_cpm
from amber.specialists.schedule_risk.findings import FindingFactory, build_finding
from amber.specialists.schedule_risk.handoffs import (
    build_review_request,
    build_sr_ho_1,
    build_sr_ho_2,
    build_sr_ho_3,
    build_sr_ho_4,
    build_sr_ho_5,
    build_sr_ho_6,
    to_printed_csi,
)
from amber.specialists.schedule_risk.models import (
    ClassDecision,
    ItemEvaluation,
    LinkRecord,
    ProcurementChain,
    RegisterRow,
    RiskSummary,
)
from amber.specialists.schedule_risk.repo import ScheduleRiskRepo
from amber.specialists.schedule_risk.rules.output_lint import check_sr_8, check_sr_19
from amber.specialists.schedule_risk.status import decide_envelope_status
from tests.unit.schedule_risk.test_sr_adapters import MINIMAL_XER


def _make_item(*, complete: bool = True) -> DeliveryItem:
    return DeliveryItem(
        item_id="ITM-GEN-1",
        description="2 MW Standby Diesel Generator",
        spec_section="26 32 13",
        equipment_class="generator_diesel" if complete else None,
        product_id="PRD-1" if complete else None,
        quantity=1 if complete else None,
        rating=ItemRating(value=Decimal("2000"), unit="kW"),
        ship_to_region=Region(country="US", iso_3166_2="US-VA", postal_code="20147")
        if complete
        else None,
        trade_code="ELECTRICAL",
        long_lead=True,
        submittal_id="SUB-263213-01",
        requirement_set_id="REQ-SET-1" if complete else None,
        procurement_log_document_ids=["DOC-LOG-1"] if complete else [],
        candidate_document_ids=["DOC-CAND-1"] if complete else [],
        candidate_product_id="PRD-ALT-1",
    )


def test_repo_persists_all_sr_tables_and_enforces_scope(tmp_path: Path) -> None:
    db_path = tmp_path / "sr_repo.db"
    url = sqlite_url(db_path)
    migrate(url)

    async def _run() -> None:
        store = Store(url)
        await store.start()
        try:
            guard = ScopeGuard(scope_ids=frozenset({"SCOPE-1"}), price_view=False)
            repo = ScheduleRiskRepo(store, guard)
            model = parse_xer_to_model(
                MINIMAL_XER,
                document_id="DOC-SCHED-1",
                document_version_hash="HASH-ABC123",
            )
            now = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
            ver_id = await repo.save_schedule(model, scope_id="SCOPE-1", created_at=now)
            assert ver_id == model.schedule_version_id
            # Idempotent re-save by document_version_hash
            ver_id_again = await repo.save_schedule(model, scope_id="SCOPE-1", created_at=now)
            assert ver_id_again == ver_id

            loaded = repo.get_schedule_summary(ver_id, scope_id="SCOPE-1")
            assert loaded is not None
            assert loaded["document_id"] == "DOC-SCHED-1"

            cpm = run_cpm(model)
            blob_id = await repo.save_cpm_run(
                "RUN-1", ver_id, cpm, scope_id="SCOPE-1", created_at=now
            )
            assert blob_id is not None
            saved_cpm = repo.get_cpm_run(cpm.computation_id, scope_id="SCOPE-1")
            assert saved_cpm is not None
            assert saved_cpm["results_ref"] == blob_id

            from amber.core.contract.tasks.schedule_risk import ChainStage, LinkBasis, LinkStatus

            await repo.save_links(
                "RUN-1",
                ver_id,
                [
                    LinkRecord(
                        item_id="ITM-GEN-1",
                        activity_ref="A-4110",
                        chain_stage=ChainStage.DELIVER,
                        link_basis=LinkBasis.caller_supplied,
                        link_status=LinkStatus.confirmed_by_caller,
                    )
                ],
                scope_id="SCOPE-1",
                created_at=now,
            )
            await repo.save_chain(
                "RUN-1",
                ver_id,
                ProcurementChain(item_id="ITM-GEN-1", stages=(), single_bar=False),
                scope_id="SCOPE-1",
                created_at=now,
            )
            ev = ItemEvaluation(
                need_by=date(2026, 12, 15),
                controlling_activity_ref="A-4120",
                total_float_wd=5,
                avail_p10=date(2026, 12, 1),
                avail_p50=date(2026, 12, 10),
                avail_p80=date(2026, 12, 18),
                slack_p50_wd=3,
                slack_p80_wd=-2,
                delay_p50_wd=0,
                delay_p80_wd=2,
                shift_p50_wd=0,
                shift_p80_wd=2,
                rr=None,
                deterministic=False,
                basis="lead_time",
                computation_ids=(cpm.computation_id,),
                output_hash="HASH-EVAL-1",
            )
            await repo.save_evaluation(
                "RUN-1",
                ver_id,
                "ITM-GEN-1",
                None,
                ev,
                ClassDecision(risk_class=RiskClass.watch, rule_ids=("SR-7",)),
                scope_id="SCOPE-1",
                created_at=now,
            )
            sra_blob = await repo.save_risk_run(
                "RUN-1",
                ver_id,
                None,
                RiskSummary(
                    finish_p50_date=date(2026, 12, 20),
                    finish_p80_date=date(2026, 12, 24),
                    iterations=500,
                    seed=42,
                    criticality_index={"ITM-GEN-1": Decimal("0.65")},
                    sensitivity_delta_p80_wd=1,
                    shape_sensitive=False,
                    computation_id="SRA-TEST1",
                ),
                scope_id="SCOPE-1",
                created_at=now,
            )
            assert sra_blob is not None
        finally:
            await store.stop()
            store.close()

    asyncio.run(_run())


def test_computed_evidence_verifies_with_real_verifier_and_confidence_caps() -> None:
    verifier = Verifier(None)
    ev = make_computed_evidence(
        expr_id="sr.slack.v1",
        computation_id="CPM-TEST1",
        subject="ITM-1",
        value=-4,
        params={"avail_date": "2026-12-16", "need_by_date": "2026-12-10"},
    )
    finding = build_finding(
        "slack_range",
        {
            "item_id": "ITM-1",
            "slack_p50_working_days": -4,
            "slack_p80_working_days": -9,
        },
        statement="Item ITM-1 has negative slack (-4 wd P50).",
        evidence_ids=[ev.evidence_id],
        evidence_for={"slack_p50_working_days": [ev.evidence_id]},
        confidence_inputs={"sr16_cap": True},
        schedule_document_id="DOC-1",
    )
    outcomes = verifier.verify_finding(finding, {ev.evidence_id: ev})
    assert len(outcomes) == 1
    assert outcomes[0].verified is True
    assert finding.confidence.band == "medium"
    assert min_band("high", "low", "medium") == "low"

    sra_conf = confidence_for(
        "risk_analysis",
        {
            "finish_p50_date": date(2026, 12, 10),
            "finish_p80_date": date(2026, 12, 20),
            "data_date": date(2026, 11, 1),
            "shape_sensitive": True,
        },
    )
    assert sra_conf.band == "low"
    assert sra_conf.interval is not None
    assert sra_conf.interval.p50 == Decimal("39")

    ff = FindingFactory()
    ff.build(
        "slack_range",
        {"item_id": "ITM-1", "slack_p50_working_days": 1, "slack_p80_working_days": 0},
        statement="One.",
        evidence_ids=[ev.evidence_id],
    )
    with pytest.raises(ValueError, match="Duplicate schedule_risk finding"):
        ff.build(
            "slack_range",
            {"item_id": "ITM-1", "slack_p50_working_days": 2, "slack_p80_working_days": 1},
            statement="Two.",
            evidence_ids=[ev.evidence_id],
        )


def test_handoff_builders_validate_against_receivers_and_fail_closed() -> None:
    assert to_printed_csi("263213") == "26 32 13"
    item_ok = _make_item(complete=True)
    item_gap = _make_item(complete=False)
    reg = RegisterRow(
        document_id="DOC-LOG-1",
        submittal_id="SUB-263213-01",
        revision="Rev B",
        status="under_review",
        submitted_on=date(2026, 11, 10),
        approved_on=None,
        po_date=None,
        evidence_ids=(),
    )

    ho1, oi1 = build_sr_ho_1(item_ok, needed_by_date=date(2027, 2, 1), finding_ids=["F-1"])
    assert ho1 is not None
    assert oi1 is None
    assert ho1.mode == "follow_up"
    assert ho1.tool == "lead_time.estimate_lead_time"

    ho1_bad, oi1_bad = build_sr_ho_1(item_gap, needed_by_date=date(2027, 2, 1), finding_ids=["F-1"])
    assert ho1_bad is None
    assert oi1_bad is not None
    assert oi1_bad.reason_code == "EVIDENCE_INSUFFICIENT"
    assert "quantity" in oi1_bad.needed

    sc = ScenarioInput(
        scenario_label="BIDDER_A",
        item_id="ITM-GEN-1",
        delivery_weeks_low=Decimal("20"),
        delivery_weeks_high=Decimal("24"),
        delivery_clock_start="PO_PLACED",
        delivery_evidence_id="E-BID-1",
    )
    ho2, oi2 = build_sr_ho_2(item_ok, sc, quote_document_id="DOC-Q-1", finding_ids=["F-1"])
    assert ho2 is not None
    assert oi2 is None
    assert ho2.tool == "lead_time.check_quote"

    ho3, oi3 = build_sr_ho_3(
        item_ok, register_row=reg, submittal_document_ids=["DOC-SUB-1"], finding_ids=["F-1"]
    )
    assert ho3 is not None
    assert oi3 is None
    assert ho3.task["submittal_revision"] == "Rev B"

    ho3_bad, oi3_bad = build_sr_ho_3(
        item_gap, register_row=None, submittal_document_ids=[], finding_ids=["F-1"]
    )
    assert ho3_bad is None
    assert oi3_bad is not None
    assert oi3_bad.reason_code == "COMPLIANCE_PENDING"

    ho4, oi4 = build_sr_ho_4(item_ok, needed_by_date=date(2027, 2, 1), finding_ids=["F-1"])
    assert ho4 is not None
    assert oi4 is None
    assert ho4.mode == "same_run"

    ho5, oi5 = build_sr_ho_5(item_ok, finding_ids=["F-1"])
    assert ho5 is not None
    assert oi5 is None
    assert ho5.task["need"]["spec_section"] == "26 32 13"

    ho6, oi6 = build_sr_ho_6(item_ok, finding_ids=["F-1"])
    assert ho6 is not None
    assert oi6 is None

    mit_f = build_finding(
        "mitigation_option",
        {
            "item_id": "ITM-GEN-1",
            "option_code": MitigationCode.PARALLEL_REVIEW_REQUEST.value,
            "expected_effect_working_days": None,
            "tradeoffs": ["Increases parallel review load"],
            "owner_role": "design_reviewer",
            "requires_compliance_check": True,
            "requires_human_decision": True,
        },
        statement="Prioritize submittal review for ITM-GEN-1.",
        evidence_ids=["E-1"],
    )
    revs = build_review_request([mit_f], size="large")
    assert len(revs) == 1
    assert revs[0].tool == "reviewer.review_findings"
    assert "assumption" in revs[0].task["check_kinds"]


def test_status_precedence_and_output_linters() -> None:
    sr19 = check_sr_19(
        "This schedule fails DCMA checks. "
        "Generator delivery is guaranteed by March. Facts as read.",
        location="F-1",
    )
    assert "fails DCMA" not in sr19.cleaned_text
    assert "guaranteed" not in sr19.cleaned_text
    assert "Facts as read." in sr19.cleaned_text
    assert sr19.rule_outcome.checks[0].result == "fail"

    sr8 = check_sr_8(
        "Item ITM-1 will delay the project by 10 days.",
        has_finish_effect=False,
        location="F-2",
    )
    assert sr8.downgrade_to_cannot_determine is True
    assert "will delay the project" not in sr8.cleaned_text.casefold()

    dummy_finding = build_finding(
        "slack_range",
        {"item_id": "ITM-1", "slack_p50_working_days": 5, "slack_p80_working_days": 2},
        statement="Positive slack.",
        evidence_ids=["E-1"],
    )
    blocking_oi = OpenItem(
        open_item_id="OI-1",
        reason_code=OpenItemReason.LINK_UNCONFIRMED,
        needed="ITM-1",
        from_role="scheduler",
        question="Confirm link.",
        answer_schema={},
        blocking=True,
        deadline=None,
        finding_ids=["F-1"],
        owner_role="scheduler",
    )

    assert (
        decide_envelope_status(
            tool="schedule_risk.assess_delivery_risk",
            errors=[ErrorItem(code=ErrorCode.SCHEMA_INVALID, message="bad", retryable=False)],
            open_items=[blocking_oi],
            gate_effects=["blocked"],
        )
        == "error"
    )
    assert (
        decide_envelope_status(
            tool="schedule_risk.assess_delivery_risk",
            errors=[ErrorItem(code=ErrorCode.POLICY_BLOCKED, message="sr9", retryable=False)],
            open_items=[blocking_oi],
        )
        == "blocked"
    )
    assert (
        decide_envelope_status(
            tool="schedule_risk.assess_delivery_risk",
            open_items=[blocking_oi],
            findings=[dummy_finding],
        )
        == "needs_human"
    )
    assert (
        decide_envelope_status(
            tool="schedule_risk.assess_delivery_risk",
            findings=[dummy_finding],
            requested_classes=[RiskClass.cannot_determine],
        )
        == "partial"
    )
    assert (
        decide_envelope_status(
            tool="schedule_risk.assess_delivery_risk",
            findings=[],
            verifier_dropped=["F-1"],
        )
        == "abstained"
    )
    assert (
        decide_envelope_status(
            tool="schedule_risk.assess_delivery_risk",
            findings=[dummy_finding],
            requested_classes=[RiskClass.can_delay_finish],
        )
        == "complete"
    )
    assert (
        decide_envelope_status(
            tool="schedule_risk.check_schedule_health",
            findings=[dummy_finding],
            health_status=HealthStatus.restricted,
        )
        == "needs_human"
    )


def test_computed_evidence_links_real_inputs_and_fails_without_value_echo() -> None:
    nb_ev = make_computed_evidence(
        expr_id="sr.need_by.v1",
        computation_id="CPM-1",
        subject="nb:ITM-1",
        value="2026-12-10",
        params={"base_date": "2026-12-01", "offset_wd": 7},
    )
    av_ev = make_computed_evidence(
        expr_id="sr.avail.v1",
        computation_id="CPM-1",
        subject="av:ITM-1",
        value="2026-12-16",
        params={"anchor_date": "2026-12-02", "days": 14, "calendar": "CALENDAR_DAYS"},
    )
    store = {
        nb_ev.evidence_id: nb_ev.model_copy(update={"verified": True}),
        av_ev.evidence_id: av_ev.model_copy(update={"verified": True}),
    }
    slack_ev = make_computed_evidence(
        expr_id="sr.slack.v1",
        computation_id="CPM-1",
        subject="slack:ITM-1",
        value=-4,
        input_evidence_ids=[av_ev.evidence_id, nb_ev.evidence_id],
        params={},
    )
    verifier = Verifier(None, evidence_lookup=store.get)
    assert verifier.verify(slack_ev).verified is True

    # Mutating upstream availability evidence shifts recomputed slack and fails V2.
    bad_av = av_ev.model_copy(
        update={
            "normalized": av_ev.normalized.model_copy(update={"value": "2026-12-23"})
            if av_ev.normalized
            else None,
            "verified": True,
        }
    )
    bad_verifier = Verifier(None, evidence_lookup={**store, av_ev.evidence_id: bad_av}.get)
    res = bad_verifier.verify(slack_ev)
    assert res.verified is False
    assert res.checks["V2"].status == "fail"


def test_sr_seed_bigint_and_import_time_decision_registration(tmp_path: Path) -> None:
    from amber.core.contract.decisions import DECISION_PAYLOADS
    from amber.core.contract.registries import DecisionKind
    from amber.core.contract.tasks.schedule_risk import LinkConfirmationDecision

    assert DECISION_PAYLOADS.get(DecisionKind.LINK_CONFIRMATION) is LinkConfirmationDecision

    db_path = tmp_path / "sr_bigint.db"
    url = sqlite_url(db_path)
    migrate(url)

    async def _run() -> None:
        store = Store(url)
        await store.start()
        try:
            guard = ScopeGuard(scope_ids=frozenset({"SCOPE-1"}), price_view=False)
            repo = ScheduleRiskRepo(store, guard)
            model = parse_xer_to_model(
                MINIMAL_XER,
                document_id="DOC-SCHED-1",
                document_version_hash="HASH-BIGSEED",
            )
            big_seed = (1 << 32) - 1
            await repo.save_schedule(model, scope_id="SCOPE-1")
            await repo.save_risk_run(
                "RUN-BIG",
                model.schedule_version_id,
                None,
                RiskSummary(
                    finish_p50_date=date(2026, 12, 20),
                    finish_p80_date=date(2026, 12, 24),
                    iterations=50,
                    seed=big_seed,
                    criticality_index={},
                    sensitivity_delta_p80_wd=0,
                    shape_sensitive=False,
                    computation_id="SRA-BIGSEED",
                ),
                scope_id="SCOPE-1",
            )
        finally:
            await store.stop()
            store.close()

    asyncio.run(_run())
