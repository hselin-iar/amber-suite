from amber.specialists.compliance.domain.allowlist import StandardEntry, standard
from amber.specialists.compliance.models import ClaimRecord, RequirementRecord, RuleEffect
from amber.specialists.compliance.rules.ids import SC_5


def requires_lookup(requirement: RequirementRecord) -> bool:
    value = requirement.draft.value
    designation_only = isinstance(value, str) and bool(
        re.match(r"^(?:UL|ASTM|ANSI|IEEE|NFPA|NEMA|ISO|IEC|EGSA)\s+\S+", value, re.I)
    )
    return requirement.draft.operator == "listed_to" or designation_only


def standard_supported(
    designation: str,
    claim: ClaimRecord,
    entries: list[StandardEntry],
    spec_references: list[StandardEntry] | None = None,
) -> bool:
    entry = standard(designation, entries, spec_references)
    return bool(entry and claim.evidence_rank <= 2 and claim.draft.identity.model)


def apply_sc5(
    requirement: RequirementRecord,
    claims: list[ClaimRecord],
    entries: list[StandardEntry],
    spec_references: list[StandardEntry] | None = None,
) -> RuleEffect:
    if not requires_lookup(requirement):
        return RuleEffect(rule_id=SC_5)
    supported = any(
        standard_supported(
            str(requirement.draft.value), claim, entries, spec_references
        )
        for claim in claims
    )
    return RuleEffect(
        rule_id=SC_5,
        checks=[
            {
                "check_id": SC_5,
                "result": "pass" if supported else "fail",
                "location": requirement.requirement_id,
                "message": "Standard evidence found" if supported else "Human lookup required",
            }
        ],
    )
import re
