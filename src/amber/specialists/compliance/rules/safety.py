from typing import Any

from amber.specialists.compliance.models import FindingDraft, RuleEffect
from amber.specialists.compliance.rules.ids import SC_9


def apply_sc9(verdicts: list[dict[str, Any]], safety_categories: dict[str, str]) -> RuleEffect:
    findings: list[FindingDraft] = []
    for verdict in verdicts:
        if not verdict.get("safety_class"):
            continue
        parameter = verdict["parameter"]
        category = safety_categories.get(parameter)
        if category is None:
            raise ValueError(f"no safety category configured for {parameter!r}")
        findings.append(
            FindingDraft(
                type="routed_to_design_professional",
                payload={
                    "requirement_id": verdict["requirement_id"],
                    "verdict_finding_id": verdict["finding_id"],
                    "category": category,
                    "reviewer_role": "design_professional",
                },
                severity="blocking",
                evidence_ids=verdict.get("evidence_ids", []),
                statement_template_id="routed_to_design_professional",
            )
        )
    return RuleEffect(rule_id=SC_9, finding_drafts=findings)
