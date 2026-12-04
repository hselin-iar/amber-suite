"""Reviewer constants and subject ids (DOC3-reviewer_challenger §P.1, §P.2.5)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final, cast

from amber.core.contract import ids as core_ids
from amber.core.contract.tasks.reviewer import subject_family_for

__all__ = [
    "ATOMIZE_TEMPLATES_PATH",
    "CHALLENGE_PAIRWISE",
    "CHECK_CONSISTENCY",
    "CHECK_KIND_DEFAULTS_PATH",
    "CONSISTENCY_REGISTRY_PATH",
    "INJECTION_PATTERNS_PATH",
    "OUTCOME_TYPES",
    "PACKAGE_OWNER",
    "PROCUREMENT_MANAGER",
    "RATIONALE_MAX_WORDS",
    "READ_FIELDS_PATH",
    "REVIEW_FINDINGS",
    "RUBRIC_DIR",
    "RULE_PACK_VERSION",
    "SECURITY_REVIEWER",
    "finding_id_for",
    "subject_ids_for",
    "subject_key_for",
]

REVIEW_FINDINGS: Final = "reviewer.review_findings"
CHECK_CONSISTENCY: Final = "reviewer.check_consistency"
CHALLENGE_PAIRWISE: Final = "reviewer.challenge_pairwise"

RULE_PACK_VERSION: Final = "rc-0.3"
"""Equals `version` of config/rulepacks/reviewer.yaml (a test asserts it)."""

# Config paths, relative to the config root (R3: each is a `config` dependency by this ref id).
RUBRIC_DIR: Final = "reviewer/rubric"
READ_FIELDS_PATH: Final = "reviewer/read_fields.yaml"
CONSISTENCY_REGISTRY_PATH: Final = "reviewer/consistency_registry.yaml"
CHECK_KIND_DEFAULTS_PATH: Final = "reviewer/check_kind_defaults.yaml"
ATOMIZE_TEMPLATES_PATH: Final = "reviewer/atomize_templates.yaml"
INJECTION_PATTERNS_PATH: Final = "reviewer/injection_patterns.yaml"

# Rule ids (RC-1..RC-21, §P.3.4)
RC_1, RC_2, RC_3, RC_4, RC_5, RC_6, RC_7 = (f"RC-{n}" for n in range(1, 8))
RC_8, RC_9, RC_10, RC_11, RC_12, RC_13, RC_14 = (f"RC-{n}" for n in range(8, 15))
RC_15, RC_16, RC_17, RC_18, RC_19, RC_20, RC_21 = (f"RC-{n}" for n in range(15, 22))
A2_DISABLED = "A2"
"""Check id when `reviewer.enabled` is false (A2 ablation): model items are not run."""
RC_ACCESS: Final = "RC-ACCESS"
E11_SNAPSHOT: Final = "E11"
"""Check id of a cited web page missing from the offline snapshot (§P.6 E11)."""
PRIVATE_BUDGET: Final = "PRIVATE-BUDGET"
"""Check id of the private-profile budgets (§P.3.5 pre_core step 7)."""

RATIONALE_MAX_WORDS: Final = 60
"""`submit_verdict.rationale` cap (§P.3.7 tool contract, not a tunable threshold)."""
FLAT_EVIDENCE_MAX: Final = 3
"""`evidence_ids` items in the flat answer schema (§P.4 flat schemas)."""
REVIEW_PHASE: Final = "review"

# Tool names of the agent-visible ToolSet (§P.3.7)
T_READ_PAGE: Final = "read_page"
T_GET_TABLE: Final = "get_table"
T_GET_FINDING: Final = "get_finding"
T_CONVERT_UNITS: Final = "convert_units"
T_QUOTE_SPAN: Final = "quote_span"
T_SUBMIT_VERDICT: Final = "submit_verdict"
OUT_OF_ITEM_SCOPE: Final = "OUT_OF_ITEM_SCOPE"
PAGE_OUTSIDE_WINDOW: Final = "PAGE_OUTSIDE_WINDOW"
V2_FAIL: Final = "V2_FAIL"
INCOMPATIBLE_QUANTITY: Final = "INCOMPATIBLE_QUANTITY"
FORMAT_FAILED: Final = "FORMAT_FAILED"

# Roles (§P.2.5)
PROCUREMENT_MANAGER: Final = "procurement_manager"
SECURITY_REVIEWER: Final = "security_reviewer"
PACKAGE_OWNER: Final = "package_owner"

OUTCOME_TYPES: Final = frozenset(
    {
        "source_mismatch",
        "partial_support",
        "polarity_mismatch",
        "equivalence_unsupported",
        "unsupported_assumption",
        "scope_creep",
        "missing_evidence",
        "review_inconclusive",
        "reviewer_disagreement",
        "no_challenge_raised",
    }
)
"""Exactly one of these per (target, check kind) (§P.2.5 uniqueness rule)."""


def subject_ids_for(type_: str, payload: Mapping[str, Any]) -> list[Any]:
    """Ordered subject ids (§P.2.5); outcome-free: no verdict, severity, band or evidence id."""
    family = subject_family_for(type_, payload)
    if family == "review_consistency" and "field_key" in payload:
        return [payload["subject_kind"], payload["subject_ref_id"], payload["field_key"]]
    if family == "review_pairwise" and "question" in payload:
        return [payload["target_subject_key"], payload["question"]]
    if family == "review_memo" and "memo_line_id" in payload:
        return [payload["memo_line_id"]]
    if family == "review_spot_check":
        return [payload["target_subject_key"]]
    return [payload["target_subject_key"], payload["check_kind"]]


def subject_key_for(type_: str, payload: Mapping[str, Any]) -> str:
    sids = cast("Mapping[str, Any]", subject_ids_for(type_, payload))
    return core_ids.subject_key(subject_family_for(type_, payload), sids)


def finding_id_for(type_: str, payload: Mapping[str, Any], evidence_ids: list[str]) -> str:
    sids = cast("Mapping[str, Any]", subject_ids_for(type_, payload))
    return core_ids.finding_id(type_, sids, evidence_ids)
