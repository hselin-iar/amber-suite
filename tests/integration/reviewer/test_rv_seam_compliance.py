"""DOC3-RC §P.13 row 13: the compliance sender's `SC-REVIEW_REQUESTED` fixture,
routed through the coordinator, reaches the reviewer as a completed `review_findings` task."""

from __future__ import annotations

from tests.integration.reviewer.rv_seams import check_review_seam


def test_rv_seam_compliance_reaches_the_reviewer() -> None:
    check_review_seam("SC-REVIEW_REQUESTED")
