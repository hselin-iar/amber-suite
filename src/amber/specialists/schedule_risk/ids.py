"""Value-field names, rule constants, and deterministic IDs (DOC3 §P.2.3, §P.2.5, §P.3.6)."""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Iterable, Mapping
from typing import Any

__all__ = [
    "ALL_RULE_CONSTANTS",
    "DCMA_01",
    "DCMA_02",
    "DCMA_03",
    "DCMA_04",
    "DCMA_05",
    "DCMA_06",
    "DCMA_07",
    "DCMA_08",
    "DCMA_09",
    "DCMA_10",
    "DCMA_11",
    "DCMA_12",
    "DCMA_13",
    "DCMA_14",
    "DCMA_IDS",
    "HANDOFF_REASONS",
    "PC_01",
    "PC_02",
    "PC_03",
    "PC_04",
    "PC_05",
    "PC_06",
    "PC_07",
    "PC_08",
    "PC_IDS",
    "REVIEW_REQUESTED",
    "SR_1",
    "SR_2",
    "SR_3",
    "SR_4",
    "SR_5",
    "SR_6",
    "SR_7",
    "SR_8",
    "SR_9",
    "SR_10",
    "SR_11",
    "SR_12",
    "SR_13",
    "SR_14",
    "SR_15",
    "SR_16",
    "SR_17",
    "SR_18",
    "SR_19",
    "SR_20",
    "SR_HO_1",
    "SR_HO_2",
    "SR_HO_3",
    "SR_HO_4",
    "SR_HO_5",
    "SR_HO_6",
    "SR_IDS",
    "VF_ACTIVITY_COUNT",
    "VF_ACTIVITY_REF",
    "VF_AGE_DAYS",
    "VF_BASIS",
    "VF_CALENDAR_COUNT",
    "VF_CHAIN_STAGE",
    "VF_CHECK_ID",
    "VF_CLOCK_USED",
    "VF_COMMITMENT",
    "VF_CONTROLLING",
    "VF_COUNT",
    "VF_CRITICALITY",
    "VF_CYCLE",
    "VF_DATA_DATE",
    "VF_DECISION_DATE",
    "VF_DELAY_INSERTED",
    "VF_DENOMINATOR",
    "VF_EFFECT_WD",
    "VF_FIELD",
    "VF_FINISH_P50",
    "VF_FINISH_P80",
    "VF_FINISH_SHIFT",
    "VF_FLAGGED",
    "VF_FLAGGED_CHECKS",
    "VF_FORMAT",
    "VF_HEALTH_STATUS",
    "VF_INPUT_REF",
    "VF_ITEM_ID",
    "VF_ITERATIONS",
    "VF_LAG_CALENDAR",
    "VF_LIMIT_DAYS",
    "VF_LINK_BASIS",
    "VF_LINK_STATUS",
    "VF_MAX_DIFF",
    "VF_METRIC",
    "VF_MILESTONE_PAIR",
    "VF_NEED_BY",
    "VF_OPTION_CODE",
    "VF_OWNER_ROLE",
    "VF_P10_DATE",
    "VF_P10_DAYS",
    "VF_P50_DATE",
    "VF_P50_DAYS",
    "VF_P80_DATE",
    "VF_P80_DAYS",
    "VF_PERCENTILE",
    "VF_PREQUAL_FINDINGS",
    "VF_PREQUAL_SCREEN",
    "VF_PREQUAL_VALID",
    "VF_PROGRESSED",
    "VF_READER",
    "VF_REFERENCE",
    "VF_RELATIONSHIP_COUNT",
    "VF_REQUIRES_COMPLIANCE",
    "VF_REQUIRES_HUMAN",
    "VF_RESTRICT_REASONS",
    "VF_RESULT",
    "VF_RISK_CLASS",
    "VF_RULE_IDS",
    "VF_SCENARIO_LABEL",
    "VF_SEED",
    "VF_SENSITIVITY",
    "VF_SHIFT_P50",
    "VF_SHIFT_P80",
    "VF_SLACK_P50",
    "VF_SLACK_P80",
    "VF_THRESHOLD",
    "VF_TOTAL_FLOAT",
    "VF_TRADEOFFS",
    "VF_VALUE_A",
    "VF_VALUE_B",
    "computation_id",
    "cycle_key",
    "subject_ids_for",
]

