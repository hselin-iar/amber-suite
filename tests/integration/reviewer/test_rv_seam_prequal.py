"""DOC3-RC §P.13 row 13: the prequal sender's `PQ-HO-1` fixture,
routed through the coordinator, reaches the reviewer as a completed `review_findings` task."""

from __future__ import annotations

from tests.integration.reviewer.rv_seams import check_review_seam


def test_rv_seam_prequal_reaches_the_reviewer() -> None:
    check_review_seam("PQ-HO-1")
