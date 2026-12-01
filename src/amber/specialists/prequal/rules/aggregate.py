"""Aggregate assessed criteria in the order defined by the evidence policy."""

from collections.abc import Sequence
from dataclasses import dataclass

from amber.core.contract.tasks.prequal import CriterionStatus, NotAssessedReason, ScreenResult


@dataclass(frozen=True)
class CriterionAssessment:
    status: CriterionStatus | None
    hard: bool
    required: bool
    info_only: bool = False
    not_assessed_reason: NotAssessedReason | None = None
    has_verified_evidence: bool = False
    expires_before_milestone: bool = False


def screen_result(
    assessments: Sequence[CriterionAssessment],
    *,
    restricted: bool,
    open_adverse: bool = False,
) -> ScreenResult:
    if restricted:
        return ScreenResult.insufficient_evidence
    in_scope = [
        item
        for item in assessments
        if not item.info_only and item.not_assessed_reason != NotAssessedReason.human_only
    ]
    if any(item.hard and item.status == CriterionStatus.not_met for item in in_scope):
        return ScreenResult.criterion_failed
    if any(
        (item.hard and item.status in {CriterionStatus.conflicting, CriterionStatus.unverified})
        or (
            item.required
            and item.status
            in {
                CriterionStatus.unknown,
                CriterionStatus.stale,
                CriterionStatus.not_assessed,
                None,
            }
        )
        for item in in_scope
    ):
        return ScreenResult.insufficient_evidence
    if open_adverse or any(
        item.status in {CriterionStatus.flagged, CriterionStatus.not_met}
        or (item.hard and item.expires_before_milestone)
        for item in in_scope
    ):
        return ScreenResult.flagged
    required = [item for item in in_scope if item.required]
    if required and all(
        item.status == CriterionStatus.met and item.has_verified_evidence for item in required
    ):
        return ScreenResult.criteria_met
    return ScreenResult.insufficient_evidence