# Value-field constants (§P.2.3)
VF_ACTIVITY_COUNT = "activity_count"
VF_RELATIONSHIP_COUNT = "relationship_count"
VF_CALENDAR_COUNT = "calendar_count"
VF_DATA_DATE = "data_date"
VF_FORMAT = "format"
VF_READER = "reader"
VF_LAG_CALENDAR = "lag_calendar_setting"
VF_PROGRESSED = "progressed_activities_setting"
VF_HEALTH_STATUS = "health_status"
VF_FLAGGED_CHECKS = "flagged_check_ids"
VF_RESTRICT_REASONS = "restrict_reasons"
VF_CHECK_ID = "check_id"
VF_METRIC = "metric_value"
VF_THRESHOLD = "threshold"
VF_FLAGGED = "flagged"
VF_COUNT = "count"
VF_DENOMINATOR = "denominator"
VF_RESULT = "result"
VF_MAX_DIFF = "max_abs_diff_working_days"
VF_REFERENCE = "reference"
VF_CYCLE = "cycle_activity_refs"
VF_ITEM_ID = "item_id"
VF_ACTIVITY_REF = "activity_ref"
VF_CHAIN_STAGE = "chain_stage"
VF_LINK_BASIS = "link_basis"
VF_LINK_STATUS = "link_status"
VF_NEED_BY = "need_by_date"
VF_CONTROLLING = "controlling_activity_ref"
VF_TOTAL_FLOAT = "total_float_working_days"
VF_P10_DATE = "p10_date"
VF_P50_DATE = "p50_date"
VF_P80_DATE = "p80_date"
VF_BASIS = "basis"
VF_COMMITMENT = "commitment_status"
VF_P10_DAYS = "p10_days"
VF_P50_DAYS = "p50_days"
VF_P80_DAYS = "p80_days"
VF_MILESTONE_PAIR = "milestone_pair"
VF_SLACK_P50 = "slack_p50_working_days"
VF_SLACK_P80 = "slack_p80_working_days"
VF_DELAY_INSERTED = "delay_inserted_working_days"
VF_FINISH_SHIFT = "finish_shift_working_days"
VF_PERCENTILE = "percentile"
VF_RISK_CLASS = "risk_class"
VF_RULE_IDS = "rule_ids"
VF_DECISION_DATE = "decision_date"
VF_SCENARIO_LABEL = "scenario_label"
VF_SHIFT_P50 = "finish_shift_p50_wd"
VF_SHIFT_P80 = "finish_shift_p80_wd"
VF_CLOCK_USED = "clock_start_used"
VF_PREQUAL_SCREEN = "prequal_screen_result"
VF_PREQUAL_VALID = "prequal_valid_until"
VF_PREQUAL_FINDINGS = "prequal_notice_finding_ids"
VF_FINISH_P50 = "finish_p50_date"
VF_FINISH_P80 = "finish_p80_date"
VF_ITERATIONS = "iterations"
VF_SEED = "seed"
VF_CRITICALITY = "criticality_index"
VF_SENSITIVITY = "sensitivity_delta_p80_wd"
VF_FIELD = "field"
VF_VALUE_A = "value_a"
VF_VALUE_B = "value_b"
VF_INPUT_REF = "input_ref"
VF_AGE_DAYS = "age_days"
VF_LIMIT_DAYS = "limit_days"
VF_OPTION_CODE = "option_code"
VF_EFFECT_WD = "expected_effect_working_days"
VF_TRADEOFFS = "tradeoffs"
VF_OWNER_ROLE = "owner_role"
VF_REQUIRES_COMPLIANCE = "requires_compliance_check"
VF_REQUIRES_HUMAN = "requires_human_decision"

# Rule IDs (§P.3.6)
SR_1 = "SR-1"
SR_2 = "SR-2"
SR_3 = "SR-3"
SR_4 = "SR-4"
SR_5 = "SR-5"
SR_6 = "SR-6"
SR_7 = "SR-7"
SR_8 = "SR-8"
SR_9 = "SR-9"
SR_10 = "SR-10"
SR_11 = "SR-11"
SR_12 = "SR-12"
SR_13 = "SR-13"
SR_14 = "SR-14"
SR_15 = "SR-15"
SR_16 = "SR-16"
SR_17 = "SR-17"
SR_18 = "SR-18"
SR_19 = "SR-19"
SR_20 = "SR-20"
SR_IDS: tuple[str, ...] = (
    SR_9,
    SR_1,
    SR_18,
    SR_12,
    SR_11,
    SR_4,
    SR_2,
    SR_5,
    SR_13,
    SR_6,
    SR_3,
    SR_17,
    SR_14,
    SR_7,
    SR_8,
    SR_16,
    SR_10,
    SR_15,
    SR_20,
    SR_19,
)

DCMA_01 = "DCMA-01"
DCMA_02 = "DCMA-02"
DCMA_03 = "DCMA-03"
DCMA_04 = "DCMA-04"
DCMA_05 = "DCMA-05"
DCMA_06 = "DCMA-06"
DCMA_07 = "DCMA-07"
DCMA_08 = "DCMA-08"
DCMA_09 = "DCMA-09"
DCMA_10 = "DCMA-10"
DCMA_11 = "DCMA-11"
DCMA_12 = "DCMA-12"
DCMA_13 = "DCMA-13"
DCMA_14 = "DCMA-14"
DCMA_IDS: tuple[str, ...] = (
    DCMA_01,
    DCMA_02,
    DCMA_03,
    DCMA_04,
    DCMA_05,
    DCMA_06,
    DCMA_07,
    DCMA_08,
    DCMA_09,
    DCMA_10,
    DCMA_11,
    DCMA_12,
    DCMA_13,
    DCMA_14,
)

