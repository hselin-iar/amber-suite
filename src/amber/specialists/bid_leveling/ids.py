"""Rule-ID constants, value-field constants, and deterministic IDs (DOC3 §P.2.3, §P.2.5, §P.3.3)."""

from __future__ import annotations

import base64
import hashlib
import re
from collections.abc import Mapping
from typing import Any, get_args

from pydantic import BaseModel

from amber.core.contract.ids import canonical_json, finding_id, subject_key
from amber.core.contract.tasks.bid_leveling import TaxonomyCode

__all__ = [
    "ALL_RULE_IDS",
    "ATOMIZER_VERSION",
    "BL_1",
    "BL_2",
    "BL_3",
    "BL_4",
    "BL_5",
    "BL_6",
    "BL_7",
    "BL_8",
    "BL_9",
    "BL_10",
    "BL_11",
    "BL_12",
    "BL_13",
    "BL_14",
    "BL_15",
    "BL_16",
    "BL_17",
    "BL_18",
    "BL_19",
    "BL_20",
    "BL_21",
    "BL_22",
    "BL_23",
    "BL_24",
    "BL_25",
    "BL_HO_1",
    "BL_HO_2",
    "BL_HO_3",
    "BL_HO_4",
    "BL_HO_5",
    "BL_IDX_CARRY",
    "HANDOFF_CODES",
    "REVIEW_REQUESTED",
    "TAXONOMY_CODES",
    "VF_BASE",
    "VF_BENCH_KIND",
    "VF_BENCH_N",
    "VF_CLOCK_PHRASE_EVIDENCE",
    "VF_CODE",
    "VF_COMPANY_ID",
    "VF_CURRENCY",
    "VF_DAYS_ASOF",
    "VF_DAYS_AWARD",
    "VF_DEL_CLOCK_END",
    "VF_DEL_CLOCK_PHRASE",
    "VF_DEL_CLOCK_START",
    "VF_DEL_CLOCK_START_ALIAS",
    "VF_DEL_EVIDENCE",
    "VF_DEL_FIRMNESS",
    "VF_DEL_HIGH",
    "VF_DEL_LOW",
    "VF_DISTANCE",
    "VF_ESC_BASE_MONTH",
    "VF_ESC_CAP",
    "VF_ESC_CUR_RULE",
    "VF_ESC_FIXED",
    "VF_ESC_FLOOR",
    "VF_ESC_NAMED",
    "VF_ESC_SERIES",
    "VF_EST_HIGH",
    "VF_EST_LOW",
    "VF_EXP_BASIS",
    "VF_EXP_HIGH",
    "VF_EXP_LOW",
    "VF_EXP_TREND",
    "VF_HORIZON",
    "VF_IDX_PRELIM",
    "VF_IDX_SUSPECT",
    "VF_INCL_QTY",
    "VF_ITEM_ID",
    "VF_LEVELED_HIGH",
    "VF_LEVELED_LOW",
    "VF_MAPPING",
    "VF_ORDERING",
    "VF_PLUG_BASIS",
    "VF_PLUG_HIGH_PCT",
    "VF_PLUG_LOW_PCT",
    "VF_PROXY",
    "VF_PROXY_BASKET",
    "VF_QTY_UNIT",
    "VF_QUANTITY",
    "VF_RANGE_OPEN",
    "VF_REQ_QTY",
    "VF_ROBUST",
    "VF_SCREEN_ID",
    "VF_SEP_MARGIN",
    "VF_STATED_ADJ",
    "VF_TAX_STATUS",
    "VF_TREATMENT",
    "VF_UNPRICED_N",
    "VF_VALIDITY_BASIS",
    "VF_VALIDITY_DAYS",
    "VF_VALID_UNTIL",
    "baseline_line_id",
    "clause_id",
    "computation_id",
    "finding_id",
    "subject_ids_for",
    "subject_key",
]

ATOMIZER_VERSION = "atomizer-1.0.0"

BL_1 = "BL-1"
BL_2 = "BL-2"
BL_3 = "BL-3"
BL_4 = "BL-4"
BL_5 = "BL-5"
BL_6 = "BL-6"
BL_7 = "BL-7"
BL_8 = "BL-8"
BL_9 = "BL-9"
BL_10 = "BL-10"
BL_11 = "BL-11"
BL_12 = "BL-12"
BL_13 = "BL-13"
BL_14 = "BL-14"
BL_15 = "BL-15"
BL_IDX_CARRY = "BL-IDX-CARRY"
BL_16 = "BL-16"
BL_17 = "BL-17"
BL_18 = "BL-18"
BL_19 = "BL-19"
BL_20 = "BL-20"
BL_21 = "BL-21"
BL_22 = "BL-22"
BL_23 = "BL-23"
BL_24 = "BL-24"
BL_25 = "BL-25"

