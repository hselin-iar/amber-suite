"""DOC3-RC §P.13 row 13: the lead_time sender's `LT-REVIEW_REQUESTED` fixture,
routed through the coordinator, reaches the reviewer as a completed `review_findings` task."""

from __future__ import annotations

from tests.integration.reviewer.rv_seams import check_review_seam


def test_rv_seam_lead_time_reaches_the_reviewer() -> None:
    check_review_seam("LT-REVIEW_REQUESTED")
