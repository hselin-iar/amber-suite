"""Shared registries (DOC3-overall §3.13 L-3; DOC2-overall §2.5, §2.13, §2.15 B). LOCKED.

Exactly the §2.13 lists plus the §2.15 B additions; extend only by change request. Each member's
docstring cites the CR or section that added it.

Edge cases (§3.2): an unknown registry value in an *input* (StrictModel) is rejected. In an
*output* (OpenModel) the field type is `Tolerant<Registry>`: the value maps to "other" and the
enclosing Envelope gets a `checks_run` warning (see `envelope.Envelope`).
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from enum import StrEnum
from typing import Annotated, Any, Final, Literal

from pydantic import BeforeValidator, StringConstraints

__all__ = [
    "HANDOFF_REASON_PATTERN",
    "OTHER",
    "DataClass",
    "DecisionKind",
    "ErrorCode",
    "EvidenceSide",
    "EvidenceTier",
    "HandoffReasonCode",
    "OpenItemReason",
    "RoleAlias",
    "TolerantDataClass",
    "TolerantDecisionKind",
    "TolerantErrorCode",
    "TolerantEvidenceSide",
    "TolerantEvidenceTier",
    "TolerantOpenItemReason",
    "collect_unknown_enums",
    "tolerant",
]


class EvidenceSide(StrEnum):
    """`evidence.side` (§2.13).

    CR-bid_leveling-04, compliance-03, reviewer-02, private_deployment-02 (merged).
    """

    REQUIREMENT = "requirement"
    """CR-compliance-03 (§2.13 merged side/tier registry)."""
    CLAIM = "claim"
    """CR-compliance-03 (§2.13 merged side/tier registry)."""
    BASELINE = "baseline"
    """CR-bid_leveling-04 (§2.13 merged side/tier registry)."""
    BID = "bid"
    """CR-bid_leveling-04 (§2.13 merged side/tier registry)."""
    OWNER_ESTIMATE = "owner_estimate"
    """CR-bid_leveling-04 (§2.13 merged side/tier registry)."""
    INDEX_SNAPSHOT = "index_snapshot"
    """CR-bid_leveling-04 (§2.13 merged side/tier registry)."""
    SCHEDULE = "schedule"
    """CR-bid_leveling-04 (§2.13 merged side/tier registry)."""
    QUOTE = "quote"
    """CR-bid_leveling-04 (§2.13 merged side/tier registry)."""
    REGISTRY = "registry"
    """CR-compliance-03 (§2.13 merged side/tier registry)."""
    WEB = "web"
    """CR-compliance-03 (§2.13 merged side/tier registry)."""
    REVIEWER = "reviewer"
    """CR-reviewer-02 (§2.13 merged side/tier registry)."""
    COMPUTED = "computed"
    """CR-private_deployment-02 (§2.13 merged side/tier registry)."""
    HUMAN = "human"
    """CR-reviewer-02 (§2.13 merged side/tier registry)."""


class EvidenceTier(StrEnum):
    """`evidence.tier` (§2.13).

    CR-bid_leveling-04, compliance-03, reviewer-02, private_deployment-02 (merged).
    """

    DOCUMENT_TEXT = "document_text"
    """CR-compliance-03 (§2.13)."""
    DOCUMENT_TABLE = "document_table"
    """CR-compliance-03 (§2.13)."""
    DOCUMENT_OCR = "document_ocr"
    """CR-compliance-03 (§2.13)."""
    DOCUMENT_VLM = "document_vlm"
    """CR-compliance-03 (§2.13)."""
    CERTIFICATE = "certificate"
    """CR-compliance-03 (§2.13)."""
    TEST_REPORT = "test_report"
    """CR-compliance-03 (§2.13)."""
    REGISTRY = "registry"
    """CR-compliance-03 (§2.13)."""
    MANUFACTURER_WEB = "manufacturer_web"
    """CR-compliance-03 (§2.13)."""
    DISTRIBUTOR_WEB = "distributor_web"
    """CR-compliance-03 (§2.13)."""
    CLAIM_ONLY = "claim_only"
    """CR-bid_leveling-04 (§2.13)."""
    COMPUTED = "computed"
    """CR-reviewer-02 (§2.13)."""
    HUMAN = "human"
    """CR-reviewer-02 (§2.13)."""
    SYSTEM_LOG = "system_log"
    """CR-private_deployment-02 (§2.13); verified via CR-DOC3-private_deployment-01."""
    SYSTEM_CONFIG = "system_config"
    """CR-private_deployment-02 (§2.13); verified via CR-DOC3-private_deployment-01."""
    HOST_CAPTURE = "host_capture"
    """CR-private_deployment-02 (§2.13); verified via CR-DOC3-private_deployment-01."""


class OpenItemReason(StrEnum):
    """`open_item.reason_code` (§2.13 union; §2.15 B additions)."""

    PLUG_BASIS_NEEDED = "PLUG_BASIS_NEEDED"
    """CR-bid_leveling-02 (§2.13 merged registry)."""
    ADDENDA_UNRECONCILED = "ADDENDA_UNRECONCILED"
    """CR-bid_leveling-02 (§2.13 merged registry)."""
    ARITHMETIC_CONFLICT = "ARITHMETIC_CONFLICT"
    """CR-bid_leveling-02 (§2.13 merged registry)."""
    COMPLIANCE_PENDING = "COMPLIANCE_PENDING"
    """CR-bid_leveling-02 (§2.13 merged registry)."""
    VALIDITY_EXPIRED = "VALIDITY_EXPIRED"
    """CR-bid_leveling-02 (§2.13 merged registry)."""
    EXPOSURE_UNQUANTIFIED = "EXPOSURE_UNQUANTIFIED"
    """CR-bid_leveling-02 (§2.13 merged registry)."""
    ALL_SILENT_LINE = "ALL_SILENT_LINE"
    """CR-bid_leveling-02 (§2.13 merged registry)."""
    TCS_NOT_SUPPLIED = "TCS_NOT_SUPPLIED"
    """CR-bid_leveling-02 (§2.13 merged registry)."""
    DOCUMENT_MISSING = "DOCUMENT_MISSING"
    """CR-prequal-04 (§2.13 merged registry)."""
    DOCUMENT_STALE = "DOCUMENT_STALE"
    """CR-prequal-04 (§2.13 merged registry)."""
    VALUE_CONFLICT = "VALUE_CONFLICT"
    """CR-prequal-04 (§2.13 merged registry)."""
    POSSIBLE_MATCH = "POSSIBLE_MATCH"
    """CR-prequal-04 (§2.13 merged registry)."""
    EXPIRY_BEFORE_MILESTONE = "EXPIRY_BEFORE_MILESTONE"
    """CR-prequal-04 (§2.13 merged registry)."""
    COVERAGE_TERM = "COVERAGE_TERM"
    """CR-prequal-04 (§2.13 merged registry)."""
    REVIEW_CHALLENGE = "REVIEW_CHALLENGE"
    """CR-reviewer-02 (§2.13 merged registry)."""
    LINK_UNCONFIRMED = "LINK_UNCONFIRMED"
    """CR-reviewer-02 (§2.13 merged registry)."""
    EXPERT_ESTIMATE_NEEDED = "EXPERT_ESTIMATE_NEEDED"
    """CR-reviewer-02 (§2.13 merged registry)."""
    MILESTONE_PAIR_NEEDED = "MILESTONE_PAIR_NEEDED"
    """CR-reviewer-02 (§2.13 merged registry)."""
    SUBSTITUTION_CLAUSE = "SUBSTITUTION_CLAUSE"
    """CR-reviewer-02 (§2.13 merged registry)."""
    HUMAN_LOOKUP_REQUIRED = "HUMAN_LOOKUP_REQUIRED"
    """CR-reviewer-02 (§2.13 merged registry)."""
    EVIDENCE_INSUFFICIENT = "EVIDENCE_INSUFFICIENT"
    """CR-reviewer-02 (§2.13 merged registry)."""
    MATERIAL_DEVIATION_RULING = "MATERIAL_DEVIATION_RULING"
    """BL-07 (§2.15 B)."""
    DEVIATION_UNDISCLOSED = "DEVIATION_UNDISCLOSED"
    """CO-04 (§2.15 B)."""
    REQUIREMENT_AMBIGUOUS = "REQUIREMENT_AMBIGUOUS"
    """CO-04, PD-04 (§2.15 B)."""
    CONDITION_MISMATCH = "CONDITION_MISMATCH"
    """CO-04 (§2.15 B)."""
    VALUE_UNVERIFIED = "VALUE_UNVERIFIED"
    """CO-04 (§2.15 B)."""
    REQUIREMENT_UNCHECKED = "REQUIREMENT_UNCHECKED"
    """CO-04 (§2.15 B)."""
    SCHEDULE_FIX_REQUIRED = "SCHEDULE_FIX_REQUIRED"
    """SR-05 (§2.15 B)."""
    MITIGATION_DECISION_NEEDED = "MITIGATION_DECISION_NEEDED"
    """SR-05 (§2.15 B)."""
    POLICY_DECISION_NEEDED = "POLICY_DECISION_NEEDED"
    """CR-private_deployment-05 (§2.15 B)."""


HANDOFF_REASON_PATTERN: Final = r"^[A-Z]{2,3}-HO-\d+$|^REVIEW_REQUESTED$"
"""`handoff_request.reason_code`: specialist-prefixed codes (e.g. PD-HO-1) or REVIEW_REQUESTED
(§2.13; L-3)."""

HandoffReasonCode = Annotated[str, StringConstraints(pattern=HANDOFF_REASON_PATTERN)]


class DecisionKind(StrEnum):
    """`HumanDecision.kind` (§2.13; CR-lead_time-03). Payload models: `decisions.py`."""

    AWARD_NOTE = "award_note"
    """CR-lead_time-03 (§2.13 decision kinds registry)."""
    OPEN_ITEM_ANSWER = "open_item_answer"
    """CR-lead_time-03 (§2.13 decision kinds registry)."""
    CLARIFICATION_SENT = "clarification_sent"
    """CR-lead_time-03 (§2.13 decision kinds registry)."""
    EXPERT_LEAD_TIME_ESTIMATE = "expert_lead_time_estimate"
    """CR-lead_time-03 (§2.13); payload {p10/p50/p90_weeks, class_key, milestone_pair,
    rationale}, owned by lead_time."""
    MILESTONE_PAIR = "milestone_pair"
    """CR-lead_time-03 (§2.13 decision kinds registry)."""
    QUOTE_SCENARIO_CHOICE = "quote_scenario_choice"
    """CR-lead_time-03 (§2.13 decision kinds registry)."""
    LINK_CONFIRMATION = "link_confirmation"
    """CR-lead_time-03 (§2.13); payload LinkConfirmationDecision (CR-DOC3-schedule_risk-04)."""
    IDENTITY_CONFIRMATION = "identity_confirmation"
    """CR-lead_time-03 (§2.13); payload IdentityConfirmationDecision
    (CR-DOC3-vendor_discovery-03)."""
    DISPUTE_RESOLUTION = "dispute_resolution"
    """CR-reviewer-03 (§2.13 decision kinds registry)."""
    POLICY_CHANGE = "policy_change"
    """§2.13, human-approved only; payload PolicyChangePayload (CR-DOC3-private_deployment-03)."""


class ErrorCode(StrEnum):
    """`error.code` (DOC2-overall §2.5 registry + v1.1 + v1.3)."""

    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    """DOC2-overall §2.5 error registry."""
    AMBIGUOUS_ITEM = "AMBIGUOUS_ITEM"
    """DOC2-overall §2.5 error registry."""
    SUBSTITUTION_NOT_PERMITTED = "SUBSTITUTION_NOT_PERMITTED"
    """DOC2-overall §2.5 error registry."""
    STALE_INPUT = "STALE_INPUT"
    """DOC2-overall §2.5 error registry."""
    SOURCE_UNAVAILABLE = "SOURCE_UNAVAILABLE"
    """DOC2-overall §2.5 error registry."""
    OFFLINE_NO_SNAPSHOT = "OFFLINE_NO_SNAPSHOT"
    """DOC2-overall §2.5 error registry."""
    MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
    """DOC2-overall §2.5 error registry."""
    INJECTION_SUSPECTED = "INJECTION_SUSPECTED"
    """DOC2-overall §2.5 error registry."""
    POLICY_BLOCKED = "POLICY_BLOCKED"
    """DOC2-overall §2.5 error registry."""
    EGRESS_DENIED = "EGRESS_DENIED"
    """DOC2-overall §2.5 error registry."""
    SCHEMA_INVALID = "SCHEMA_INVALID"
    """DOC2-overall §2.5 error registry."""
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
    """DOC2-overall §2.5 error registry."""
    VERIFIER_FAILED = "VERIFIER_FAILED"
    """DOC2-overall §2.5 error registry."""
    SCOPE_VIOLATION = "SCOPE_VIOLATION"
    """DOC2-overall §2.5 error registry."""
    CYCLE_REJECTED = "CYCLE_REJECTED"
    """DOC2-overall §2.5 error registry."""
    SCHEDULE_PARSE_FAILED = "SCHEDULE_PARSE_FAILED"
    """CR-schedule_risk-01 (v1.1, §2.13)."""
    AUDIT_UNAVAILABLE = "AUDIT_UNAVAILABLE"
    """CR-private_deployment-01 (v1.1, §2.13)."""
    TERMS_RESTRICTED = "TERMS_RESTRICTED"
    """CR-vendor_discovery-03 (v1.1, §2.13); per-source, non-blocking."""
    OPERATOR_CANCELLED = "OPERATOR_CANCELLED"
    """CR-overall-01 (v1.3, §2.15 B)."""
    OPERATOR_DENIED = "OPERATOR_DENIED"
    """CR-overall-01 (v1.3, §2.15 B)."""


class RoleAlias(StrEnum):
    """Model role aliases (§2.13 model providers; §2.15 B)."""

    SMALL = "small"
    """§2.13 model providers (v1.1)."""
    MID = "mid"
    """§2.13 model providers (v1.1)."""
    STRONG = "strong"
    """§2.13 model providers (v1.1)."""
    REVIEWER = "reviewer"
    """§2.13 model providers (v1.1); SHOULD map to a different family than strong."""
    VLM = "vlm"
    """§2.13 model providers (v1.1)."""
    CHECKER = "checker"
    """CR-reviewer_challenger-05 (§2.15 B): CPU grounded-claim checker."""


class DataClass(StrEnum):
    """`TraceBlob.data_class` and `Evidence.data_class` (§2.15 A; CR-bid_leveling-05)."""

    PUBLIC = "public"
    """CR-bid_leveling-05 (§2.15 A)."""
    INTERNAL = "internal"
    """CR-bid_leveling-05 (§2.15 A)."""
    PRICE = "price"
    """CR-bid_leveling-05 (§2.15 A); served only with access.price_view
    (CR-DOC3-bid_leveling-01)."""
    VENDOR_CONFIDENTIAL = "vendor_confidential"
    """CR-bid_leveling-05 (§2.15 A); served only within its scope."""
    SYSTEM = "system"
    """CR-bid_leveling-05 (§2.15 A)."""


# --- Tolerant reads for output models (§3.2 edge cases) ---------------------------------------

OTHER: Final = "other"
"""What an unknown registry value in an output maps to."""

_UNKNOWN: ContextVar[list[tuple[str, str]] | None] = ContextVar("amber_unknown_enums", default=None)


@contextmanager
def collect_unknown_enums() -> Generator[list[tuple[str, str]]]:
    """Collect (registry name, raw value) for every unknown value mapped to "other" inside."""
    sink: list[tuple[str, str]] = []
    token = _UNKNOWN.set(sink)
    try:
        yield sink
    finally:
        _UNKNOWN.reset(token)


def tolerant(enum_cls: type[StrEnum]) -> BeforeValidator:
    """Map a value outside `enum_cls` to "other" and record it for the enclosing Envelope."""
    known = {member.value for member in enum_cls}

    def _map(value: Any) -> Any:
        if isinstance(value, enum_cls) or value in known or value == OTHER:
            return value
        sink = _UNKNOWN.get()
        if sink is not None:
            sink.append((enum_cls.__name__, str(value)))
        return OTHER

    return BeforeValidator(_map)


TolerantEvidenceSide = Annotated[EvidenceSide | Literal["other"], tolerant(EvidenceSide)]
TolerantEvidenceTier = Annotated[EvidenceTier | Literal["other"], tolerant(EvidenceTier)]
TolerantOpenItemReason = Annotated[OpenItemReason | Literal["other"], tolerant(OpenItemReason)]
TolerantErrorCode = Annotated[ErrorCode | Literal["other"], tolerant(ErrorCode)]
TolerantDataClass = Annotated[DataClass | Literal["other"], tolerant(DataClass)]
TolerantDecisionKind = Annotated[DecisionKind | Literal["other"], tolerant(DecisionKind)]
