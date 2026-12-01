from amber.core.contract.tasks.compliance import Condition, Verdict
from amber.specialists.compliance.models import CheckRun, RuleEffect
from amber.specialists.compliance.rules.ids import SC_11


def condition_mismatch(
    required: Condition, offered: Condition, required_keys: list[str]
) -> list[str]:
    mismatches: list[str] = []
    for key in required_keys:
        optional = key.endswith("?")
        field = key.removesuffix("?")
        offered_value = getattr(offered, field)
        if offered_value is None:
            if not optional:
                mismatches.append(field)
            continue
        if getattr(required, field) != offered_value:
            mismatches.append(field)
    return mismatches


def apply_sc11(
    required: Condition,
    offered: Condition,
    required_keys: list[str],
    pair_key: str,
    current_verdict: Verdict,
) -> RuleEffect:
    mismatches = condition_mismatch(required, offered, required_keys)
    overrides: dict[str, Verdict] = (
        {pair_key: "cannot_assess"}
        if mismatches and current_verdict not in ("cannot_assess", "missing_evidence")
        else {}
    )
    return RuleEffect(
        rule_id=SC_11,
        verdict_overrides=overrides,
        checks=[
            CheckRun(
                check_id=SC_11,
                result="fail" if mismatches else "pass",
                location=",".join(mismatches) if mismatches else None,
                message="Condition mismatch" if mismatches else "Conditions match",
            )
        ],
    )
