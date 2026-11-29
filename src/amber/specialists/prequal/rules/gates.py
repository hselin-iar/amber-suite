"""Evidence and policy gate effects, independent of the specialist runtime."""

from dataclasses import dataclass
from decimal import Decimal

from amber.core.contract import StrictModel
from amber.core.contract.tasks.prequal import CriterionStatus, NotAssessedReason


class GateFacts(StrictModel):
    verified_authority_expiry: bool = False
    missing_document: bool = False
    equal_rank_conflict: bool = False
    no_history: bool = False
    borderline: bool = False
    adverse: bool = False
    stated: Decimal | None = None
    recomputed: Decimal | None = None
    tolerance: Decimal | None = None
    unverified: bool = False
    injection: bool = False
    unsupported_claim: bool = False
    criteria_frozen: bool = True
    criteria_hash_matches: bool = True
    action_requested: bool = False
    requires_second_approver: bool = False
    active_exclusion: bool = False
    exact_identifier: bool = False
    name_score: Decimal | None = None
    name_possible: Decimal | None = None
    expires_before_milestone: bool = False
    registry_unavailable: NotAssessedReason | None = None
    coverage_term_issue: bool = False
    wrong_entity: bool = False
    info_only: bool = False
    restricted_mode: bool = False
    pages_failed: int = 0
    pages_total: int = 0
    failure_threshold: Decimal | None = None


@dataclass(frozen=True)
class GateEffect:
    rule_id: str
    status: CriterionStatus | None = None
    hard: bool = False
    finding_type: str | None = None
    open_item_code: str | None = None
    error_code: str | None = None
    not_assessed_reason: NotAssessedReason | None = None


def _above_tolerance(facts: GateFacts) -> bool:
    return (
        facts.stated is not None
        and facts.recomputed is not None
        and facts.tolerance is not None
        and abs(facts.stated - facts.recomputed) > facts.tolerance
    )


def _restricted(facts: GateFacts) -> bool:
    return facts.restricted_mode or (
        facts.failure_threshold is not None
        and facts.pages_total > 0
        and Decimal(facts.pages_failed) / facts.pages_total >= facts.failure_threshold
    )


def check_gates(facts: GateFacts) -> tuple[GateEffect, ...]:
    status = CriterionStatus
    name_hit = (
        facts.active_exclusion
        and not facts.exact_identifier
        and facts.name_possible is not None
        and facts.name_score is not None
        and facts.name_score >= facts.name_possible
    )
    effects = (
        (facts.verified_authority_expiry, GateEffect("PQ-1", status.not_met, hard=True)),
        (
            facts.missing_document,
            GateEffect(
                "PQ-2",
                status.unknown,
                finding_type="document_missing",
                open_item_code="DOCUMENT_MISSING",
            ),
        ),
        (
            facts.equal_rank_conflict,
            GateEffect(
                "PQ-3",
                status.conflicting,
                finding_type="value_conflict",
                open_item_code="VALUE_CONFLICT",
            ),
        ),
        (facts.no_history, GateEffect("PQ-4", status.unknown, open_item_code="DOCUMENT_MISSING")),
        (facts.borderline, GateEffect("PQ-5", status.flagged)),
        (facts.adverse, GateEffect("PQ-6", status.flagged, finding_type="adverse_item")),
        (
            _above_tolerance(facts),
            GateEffect("PQ-7", status.flagged, finding_type="stated_vs_recomputed"),
        ),
        (
            facts.unverified,
            GateEffect(
                "PQ-8",
                status.unverified,
                finding_type="extraction_unverified",
                open_item_code="VALUE_UNVERIFIED",
            ),
        ),
        (
            facts.injection,
            GateEffect(
                "PQ-9",
                finding_type="injection_text_found",
                error_code="INJECTION_SUSPECTED",
            ),
        ),
        (facts.unsupported_claim, GateEffect("PQ-10", error_code="VERIFIER_FAILED")),
        (
            not facts.criteria_frozen or not facts.criteria_hash_matches,
            GateEffect(
                "PQ-11",
                error_code="POLICY_BLOCKED",
            ),
        ),
        (
            facts.action_requested or facts.requires_second_approver,
            GateEffect(
                "PQ-12",
                open_item_code="POLICY_DECISION_NEEDED" if facts.requires_second_approver else None,
                error_code="POLICY_BLOCKED" if facts.action_requested else None,
            ),
        ),
        (
            facts.active_exclusion and facts.exact_identifier,
            GateEffect(
                "PQ-13",
                status.not_met,
                hard=True,
                finding_type="registry_exclusion_hit",
            ),
        ),
        (
            name_hit,
            GateEffect(
                "PQ-14",
                status.flagged,
                finding_type="registry_possible_match",
                open_item_code="POSSIBLE_MATCH",
            ),
        ),
        (
            facts.expires_before_milestone,
            GateEffect(
                "PQ-15",
                finding_type="expiry_before_milestone",
                open_item_code="EXPIRY_BEFORE_MILESTONE",
            ),
        ),
        (
            facts.registry_unavailable is not None,
            GateEffect(
                "PQ-16",
                status.not_assessed,
                finding_type="not_assessed",
                open_item_code="HUMAN_LOOKUP_REQUIRED",
                not_assessed_reason=facts.registry_unavailable,
            ),
        ),
        (
            facts.coverage_term_issue,
            GateEffect(
                "PQ-17",
                finding_type="coverage_term_issue",
                open_item_code="COVERAGE_TERM",
            ),
        ),
        (facts.wrong_entity, GateEffect("PQ-18", finding_type="value_conflict")),
        (
            facts.info_only,
            GateEffect(
                "PQ-19",
                finding_type="criterion_restricted",
                open_item_code="POLICY_DECISION_NEEDED",
            ),
        ),
        (
            _restricted(facts),
            GateEffect(
                "PQ-20",
                status.not_assessed,
                finding_type="not_assessed",
                not_assessed_reason=NotAssessedReason.restricted_mode,
            ),
        ),
    )
    return tuple(effect for enabled, effect in effects if enabled)
