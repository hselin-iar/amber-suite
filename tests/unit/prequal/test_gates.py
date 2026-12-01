from decimal import Decimal

import pytest

from amber.core.contract.tasks.prequal import CriterionStatus
from amber.specialists.prequal.rules.gates import GateFacts, check_gates


@pytest.mark.parametrize(
    ("rule_id", "fields", "status"),
    [
        ("PQ-1", {"verified_authority_expiry": True}, "not_met"),
        ("PQ-2", {"missing_document": True}, "unknown"),
        ("PQ-3", {"equal_rank_conflict": True}, "conflicting"),
        ("PQ-4", {"no_history": True}, "unknown"),
        ("PQ-5", {"borderline": True}, "flagged"),
        ("PQ-6", {"adverse": True}, "flagged"),
        ("PQ-7", {"stated": "10.5", "recomputed": "10", "tolerance": "0.1"}, "flagged"),
        ("PQ-8", {"unverified": True}, "unverified"),
        ("PQ-9", {"injection": True}, None),
        ("PQ-10", {"unsupported_claim": True}, None),
        ("PQ-11", {"criteria_frozen": False}, None),
        ("PQ-12", {"action_requested": True}, None),
        ("PQ-13", {"active_exclusion": True, "exact_identifier": True}, "not_met"),
        (
            "PQ-14",
            {"active_exclusion": True, "name_score": "0.92", "name_possible": "0.8"},
            "flagged",
        ),
        ("PQ-15", {"expires_before_milestone": True}, None),
        ("PQ-16", {"registry_unavailable": "snapshot_stale"}, "not_assessed"),
        ("PQ-17", {"coverage_term_issue": True}, None),
        ("PQ-18", {"wrong_entity": True}, None),
        ("PQ-19", {"info_only": True}, None),
        (
            "PQ-20",
            {"pages_failed": 1, "pages_total": 2, "failure_threshold": "0.5"},
            "not_assessed",
        ),
    ],
)
def test_gates(rule_id: str, fields: dict[str, object], status: str | None) -> None:
    effects = check_gates(GateFacts.model_validate(fields))
    effect = next(entry for entry in effects if entry.rule_id == rule_id)
    assert effect.status == status
    if effect.status == CriterionStatus.not_met:
        assert effect.hard


def test_unset_policy_thresholds_do_not_fire_numeric_gates() -> None:
    facts = GateFacts(stated=Decimal(20), recomputed=Decimal(10), pages_failed=4, pages_total=4)
    assert check_gates(facts) == ()
