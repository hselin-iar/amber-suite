"""DOC3-RC §P.13 row 13: the vendor_discovery sender's `VD-HO-3` fixture,
routed through the coordinator, reaches the reviewer as a completed `review_findings` task."""

from __future__ import annotations

from tests.integration.reviewer.rv_seams import check_review_seam


def test_rv_seam_vendor_discovery_reaches_the_reviewer() -> None:
    check_review_seam("VD-HO-3")
