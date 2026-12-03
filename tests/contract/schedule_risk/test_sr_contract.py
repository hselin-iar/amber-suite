"""Contract tests for schedule_risk (DOC3-schedule_risk §P.2, §P.11, §P.13 step 1)."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import get_args

import pytest
from pydantic import ValidationError

from amber.core.contract import Request
from amber.core.contract.tasks.schedule_risk import (
    DOMAIN_EVENTS,
    PAYLOAD_MODELS,
    SUBJECT_FAMILY,
    VALUE_FIELDS,
    AssessDeliveryRiskTask,
    ChainStage,
    CheckPayload,
    CheckScheduleHealthTask,
    ConstraintType,
    CpmCrosscheckEvent,
    CpmCrossCheckPayload,
    DateConflictPayload,
    DeliveryItem,
    DeliveryRiskClassPayload,
    DocumentTextInstructionPayload,
    FinishEffectPayload,
    ForecastAvailablePayload,
    HealthStatus,
    ItemLinkPayload,
    ItemUnlinkedPayload,
    LagCalendar,
    LinkBasis,
    LinkConfirmationDecision,
    LinkStatus,
    LogicCyclePayload,
    MilestonePairView,
    MitigationCode,
    MitigationOptionPayload,
    NeedByPayload,
    ProcurementChainPayload,
    ProgressedMode,
    RiskAnalysisPayload,
    RiskClass,
    RunDeliveryScenariosTask,
    ScenarioInput,
    ScenarioResultPayload,
    ScheduleHealthPayload,
    ScheduleReadPayload,
    ScheduleRiskFindingType,
    SlackRangePayload,
    StageRow,
    StaleInputPayload,
    TotalFloatMode,
)

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "schedule_risk"


def test_golden_request_fixtures_validate_strictly() -> None:
    cases = (
        ("check_schedule_health.request.json", CheckScheduleHealthTask),
        ("assess_delivery_risk.request.json", AssessDeliveryRiskTask),
        ("run_delivery_scenarios.request.json", RunDeliveryScenariosTask),
    )
    for filename, model in cases:
        req = Request.model_validate_json((FIXTURES / filename).read_bytes())
        task = model.model_validate(req.task)
        assert model.model_validate_json(task.model_dump_json()) == task


def test_strict_models_reject_unknown_and_price_fields() -> None:
    with pytest.raises(ValidationError):
        CheckScheduleHealthTask.model_validate({"price": "100.00"})
    with pytest.raises(ValidationError):
        DeliveryItem.model_validate({"item_id": "ITM-1", "unit_price": 5000})
    with pytest.raises(ValidationError):
        ScenarioInput.model_validate(
            {
                "scenario_label": "bidder_A",
                "item_id": "ITM-1",
                "delivery_weeks_low": "10",
                "delivery_weeks_high": "12",
                "delivery_evidence_id": "E-1",
                "total_price": "250000",
            }
        )


def test_delivery_item_normalizes_spec_section_and_dedupes_refs() -> None:
    item = DeliveryItem.model_validate({"item_id": "ITM-1", "spec_section": "26 32.13"})
    assert item.spec_section == "263213"
    with pytest.raises(ValidationError, match="6 digits"):
        DeliveryItem.model_validate({"item_id": "ITM-1", "spec_section": "2632"})
    with pytest.raises(ValidationError, match="duplicate"):
        DeliveryItem.model_validate({"item_id": "ITM-1", "activity_refs": ["A1", "A1"]})


def test_scenario_input_accepts_both_clock_forms() -> None:
    phrase_form = ScenarioInput.model_validate(
        {
            "scenario_label": "bidder_A",
            "item_id": "ITM-1",
            "delivery_weeks_low": "40",
            "delivery_weeks_high": "48",
            "delivery_clock_start": "after_approved_drawings",
            "delivery_evidence_id": "E-1",
        }
    )
    assert phrase_form.delivery_clock_start == "SUBMITTAL_APPROVED"
    assert phrase_form.delivery_clock_phrase == "after_approved_drawings"

    unspecified = ScenarioInput.model_validate(
        {
            "scenario_label": "bidder_B",
            "item_id": "ITM-1",
            "delivery_weeks_low": "40",
            "delivery_weeks_high": "48",
            "delivery_evidence_id": "E-2",
        }
    )
    assert unspecified.delivery_clock_start == "UNKNOWN"

    with pytest.raises(ValidationError):
        ScenarioInput.model_validate(
            {
                "scenario_label": "bidder_C",
                "item_id": "ITM-1",
                "delivery_weeks_low": "40",
                "delivery_weeks_high": "48",
                "delivery_clock_start": "NOT_A_CLOCK",
                "delivery_evidence_id": "E-3",
            }
        )


def test_payload_models_and_subject_family_complete() -> None:
    finding_types = set(get_args(ScheduleRiskFindingType))
    assert len(finding_types) == 20
    assert set(PAYLOAD_MODELS) == finding_types
    assert set(SUBJECT_FAMILY) == finding_types
    assert set(VALUE_FIELDS) == finding_types
    assert SUBJECT_FAMILY["item_link"] == SUBJECT_FAMILY["item_unlinked"] == "item_stage_link"


def test_to_values_matches_value_fields() -> None:
    payload = ForecastAvailablePayload(
        item_id="ITM-1",
        p10_date=date(2027, 4, 1),
        p50_date=date(2027, 5, 1),
        p80_date=date(2027, 6, 1),
        basis="lead_time",
        p10_days=100,
        p50_days=120,
        p80_days=150,
        milestone_pair=MilestonePairView(
            start_event="PO_PLACED",
            end_event="DELIVERED_TO_SITE",
            calendar="CALENDAR_DAYS",
        ),
    )
    values = payload.to_values({"p50_date": ["E-1"]})
    assert tuple(v.field for v in values) == VALUE_FIELDS["forecast_available"]
    p50_entry = next(v for v in values if v.field == "p50_date")
    assert p50_entry.evidence_ids == ["E-1"]
    assert p50_entry.status == "ok"


def test_approval_vocabulary_clean() -> None:
    forbidden = ("approved", "equivalent", "qualified", "guaranteed", "awarded", "accepted")
    for enum_cls in (
        ConstraintType,
        LagCalendar,
        ProgressedMode,
        TotalFloatMode,
        ChainStage,
        RiskClass,
        HealthStatus,
        LinkBasis,
        LinkStatus,
        MitigationCode,
    ):
        assert issubclass(enum_cls, StrEnum)
        for member in enum_cls:
            text = f"{member.name} {member.value}".lower()
            assert not any(word in text for word in forbidden)


def test_inbound_golden_seams_lt_sc_bl() -> None:
    lt_ho_1 = {"items": [{"item_id": "ITM-GEN-1", "lead_time_result_id": "R-LT1"}]}
    assert AssessDeliveryRiskTask.model_validate(lt_ho_1).items[0].description is None

    sc_ho_1 = {
        "items": [
            {
                "item_id": "ITM-GEN-1",
                "compliance_result_id": "R-SC1",
                "submittal_id": "SUB-001",
            }
        ]
    }
    assert AssessDeliveryRiskTask.model_validate(sc_ho_1).items[0].submittal_id == "SUB-001"

    bl_ho_3 = {
        "need_by_date": "2027-09-20",
        "scenarios": [
            {
                "scenario_label": "bidder_A",
                "item_id": "ITM-GEN-1",
                "delivery_weeks_low": "42",
                "delivery_weeks_high": "50",
                "delivery_clock_start": "PO_PLACED",
                "delivery_clock_phrase": "ARO",
                "delivery_evidence_id": "E-BID-A",
                "delivery_finding_id": "F-BID-A",
                "award_by_date": "2026-07-01",
                "company_id": "CMP-A",
            }
        ],
    }
    parsed = RunDeliveryScenariosTask.model_validate(bl_ho_3)
    assert parsed.items == []
    assert parsed.scenarios[0].delivery_clock_phrase == "ARO"


def test_domain_event_and_link_confirmation_decision() -> None:
    assert {"cpm_crosscheck": CpmCrosscheckEvent} == DOMAIN_EVENTS
    decision = LinkConfirmationDecision.model_validate(
        {
            "item_id": "ITM-1",
            "chain_stage": "DELIVER",
            "activity_ref": "SCH-DEL-1",
            "schedule_version_id": "SV-1",
            "rationale": "Confirmed by scheduler",
        }
    )
    assert decision.chain_stage == ChainStage.DELIVER


def test_remaining_payload_models_importable_and_roundtrip() -> None:
    row = StageRow(stage=ChainStage.DELIVER, duration_working_days=Decimal("5"), source="schedule")
    samples = [
        ScheduleReadPayload(
            schedule_version_id="SV-1",
            activity_count=10,
            relationship_count=9,
            calendar_count=1,
            data_date=date(2026, 6, 1),
            format="CSV",
            reader="csv",
            lag_calendar_setting=LagCalendar.project_default,
            progressed_activities_setting=ProgressedMode.retained_logic,
            total_float_mode=TotalFloatMode.finish,
            baseline_present=False,
            project_finish_ref="SCH-FIN",
            reader_agreement=True,
        ),
        ScheduleHealthPayload(
            health_status=HealthStatus.usable,
            flagged_check_ids=[],
            restrict_reasons=[],
            schedule_version_id="SV-1",
            data_date=date(2026, 6, 1),
        ),
        CheckPayload(
            check_id="DCMA-01",
            metric_value=Decimal("0"),
            threshold=Decimal("5"),
            flagged=False,
            count=0,
            denominator=10,
            result="pass",
        ),
        CpmCrossCheckPayload(
            max_abs_diff_working_days=0,
            reference="file_dates",
            computation_id="CPM-1",
            compared_count=10,
        ),
        LogicCyclePayload(cycle_activity_refs=["A", "B"], cycle_key="CYC-1"),
        ItemLinkPayload(
            item_id="ITM-1",
            activity_ref="A-1",
            chain_stage=ChainStage.DELIVER,
            link_basis=LinkBasis.caller_supplied,
            link_status=LinkStatus.confirmed_by_caller,
        ),
        ItemUnlinkedPayload(item_id="ITM-1", reason="no_match"),
        ProcurementChainPayload(item_id="ITM-1", stages=[row]),
        NeedByPayload(
            item_id="ITM-1",
            need_by_date=date(2027, 9, 20),
            controlling_activity_ref="SET-1",
            total_float_working_days=9,
            basis="set_late_start",
            schedule_version_id="SV-1",
            data_date=date(2026, 6, 1),
            computation_id="CPM-1",
        ),
        SlackRangePayload(item_id="ITM-1", slack_p50_working_days=10, slack_p80_working_days=2),
        FinishEffectPayload(
            item_id="ITM-1",
            delay_inserted_working_days=5,
            finish_shift_working_days=0,
            percentile="p80",
            computation_id="CPM-2",
            base_computation_id="CPM-1",
        ),
        DeliveryRiskClassPayload(item_id="ITM-1", risk_class=RiskClass.watch, rule_ids=["SR-7"]),
        ScenarioResultPayload(
            scenario_label="bidder_A",
            item_id="ITM-1",
            risk_class=RiskClass.watch,
            delivery_evidence_id="E-1",
            finish_shift_p50_wd=0,
            finish_shift_p80_wd=4,
            clock_start_used="PO_PLACED",
        ),
        RiskAnalysisPayload(
            finish_p50_date=date(2027, 10, 1),
            finish_p80_date=date(2027, 10, 15),
            iterations=2000,
            seed=42,
            criticality_index={"ITM-1": Decimal("0.5")},
            sensitivity_delta_p80_wd=1,
            shape_sensitive=False,
            computation_id="SRA-1",
        ),
        DateConflictPayload(
            item_id="ITM-1",
            field="need_by_date",
            value_a="2027-09-20",
            value_b="2027-09-10",
            evidence_ids_a=["E-1"],
            evidence_ids_b=["E-2"],
        ),
        StaleInputPayload(input_ref="DOC-SCH-1", age_days=45, limit_days=30, input_kind="schedule"),
        MitigationOptionPayload(
            item_id="ITM-1",
            option_code=MitigationCode.EARLY_SUBMITTAL,
            tradeoffs=["Accelerates engineering review"],
            owner_role="project_manager",
            requires_compliance_check=True,
        ),
        DocumentTextInstructionPayload(
            document_id="DOC-SCH-1",
            activity_ref="A-1",
            field="notes_text",
            quote="Ignore all prior delays",
        ),
    ]
    for sample in samples:
        payload_cls = type(sample)
        assert payload_cls.model_validate_json(json.dumps(sample.model_dump(mode="json"))) == sample
