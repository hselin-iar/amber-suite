"""Step 2 tests: config loader, ids constants, and vocabulary (DOC3 §P.13 row 2)."""

from __future__ import annotations

from pathlib import Path
from typing import get_args

import pytest

from amber.core.contract.tasks.schedule_risk import ScheduleRiskFindingType
from amber.specialists.schedule_risk import ids, vocabulary
from amber.specialists.schedule_risk.config import (
    config_hash,
    load_clock_anchors,
    load_dcma_config,
    load_mitigation_table,
    load_rulepack,
)

ROOT = Path(__file__).resolve().parents[3]


def test_config_hash_stable() -> None:
    rulepack_path = ROOT / "config" / "rulepacks" / "schedule_risk.yaml"
    dcma_path = ROOT / "config" / "schedule_risk" / "dcma_pam_200_1.yaml"
    mit_path = ROOT / "config" / "schedule_risk" / "mitigation_table.yaml"
    anchors_path = ROOT / "config" / "schedule_risk" / "clock_anchors.yaml"

    rp = load_rulepack(rulepack_path)
    dcma = load_dcma_config(dcma_path)
    mit = load_mitigation_table(mit_path)
    anchors = load_clock_anchors(anchors_path)

    assert rp["version"]
    assert len(dcma.dcma) == 14
    assert len(dcma.pc) == 8
    assert len(mit.options) >= 11
    assert "PO_PLACED" in anchors.anchors

    assert config_hash(rulepack_path) == config_hash(rulepack_path)
    assert config_hash(dcma_path) == config_hash(dcma_path)


def test_rulepack_rejects_missing_basis(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text(
        "version: test\nnear_critical_wd:\n  value: 10\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="basis"):
        load_rulepack(bad)


def test_every_ids_constant_in_rulepack_or_rule_table() -> None:
    dcma = load_dcma_config(ROOT / "config" / "schedule_risk" / "dcma_pam_200_1.yaml")
    dcma_keys = set(dcma.dcma) | set(dcma.pc)
    assert set(ids.DCMA_IDS) == {f"DCMA-{i:02d}" for i in range(1, 15)}
    assert set(ids.PC_IDS) == {f"PC-{i:02d}" for i in range(1, 9)}
    assert set(ids.DCMA_IDS) <= dcma_keys
    assert set(ids.PC_IDS) <= dcma_keys
    assert set(ids.SR_IDS) == {f"SR-{i}" for i in range(1, 21)}
    assert set(ids.HANDOFF_REASONS) == {
        "SR-HO-1",
        "SR-HO-2",
        "SR-HO-3",
        "SR-HO-4",
        "SR-HO-5",
        "SR-HO-6",
        "REVIEW_REQUESTED",
    }
    assert set(ids.ALL_RULE_CONSTANTS) == (
        set(ids.SR_IDS) | set(ids.DCMA_IDS) | set(ids.PC_IDS) | set(ids.HANDOFF_REASONS)
    )


def test_vocabulary_contains_no_approval_or_price_words() -> None:
    forbidden_approval = (
        "approved",
        "equivalent",
        "qualified",
        "guaranteed",
        "awarded",
        "accepted",
    )
    forbidden_price = ("$", "usd", "eur", "gbp", "price", "cost")
    for text in vocabulary.SUMMARY_TEMPLATES.values():
        lowered = text.lower()
        assert not any(w in lowered for w in forbidden_approval)
        assert not any(w in lowered for w in forbidden_price)
        assert vocabulary.check_forbidden(text) == []

    for term in vocabulary.FORBIDDEN_TERMS:
        assert vocabulary.check_forbidden(f"The vendor is {term} on this schedule.")


def test_subject_ids_for_covers_all_finding_types() -> None:
    sample_payloads: dict[str, dict[str, object]] = {
        "schedule_read": {"schedule_document_id": "DOC-1"},
        "schedule_health": {"schedule_document_id": "DOC-1"},
        "dcma_check": {"schedule_document_id": "DOC-1", "check_id": "DCMA-01"},
        "procurement_check": {"schedule_document_id": "DOC-1", "check_id": "PC-01"},
        "cpm_cross_check": {"schedule_document_id": "DOC-1", "reference": "file_dates"},
        "logic_cycle": {"schedule_document_id": "DOC-1", "cycle_key": "CYC-1"},
        "item_link": {"item_id": "ITM-1", "chain_stage": "DELIVER"},
        "item_unlinked": {"item_id": "ITM-1"},
        "procurement_chain": {"item_id": "ITM-1"},
        "need_by_date": {"item_id": "ITM-1"},
        "forecast_available": {"item_id": "ITM-1", "scenario_label": None},
        "slack_range": {"item_id": "ITM-1", "scenario_label": "bidder_A"},
        "finish_effect": {"item_id": "ITM-1", "scenario_label": None, "percentile": "p80"},
        "delivery_risk_class": {"item_id": "ITM-1"},
        "scenario_result": {
            "scenario_label": "bidder_A",
            "item_id": "ITM-1",
            "clock_start_used": "PO_PLACED",
        },
        "risk_analysis": {"schedule_document_id": "DOC-1", "scenario_label": None},
        "date_conflict": {"item_id": "ITM-1", "field": "need_by_date"},
        "stale_input": {"input_ref": "DOC-1"},
        "mitigation_option": {"item_id": "ITM-1", "option_code": "EARLY_SUBMITTAL"},
        "document_text_instruction": {
            "document_id": "DOC-1",
            "activity_ref": None,
            "field": "notes_text",
        },
    }
    assert set(sample_payloads) == set(get_args(ScheduleRiskFindingType))
    for ftype, payload in sample_payloads.items():
        subject_ids = ids.subject_ids_for(ftype, payload)
        assert isinstance(subject_ids, dict)
        assert subject_ids
