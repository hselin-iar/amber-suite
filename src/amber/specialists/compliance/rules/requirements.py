from amber.specialists.compliance.domain.brackets import find
from amber.specialists.compliance.models import (
    FindingDraft,
    OpenItemDraft,
    RequirementRecord,
    RuleEffect,
)
from amber.specialists.compliance.rules.ids import SC_15, SC_19


def apply_sc19(
    requirements: list[RequirementRecord], evidence_quotes: dict[str, str]
) -> RuleEffect:
    findings: list[FindingDraft] = []
    for requirement in requirements:
        quote = evidence_quotes.get(requirement.draft.span_evidence_id)
        if quote is None:
            continue
        hits = find(quote)
        if not hits:
            continue
        cause = "blank" if any(hit.kind == "blank" for hit in hits) else "bracket_option"
        findings.append(
            FindingDraft(
                type="requirement_ambiguous",
                payload={
                    "requirement_id": requirement.requirement_id,
                    "parameter": requirement.draft.parameter,
                    "cause": cause,
                    "rule_id": SC_19,
                    "rfi_finding_id": None,
                },
                severity="review",
                evidence_ids=[requirement.draft.span_evidence_id],
                statement_template_id="requirement_ambiguous",
            )
        )
    return RuleEffect(rule_id=SC_19, finding_drafts=findings)


def apply_sc15(
    requirement_set_id: str,
    must_check_parameters: list[str],
    requirements: list[RequirementRecord],
) -> RuleEffect:
    del requirement_set_id
    present = {
        requirement.draft.parameter
        for requirement in requirements
        if requirement.status == "active"
    }
    findings = [
        FindingDraft(
            type="requirement_ambiguous",
            payload={
                "requirement_id": None,
                "parameter": parameter,
                "cause": "must_check_absent",
                "rule_id": SC_15,
                "rfi_finding_id": None,
            },
            severity="review",
            evidence_ids=[],
            statement_template_id="requirement_ambiguous",
        )
        for parameter in must_check_parameters
        if parameter not in present
    ]
    return RuleEffect(rule_id=SC_15, finding_drafts=findings)


def apply_sc18(unchecked_requirement_ids: set[str], *, budget_exhausted: bool) -> RuleEffect:
    if not budget_exhausted and not unchecked_requirement_ids:
        return RuleEffect(rule_id="SC-18")
    open_items = [
        OpenItemDraft(
            reason_code="REQUIREMENT_UNCHECKED",
            needed=requirement_id,
            from_role="system",
            question="Complete the compliance check for this requirement.",
            answer_schema={"requirement_id": "string"},
            blocking=True,
            finding_ids=[],
            owner_role="submittal_reviewer",
        )
        for requirement_id in sorted(unchecked_requirement_ids)
    ]
    return RuleEffect(
        rule_id="SC-18",
        open_items=open_items,
        status_floor="partial",
    )
