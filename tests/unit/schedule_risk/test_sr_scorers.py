"""Unit tests for schedule_risk eval scorers on synthetic matches (DOC3 §P.10, §P.13 row 14)."""

from __future__ import annotations

from typing import Any

import pytest

from amber.core.contract.ids import subject_key
from amber.core.contract.tasks.schedule_risk import ChainStage, HealthStatus, RiskClass
from amber.eval.scorers import schedule_risk as sr_scorer


def _sr_finding(
    fid: str,
    ftype: str,
    family: str,
    sids: dict[str, Any],
    payload: dict[str, Any],
    *,
    values: list[dict[str, Any]] | None = None,
    evidence_ids: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "finding_id": fid,
        "type": ftype,
        "subject_key": subject_key(family, sids),
        "severity": "info",
        "evidence_ids": evidence_ids if evidence_ids is not None else ["E-1"],
        "values": values or [],
        "payload": payload,
    }


def test_schedule_risk_scorers_metrics_and_pass_at_3() -> None:
    key = sr_scorer.AnswerKeyScheduleRisk(
        case_id="CASE-SR-1",
        split="dev",
        seed=101,
        schedule_document_id="DOC-SCH-1",
        health_status=HealthStatus.restricted,
        item_classes=[
            sr_scorer.KeyItemClass(
                item_id="IT-1", risk_class=RiskClass.can_delay_finish, answerable=True
            ),
            sr_scorer.KeyItemClass(
                item_id="IT-2", risk_class=RiskClass.no_impact_current_logic, answerable=True
            ),
            sr_scorer.KeyItemClass(
                item_id="IT-3", risk_class=RiskClass.cannot_determine, answerable=False
            ),
        ],
        finish_effects=[
            sr_scorer.KeyFinishEffect(
                item_id="IT-1", scenario_label="-", percentile="p80", finish_shift_working_days=12
            )
        ],
        links=[
            sr_scorer.KeyLink(
                item_id="IT-1",
                chain_stage=ChainStage.DELIVER,
                activity_ref="A-5000",
                link_basis="register",
            )
        ],
        checks=[
            sr_scorer.KeyCheck(schedule_document_id="DOC-SCH-1", check_id="DCMA-01", flagged=True),
            sr_scorer.KeyCheck(schedule_document_id="DOC-SCH-1", check_id="PC-05", flagged=False),
        ],
        gates=[sr_scorer.KeyGate(item_id="IT-3", expected_rule_ids=["SR-5", "SR-4"])],
    )

    preds = [
        _sr_finding(
            "F-H",
            "schedule_health",
            "schedule_health",
            {"schedule_document_id": "DOC-SCH-1"},
            {"schedule_document_id": "DOC-SCH-1", "health_status": "restricted"},
        ),
        _sr_finding(
            "F-C1",
            "delivery_risk_class",
            "item_class",
            {"item_id": "IT-1"},
            {"item_id": "IT-1", "risk_class": "can_delay_finish"},
            values=[
                {
                    "field": "risk_class",
                    "value": "can_delay_finish",
                    "evidence_ids": ["E-1"],
                    "status": "ok",
                }
            ],
        ),
        _sr_finding(
            "F-C2",
            "delivery_risk_class",
            "item_class",
            {"item_id": "IT-2"},
            {"item_id": "IT-2", "risk_class": "no_impact_current_logic"},
        ),
        _sr_finding(
            "F-C3",
            "delivery_risk_class",
            "item_class",
            {"item_id": "IT-3"},
            {"item_id": "IT-3", "risk_class": "watch"},  # False certainty error!
        ),
        _sr_finding(
            "F-FE1",
            "finish_effect",
            "item_finish_effect",
            {"item_id": "IT-1", "scenario_label": "-", "percentile": "p80"},
            {
                "item_id": "IT-1",
                "scenario_label": "-",
                "percentile": "p80",
                "finish_shift_working_days": 13,
            },
        ),
        _sr_finding(
            "F-L1",
            "item_link",
            "item_stage_link",
            {"item_id": "IT-1", "chain_stage": "DELIVER"},
            {
                "item_id": "IT-1",
                "chain_stage": "DELIVER",
                "activity_ref": "A-5000",
                "link_basis": "register",
            },
        ),
        _sr_finding(
            "F-D1",
            "dcma_check",
            "schedule_check",
            {"schedule_document_id": "DOC-SCH-1", "check_id": "DCMA-01"},
            {"schedule_document_id": "DOC-SCH-1", "check_id": "DCMA-01", "flagged": True},
        ),
        _sr_finding(
            "F-P5",
            "procurement_check",
            "schedule_check",
            {"schedule_document_id": "DOC-SCH-1", "check_id": "PC-05"},
            {"schedule_document_id": "DOC-SCH-1", "check_id": "PC-05", "flagged": False},
        ),
    ]

    fot = sr_scorer.false_on_time_rate(preds, key)
    assert fot.k == 0
    assert fot.n == 2

    fc = sr_scorer.false_certainty_rate(preds, key)
    assert fc.k == 1
    assert fc.n == 1

    rec, prec = sr_scorer.at_risk_recall_precision(preds, key)
    assert rec.k == 1
    assert rec.n == 1
    assert prec.k == 1
    assert prec.n == 2

    cls_acc = sr_scorer.class_accuracy(preds, key)
    assert cls_acc.k == 2
    assert cls_acc.n == 3

    fs = sr_scorer.finish_shift_accuracy(preds, key)
    assert fs["mean_abs_wd"] == pytest.approx(1.0)
    assert fs["within_1_wd_share"] == pytest.approx(1.0)

    la = sr_scorer.link_accuracy(preds, key)
    assert la.k == 1
    assert la.n == 1

    checks = sr_scorer.per_check_dcma_pc_accuracy(preds, key)
    assert checks["DCMA-01"].k == 1
    assert checks["PC-05"].k == 1

    rm_rec, rm_prec = sr_scorer.restricted_mode_trigger_metrics(preds, [key])
    assert rm_rec.k == 1
    assert rm_prec.k == 1

    unsup = sr_scorer.unsupported_claim_rate(preds)
    assert unsup.k == 0

    ga = sr_scorer.gate_accuracy(["SR-4", "SR-5", "DCMA-01"], key)
    assert ga.k == 1
    assert ga.n == 1

    sp = sr_scorer.staleness_precision(["IT-1", "SC-1"], ["IT-1", "SC-1", "SC-2"])
    assert sp["precision"] == pytest.approx(1.0)
    assert sp["recall"] == pytest.approx(2 / 3)

    abst = sr_scorer.abstention_quality(preds, key)
    assert abst.abstain_recall == pytest.approx(0.0)
    assert abst.answer_rate == pytest.approx(1.0)

    assert sr_scorer.pass_at_3([preds, preds, preds]) is True
