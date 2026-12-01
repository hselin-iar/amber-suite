"""Evaluate the run-level restrictions on already observed facts."""

from dataclasses import dataclass

from amber.core.contract.tasks.product_discovery import Reason

from . import RuleEffect


@dataclass(frozen=True)
class PolicyFacts:
    evaluate_online: bool = False
    offline_scope_missing: bool = False
    query_denied: bool = False
    terms_restricted: bool = False
    needs_manual_datasheet: bool = False
    injection: bool = False
    modal_mismatch: bool = False
    requirement_unmapped: bool = False
    profile_parameter_unstated: bool = False
    specified_product_missing: bool = False
    safety_critical: bool = False
    stale_document: bool = False
    completeness_undershoots: bool = False
    delivery_shorter: bool = False
    candidate_unchecked: bool = False
    compliance_required_without_set: bool = False
    reason: Reason | None = None
    depth_exceeded: bool = False
    released_count: int = 0
    budget_exhausted: bool = False


def policy_effects(facts: PolicyFacts) -> tuple[RuleEffect, ...]:
    ordered = (
        (facts.evaluate_online, RuleEffect("PD-S5", blocking=True)),
        (facts.offline_scope_missing, RuleEffect("A1-H9")),
        (facts.query_denied, RuleEffect("PD-S1")),
        (facts.terms_restricted, RuleEffect("PD-S2", "human_lookup_required")),
        (facts.needs_manual_datasheet, RuleEffect("PD-S6", "human_lookup_required")),
        (facts.injection, RuleEffect("A1-H8", "injection_quarantined")),
        (facts.modal_mismatch, RuleEffect("PD-R1")),
        (facts.requirement_unmapped, RuleEffect("PD-R2", "requirement_ambiguous")),
        (facts.profile_parameter_unstated, RuleEffect("PD-P1")),
        (facts.specified_product_missing, RuleEffect("A1-H2", "specified_product_identity")),
        (facts.modal_mismatch, RuleEffect("A1-H3", "requirement_ambiguous", True)),
        (facts.safety_critical, RuleEffect("A1-H7", "consequential_item", True)),
        (facts.stale_document, RuleEffect("A1-C2", "stale_maker_document")),
        (facts.completeness_undershoots, RuleEffect("A1-C3")),
        (facts.delivery_shorter, RuleEffect("A1-C4", "delivery_claim_flag")),
        (facts.candidate_unchecked, RuleEffect("PD-H1")),
        (facts.compliance_required_without_set, RuleEffect("PD-H2")),
        (facts.reason == "SCHEDULE_MITIGATION", RuleEffect("PD-H3")),
        (facts.depth_exceeded, RuleEffect("PD-F1")),
        (
            facts.budget_exhausted and not facts.released_count,
            RuleEffect("PD-S3", "no_candidates_found"),
        ),
        (facts.budget_exhausted and facts.released_count > 0, RuleEffect("PD-B1")),
    )
    return tuple(effect for triggered, effect in ordered if triggered)
