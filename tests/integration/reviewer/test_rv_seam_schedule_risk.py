"""DOC3-RC §P.13 row 13: the schedule_risk sender's `SR-REVIEW_REQUESTED` fixture,
routed through the coordinator, reaches the reviewer as a completed `review_findings` task."""

from __future__ import annotations

from tests.integration.reviewer.rv_seams import check_review_seam


def test_rv_seam_schedule_risk_reaches_the_reviewer() -> None:
    check_review_seam("SR-REVIEW_REQUESTED")