ALL_RULE_IDS: tuple[str, ...] = (
    BL_1,
    BL_2,
    BL_3,
    BL_4,
    BL_5,
    BL_6,
    BL_7,
    BL_8,
    BL_9,
    BL_10,
    BL_11,
    BL_12,
    BL_13,
    BL_14,
    BL_15,
    BL_IDX_CARRY,
    BL_16,
    BL_17,
    BL_18,
    BL_19,
    BL_20,
    BL_21,
    BL_22,
    BL_23,
    BL_24,
    BL_25,
)

BL_HO_1 = "BL-HO-1"
BL_HO_2 = "BL-HO-2"
BL_HO_3 = "BL-HO-3"
BL_HO_4 = "BL-HO-4"
BL_HO_5 = "BL-HO-5"
REVIEW_REQUESTED = "REVIEW_REQUESTED"
HANDOFF_CODES: tuple[str, ...] = (
    BL_HO_1,
    BL_HO_2,
    BL_HO_3,
    BL_HO_4,
    BL_HO_5,
    REVIEW_REQUESTED,
)

TAXONOMY_CODES: tuple[str, ...] = get_args(TaxonomyCode)

VF_BASE = "base_price_amount"
VF_CURRENCY = "currency"
VF_STATED_ADJ = "stated_adjustment_amount"
VF_EST_LOW = "estimated_adjustment_low_amount"
VF_EST_HIGH = "estimated_adjustment_high_amount"
VF_UNPRICED_N = "unpriced_line_count"
VF_LEVELED_LOW = "leveled_low_amount"
VF_LEVELED_HIGH = "leveled_high_amount"
VF_RANGE_OPEN = "range_open"
VF_PLUG_BASIS = "plug_basis"
VF_PLUG_LOW_PCT = "plug_band_low_pct"
VF_PLUG_HIGH_PCT = "plug_band_high_pct"
VF_MAPPING = "mapping_status"
VF_CODE = "taxonomy_code"
VF_TAX_STATUS = "taxonomy_status"
VF_TREATMENT = "treatment"
VF_INCL_QTY = "included_qty"
VF_REQ_QTY = "required_qty"
VF_QTY_UNIT = "qty_unit"
VF_VALIDITY_DAYS = "validity_days"
VF_VALIDITY_BASIS = "validity_day_basis"
VF_VALID_UNTIL = "valid_until_date"
VF_DAYS_ASOF = "days_remaining_at_as_of"
VF_DAYS_AWARD = "days_remaining_at_award"
VF_ESC_NAMED = "escalation_index_named_text_ref"
VF_ESC_SERIES = "escalation_index_series_id"
VF_ESC_BASE_MONTH = "escalation_base_month"
VF_ESC_CUR_RULE = "escalation_current_month_rule"
VF_ESC_FIXED = "escalation_fixed_share"
VF_ESC_CAP = "escalation_cap_pct"
VF_ESC_FLOOR = "escalation_floor_pct"
VF_EXP_LOW = "exposure_low_amount"
VF_EXP_TREND = "exposure_trend_amount"
VF_EXP_HIGH = "exposure_high_amount"
VF_EXP_BASIS = "exposure_basis"
VF_PROXY = "proxy"
VF_PROXY_BASKET = "proxy_basket"
VF_IDX_SUSPECT = "index_value_suspect"
VF_HORIZON = "exposure_horizon_months"
VF_IDX_PRELIM = "index_values_preliminary"
VF_SCREEN_ID = "screen_id"
VF_BENCH_KIND = "benchmark_kind"
VF_BENCH_N = "benchmark_n"
VF_DISTANCE = "distance_pct"
VF_SEP_MARGIN = "separation_margin_amount"
VF_ROBUST = "rank_robust_to_commercial"
VF_ORDERING = "ordering"

VF_DEL_LOW = "delivery_weeks_low"
VF_DEL_HIGH = "delivery_weeks_high"
VF_DEL_CLOCK_START = "delivery_clock_start"
VF_DEL_CLOCK_START_ALIAS = "delivery_clock_start_event"
VF_DEL_CLOCK_PHRASE = "delivery_clock_phrase"
VF_DEL_CLOCK_END = "delivery_clock_end"
VF_DEL_EVIDENCE = "delivery_evidence_id"
VF_CLOCK_PHRASE_EVIDENCE = "clock_phrase_evidence_id"
VF_DEL_FIRMNESS = "delivery_firmness"
VF_QUANTITY = "quantity"
VF_COMPANY_ID = "company_id"
VF_ITEM_ID = "item_id"


