import pytest

from amber.specialists.lead_time.domain.provenance import derive_origin, request_origin
from amber.specialists.lead_time.rules import (
    RULE_IDS,
    Rule,
    RuleFacts,
    build_rule_pack,
    evaluate_rules,
)
from amber.specialists.lead_time.rules.vocabulary import lint_commitment_words, scan_task_keys

EXPECTED_IDS = (
    "LT-20",
    "LT-ORIGIN",
    "A2-H5",
    "A2-H8",
    "LT-13",
    "A2-H1",
    "A2-H3",
    "A2-H7",
    "A2-H6",
    "A2-C3",
    "LT-19",
    "LT-01",
    "LT-17",
    "LT-18",
    "LT-06",
    "LT-11",
    "LT-02",
    "A2-C6",
    "LT-03",
    "LT-16",
    "A2-C1",
    "A2-H2",
    "LT-15",
    "LT-07",
    "LT-12",
    "LT-04",
    "LT-05",
    "LT-08",
    "LT-09",
    "A2-H4",
    "LT-10",
    "A2-C5",
    "A2-C2",
    "A2-C4",
    "LT-14",
)


def test_rule_ids_are_evaluated_in_doc_order() -> None:
    assert RULE_IDS == EXPECTED_IDS
    outcomes = evaluate_rules(RuleFacts())
    assert tuple(o.rule_id for o in outcomes if o.rule_id in RULE_IDS) == EXPECTED_IDS
    assert all(o.action == "pass" for o in outcomes)


@pytest.mark.parametrize("rule", build_rule_pack(), ids=lambda rule: rule.rule_id)
def test_rule_passes_and_fires(rule: Rule) -> None:
    enabled = RuleFacts.model_validate({rule.trigger: True})
    assert rule.apply(RuleFacts()).action == "pass"
    fired = rule.apply(enabled)
    assert fired.action != "pass"
    assert fired.message
    assert fired.to_check_run().check_id == rule.rule_id


def test_vocabulary_lint_commitment_words() -> None:
    words = ("guaranteed", "approved")
    assert lint_commitment_words("GUARANTEED by Friday", words) == ("guaranteed",)
    assert lint_commitment_words("unapproved evidence", words) == ()
    assert scan_task_keys(
        {"items": [{"guaranteed_delivery": False, "text": "approved"}]}, words
    ) == ("/items/0/guaranteed_delivery",)


def test_rule_contextual_outcomes() -> None:
    outcomes = {
        entry.rule_id: entry
        for entry in evaluate_rules(
            RuleFacts(
                no_snapshot_id=True,
                commitment_output=True,
                equipment_unclassified=True,
                can_resolve_product=False,
            )
        )
    }
    assert outcomes["A2-H8"].error_code == "OFFLINE_NO_SNAPSHOT"
    assert outcomes["A2-H5"].action == "restrict"
    assert outcomes["A2-H3"].handoff is None


def test_lt_20_rejects_same_run() -> None:
    caller = "specialist:schedule_delivery_risk"
    assert request_origin(caller, "request-1") == "schedule_risk_same_run"
    assert request_origin(caller, "request-1/child", follow_up_marker="/child") == (
        "schedule_risk_follow_up"
    )
    facts = RuleFacts(
        same_run_schedule_risk=request_origin(caller, "request-1") == "schedule_risk_same_run"
    )
    assert evaluate_rules(facts)[0].error_code == "CYCLE_REJECTED"
    assert derive_origin("US", "us") == "domestic"
    assert derive_origin("CA", "US") == "import"
    assert derive_origin(None, "US") is None
