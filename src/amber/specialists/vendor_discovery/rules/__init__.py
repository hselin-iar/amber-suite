"""Evaluate hard rules in the documented order over verified run facts."""

from dataclasses import dataclass

from amber.core.contract.tasks.vendor_discovery import VdFindingType


@dataclass(frozen=True)
class GateFacts:
    terms_denied: bool = False
    query_rejected: bool = False
    quarantined: bool = False
    snippet_or_memory: bool = False
    invalid_receipt: bool = False
    keep_failed: bool = False
    identity_conflict: bool = False
    lacks_corroboration: bool = False
    inactive: bool = False
    maker_role_unverified: bool = False
    private_individual: bool = False
    adverse_mention: bool = False
    candidate: bool = False
    registry_absence: bool = False
    offline_snapshot: bool = False
    non_neutral: bool = False
    prequal_child: bool = False
    jurisdiction_only: bool = False


@dataclass(frozen=True)
class GateEffect:
    rule_id: str
    finding: VdFindingType | None = None


def check_gates(facts: GateFacts) -> tuple[GateEffect, ...]:
    rules: tuple[tuple[bool, str, VdFindingType | None], ...] = (
        (facts.terms_denied, "A3-H12", "terms_restricted_source"),
        (facts.query_rejected, "A3-H13", None),
        (facts.quarantined, "A3-H6", "source_quarantined"),
        (facts.snippet_or_memory, "A3-H11", None),
        (facts.invalid_receipt, "A3-H16", None),
        (facts.keep_failed, "A3-H10", None),
        (facts.identity_conflict, "A3-H1", "identity_conflict"),
        (
            facts.lacks_corroboration and not facts.identity_conflict,
            "A3-H2",
            "vendor_lead_unranked",
        ),
        (facts.inactive, "A3-H3", "inactive_entity"),
        (facts.maker_role_unverified, "A3-H4", "role_unverified"),
        (facts.private_individual, "A3-H7", "privacy_restricted"),
        (facts.adverse_mention, "A3-H8", "adverse_mention_unverified"),
        (facts.candidate, "A3-H5", "evidence_gap_forwarded"),
        (facts.offline_snapshot, "A3-H9", None),
        (facts.registry_absence, "A3-H14", "registry_coverage_note"),
        (facts.prequal_child, "A3-H17", None),
        (facts.jurisdiction_only, "A3-H18", None),
        (facts.non_neutral, "A3-H15", None),
    )
    return tuple(GateEffect(rule, finding) for active, rule, finding in rules if active)