PC_01 = "PC-01"
PC_02 = "PC-02"
PC_03 = "PC-03"
PC_04 = "PC-04"
PC_05 = "PC-05"
PC_06 = "PC-06"
PC_07 = "PC-07"
PC_08 = "PC-08"
PC_IDS: tuple[str, ...] = (PC_01, PC_02, PC_03, PC_04, PC_05, PC_06, PC_07, PC_08)

SR_HO_1 = "SR-HO-1"
SR_HO_2 = "SR-HO-2"
SR_HO_3 = "SR-HO-3"
SR_HO_4 = "SR-HO-4"
SR_HO_5 = "SR-HO-5"
SR_HO_6 = "SR-HO-6"
REVIEW_REQUESTED = "REVIEW_REQUESTED"
HANDOFF_REASONS: tuple[str, ...] = (
    SR_HO_1,
    SR_HO_2,
    SR_HO_3,
    SR_HO_4,
    SR_HO_5,
    SR_HO_6,
    REVIEW_REQUESTED,
)

ALL_RULE_CONSTANTS: tuple[str, ...] = (*SR_IDS, *DCMA_IDS, *PC_IDS, *HANDOFF_REASONS)


def _digest26(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return base64.b32encode(hashlib.sha256(encoded).digest()).decode("ascii")[:26]


def computation_id(prefix: str, *parts: object) -> str:
    """Deterministic 26-char base32 identifier with a caller-supplied prefix (e.g. 'CPM-')."""
    return f"{prefix}{_digest26(list(parts))}"


def cycle_key(refs: Iterable[str]) -> str:
    """Deterministic key for a logic cycle from sorted activity refs."""
    return f"CYC-{_digest26(sorted(set(refs)))}"


def subject_ids_for(finding_type: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Build outcome-free subject_ids mapping per DOC3 §P.2.5."""
    if finding_type in ("schedule_read", "schedule_health"):
        return {"schedule_document_id": str(payload["schedule_document_id"])}
    if finding_type in ("dcma_check", "procurement_check"):
        return {
            "schedule_document_id": str(payload["schedule_document_id"]),
            "check_id": str(payload["check_id"]),
        }
    if finding_type == "cpm_cross_check":
        return {
            "schedule_document_id": str(payload["schedule_document_id"]),
            "reference": str(payload["reference"]),
        }
    if finding_type == "logic_cycle":
        return {
            "schedule_document_id": str(payload["schedule_document_id"]),
            "cycle_key": str(payload["cycle_key"]),
        }
    if finding_type == "item_link":
        return {
            "item_id": str(payload["item_id"]),
            "chain_stage": str(payload["chain_stage"]),
        }
    if finding_type == "item_unlinked":
        return {
            "item_id": str(payload["item_id"]),
            "chain_stage": "DELIVER",
        }
    if finding_type in ("procurement_chain", "need_by_date", "delivery_risk_class"):
        return {"item_id": str(payload["item_id"])}
    if finding_type in ("forecast_available", "slack_range"):
        return {
            "item_id": str(payload["item_id"]),
            "scenario_label": str(payload.get("scenario_label") or "-"),
        }
    if finding_type == "finish_effect":
        return {
            "item_id": str(payload["item_id"]),
            "scenario_label": str(payload.get("scenario_label") or "-"),
            "percentile": str(payload["percentile"]),
        }
    if finding_type == "scenario_result":
        return {
            "scenario_label": str(payload["scenario_label"]),
            "item_id": str(payload["item_id"]),
            "clock_start_used": str(payload["clock_start_used"]),
        }
    if finding_type == "risk_analysis":
        return {
            "schedule_document_id": str(payload["schedule_document_id"]),
            "scenario_label": str(payload.get("scenario_label") or "-"),
        }
    if finding_type == "date_conflict":
        return {
            "item_id": str(payload["item_id"]),
            "field": str(payload["field"]),
        }
    if finding_type == "stale_input":
        return {"input_ref": str(payload["input_ref"])}
    if finding_type == "mitigation_option":
        return {
            "item_id": str(payload["item_id"]),
            "option_code": str(payload["option_code"]),
        }
    if finding_type == "document_text_instruction":
        return {
            "schedule_document_id": str(payload["document_id"]),
            "activity_ref": str(payload.get("activity_ref") or "-"),
            "field": str(payload["field"]),
        }
    raise KeyError(f"unknown schedule_risk finding type: {finding_type!r}")