def _h26(obj: Any) -> str:
    digest = hashlib.sha256(canonical_json(obj).encode("utf-8")).digest()
    return base64.b32encode(digest).decode("ascii")[:26]


def _norm_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def baseline_line_id(package_id: str, spec_ref: str, text: str) -> str:
    """Stable identifier across rebuilds unless normalized line text changes (§P.2.5)."""
    return f"bln-{_h26({'p': package_id, 's': _norm_text(spec_ref), 't': _norm_text(text)})}"


def clause_id(document_lineage_id: str, locator: Mapping[str, Any] | Any, text_hash: str) -> str:
    """Stable clause identifier keyed by lineage, locator, and text hash (§P.2.5)."""
    loc_data: Any = locator.model_dump() if isinstance(locator, BaseModel) else locator
    return f"cl-{_h26({'d': document_lineage_id, 'l': loc_data, 't': text_hash})}"


def computation_id(function: str, version: str, inputs: Any) -> str:
    """Deterministic `cmp-<h26>` identifier for computed financial outputs (§P.3.2)."""
    return f"cmp-{_h26({'fn': function, 'ver': version, 'in': inputs})}"


def _locator_hash(locator: Any) -> str:
    data = locator.model_dump() if hasattr(locator, "model_dump") else locator
    return _h26(data)


def subject_ids_for(finding_type: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Extract outcome-free subject_ids dictionary per §P.2.5 table (ruling R4)."""
    pkg = str(payload["package_id"])
    if finding_type == "baseline_line":
        return {"package_id": pkg, "baseline_line_id": str(payload["baseline_line_id"])}
    if finding_type == "baseline_conflict":
        joined = ",".join(sorted(str(x) for x in payload["baseline_line_ids"]))
        return {"package_id": pkg, "baseline_line_ids": joined}
    if finding_type == "document_currency":
        return {"package_id": pkg, "bidder_id": str(payload.get("bidder_id") or "-")}
    if finding_type == "bid_intake":
        return {"package_id": pkg, "bidder_id": str(payload["bidder_id"])}
    if finding_type == "line_mapping":
        return {
            "package_id": pkg,
            "bidder_id": str(payload["bidder_id"]),
            "baseline_line_id": str(payload["baseline_line_id"]),
        }
    if finding_type in ("exclusion", "condition", "qualification"):
        return {
            "package_id": pkg,
            "bidder_id": str(payload["bidder_id"]),
            "clause_id": str(payload["clause_id"]),
        }
    if finding_type == "delivery_claim":
        return {
            "package_id": pkg,
            "bidder_id": str(payload["bidder_id"]),
            "item_id": str(payload["item_id"]),
        }
    if finding_type == "entity_unresolved":
        return {"package_id": pkg, "bidder_id": str(payload["bidder_id"])}
    if finding_type == "arithmetic_conflict":
        return {
            "package_id": pkg,
            "bidder_id": str(payload["bidder_id"]),
            "variant": str(payload["variant"]),
        }
    if finding_type == "adjustment":
        return {
            "package_id": pkg,
            "bidder_id": str(payload["bidder_id"]),
            "baseline_line_id": str(payload["baseline_line_id"]),
        }
    if finding_type == "leveled_range":
        return {"package_id": pkg, "bidder_id": str(payload["bidder_id"])}
    if finding_type == "commercial_risk":
        return {
            "package_id": pkg,
            "bidder_id": str(payload["bidder_id"]),
            "c_code": str(payload["c_code"]),
        }
    if finding_type == "validity_countdown":
        return {"package_id": pkg, "bidder_id": str(payload["bidder_id"])}
    if finding_type == "price_screen":
        return {
            "package_id": pkg,
            "bidder_id": str(payload["bidder_id"]),
            "screen_id": str(payload["screen_id"]),
            "baseline_line_id": str(payload.get("baseline_line_id") or "-"),
        }
    if finding_type == "possible_material_deviation":
        return {
            "package_id": pkg,
            "bidder_id": str(payload["bidder_id"]),
            "category": str(payload["category"]),
        }
    if finding_type == "ordering_statement":
        return {"package_id": pkg, "item_id": str(payload["item_id"])}
    if finding_type == "injection_text":
        return {
            "package_id": pkg,
            "bidder_id": str(payload["bidder_id"]),
            "document_id": str(payload["document_id"]),
            "locator_hash": _locator_hash(payload["locator"]),
        }
    if finding_type == "clarification_draft":
        return {
            "package_id": pkg,
            "bidder_id": str(payload["bidder_id"]),
            "issue_subject_key": str(payload["issue_subject_key"]),
        }
    raise KeyError(f"unknown bid_leveling finding_type: {finding_type!r}")
