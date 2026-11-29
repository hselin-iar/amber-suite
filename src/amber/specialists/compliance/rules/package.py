from datetime import date

from amber.core.contract.tasks.compliance import SubmittalSummaryPayload
from amber.specialists.compliance.models import FindingDraft, RuleEffect
from amber.specialists.compliance.rules.ids import SC_17


def apply_sc17(
    *,
    submittal_id: str,
    revision: str,
    required_sd_items: list[dict],
    present_sd_codes: set[str],
    contractor_review_found: bool,
    deviation_statement_found: bool,
) -> RuleEffect:
    findings = []
    for requirement in required_sd_items:
        sd_code = requirement["sd_code"]
        if sd_code in present_sd_codes:
            continue
        findings.append(
            FindingDraft(
                type="package_item_missing",
                payload={
                    "submittal_id": submittal_id,
                    "submittal_revision": revision,
                    "check": "sd_item",
                    "sd_code": sd_code,
                    "requirement_id": requirement.get("requirement_id"),
                },
                severity="review",
                evidence_ids=[],
                statement_template_id="package_item_missing",
            )
        )
    if not contractor_review_found:
        findings.append(
            FindingDraft(
                type="package_contractor_review_missing",
                payload={
                    "submittal_id": submittal_id,
                    "submittal_revision": revision,
                    "check": "contractor_review",
                    "sd_code": None,
                    "requirement_id": None,
                },
                severity="review",
                evidence_ids=[],
                statement_template_id="package_contractor_review_missing",
            )
        )
    if not deviation_statement_found:
        findings.append(
            FindingDraft(
                type="package_deviation_statement_missing",
                payload={
                    "submittal_id": submittal_id,
                    "submittal_revision": revision,
                    "check": "deviation_statement",
                    "sd_code": None,
                    "requirement_id": None,
                },
                severity="info",
                evidence_ids=[],
                statement_template_id="package_deviation_statement_missing",
            )
        )
    return RuleEffect(rule_id=SC_17, finding_drafts=findings)


def summarize(
    *,
    submittal_id: str | None,
    submittal_revision: str | None,
    item_id: str | None,
    verdicts: list[str],
    open_items: list[dict],
    review_due_date: date | None,
    long_lead: bool,
    result_id: str,
    requirements_checked: int,
    requirements_unchecked: int,
) -> SubmittalSummaryPayload:
    if requirements_checked < 0 or requirements_unchecked < 0:
        raise ValueError("requirement counts cannot be negative")
    counts = {
        verdict: verdicts.count(verdict)
        for verdict in (
            "compliant",
            "deviation_declared",
            "deviation_undisclosed",
            "missing_evidence",
            "conflicting_evidence",
            "cannot_assess",
        )
    }
    return SubmittalSummaryPayload(
        submittal_id=submittal_id,
        submittal_revision=submittal_revision,
        item_id=item_id,
        open_blocking=sum(bool(item["blocking"]) for item in open_items),
        open_review=sum(not bool(item["blocking"]) for item in open_items),
        by_verdict=counts,
        review_due_date=review_due_date,
        long_lead=long_lead,
        result_id=result_id,
        requirements_checked=requirements_checked,
        requirements_unchecked=requirements_unchecked,
    )
