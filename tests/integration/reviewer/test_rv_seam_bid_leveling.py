"""DOC3-RC §P.13 row 13: the bid_leveling sender's `BL-REVIEW_REQUESTED` fixture,
routed through the coordinator, reaches the reviewer as a completed `review_findings` task."""

from __future__ import annotations

from tests.integration.reviewer.rv_seams import check_review_seam


def test_rv_seam_bid_leveling_reaches_the_reviewer() -> None:
    check_review_seam("BL-REVIEW_REQUESTED")


def test_rv_seam_bid_leveling_pairwise_reaches_the_reviewer() -> None:
    import json

    from amber.core.contract.tasks.reviewer import ChallengePairwiseTask
    from tests.integration.reviewer.rv_seams import SEAMS, route_sender

    name = "BL-REVIEW_REQUESTED-pairwise"
    sent = json.loads((SEAMS / f"{name}.json").read_text())
    task, env = route_sender(name)
    assert env.status != "error", env.errors
    as_sent = ChallengePairwiseTask.model_validate(sent).model_dump(mode="json")
    assert {k: task[k] for k in sent} == {k: as_sent[k] for k in sent}
    assert task["trigger_codes"] == ["TR-4"]
    ChallengePairwiseTask.model_validate(task)
