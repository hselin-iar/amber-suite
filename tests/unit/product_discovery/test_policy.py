from amber.specialists.product_discovery.rules.policy import PolicyFacts, policy_effects


def test_offline_and_terms_rules_leave_lookup_evidence() -> None:
    effects = policy_effects(PolicyFacts(offline_scope_missing=True, terms_restricted=True))
    assert [effect.id for effect in effects] == ["A1-H9", "PD-S2"]
    assert effects[1].finding_type == "human_lookup_required"
    assert not effects[1].blocking


def test_budget_only_abstains_when_there_is_no_released_candidate() -> None:
    assert [effect.id for effect in policy_effects(PolicyFacts(budget_exhausted=True))] == ["PD-S3"]
    assert [
        effect.id for effect in policy_effects(PolicyFacts(budget_exhausted=True, released_count=1))
    ] == ["PD-B1"]
