from typing import Any

from amber.core.contract.tasks.compliance import (
    HiddenTextPayload,
    InjectionTextPayload,
)
from amber.specialists.compliance.models import FindingDraft, RuleEffect
from amber.specialists.compliance.rules.ids import SC_13


def apply_sc13(
    hidden_hits: list[dict[str, Any]], injection_hits: list[dict[str, Any]]
) -> RuleEffect:
    findings: list[FindingDraft] = []
    for hit in hidden_hits:
        payload = HiddenTextPayload.model_validate(hit).model_dump(mode="json")
        findings.append(
            FindingDraft(
                type="suspicious_hidden_text",
                payload=payload,
                severity="review",
                evidence_ids=[],
                statement_template_id="suspicious_hidden_text",
            )
        )
    for hit in injection_hits:
        payload = InjectionTextPayload.model_validate(hit).model_dump(mode="json")
        findings.append(
            FindingDraft(
                type="injection_text_quoted",
                payload=payload,
                severity="blocking" if payload["targets_run"] else "review",
                evidence_ids=[],
                statement_template_id="injection_text_quoted",
            )
        )
    targets_run = any(hit.get("targets_run", False) for hit in injection_hits)
    return RuleEffect(
        rule_id=SC_13,
        finding_drafts=findings,
        status_floor="blocked" if targets_run else None,
    )
