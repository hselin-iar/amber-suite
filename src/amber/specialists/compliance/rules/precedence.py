from amber.specialists.compliance.domain.precedence import conflicts
from amber.specialists.compliance.models import FindingDraft, RequirementRecord, RuleEffect
from amber.specialists.compliance.rules.ids import SC_3


def apply_sc3_requirements(requirements: list[RequirementRecord]) -> RuleEffect:
    findings = []
    for group in conflicts(requirements):
        requirement_ids = sorted(record.requirement_id for record in group)
        findings.append(
            FindingDraft(
                type="requirement_conflict",
                payload={
                    "requirement_ids": requirement_ids,
                    "parameter": group[0].draft.parameter,
                    "source_kinds": [record.draft.source_kind for record in group],
                    "values": [record.draft.value for record in group],
                    "safety_class": any(record.safety_class for record in group),
                    "precedence_rule": None,
                    "rfi_finding_id": None,
                },
                severity="blocking" if any(record.safety_class for record in group) else "review",
                evidence_ids=[
                    record.draft.span_evidence_id for record in group
                ],
                statement_template_id="requirement_conflict",
            )
        )
    return RuleEffect(rule_id=SC_3, finding_drafts=findings)
