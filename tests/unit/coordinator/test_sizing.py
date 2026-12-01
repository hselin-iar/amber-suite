"""size(request) (DOC3-overall §3.8; DOC3-reviewer_challenger §P.12 sizing rule)."""

from __future__ import annotations

import pytest

from amber.core.contract.base import TaskSize
from amber.core.coordinator.plans import ASSESS_PACKAGE
from amber.core.coordinator.sizing import size
from amber.core.specialist import ToolEntry
from tests.integration.coordinator.harness import request
from tests.integration.toy.toy import ToyTask

ENTRY = ToolEntry(ToyTask, ("toy_value",), "medium", "toy")


def test_size_hint_wins() -> None:
    assert size(request(size_hint="large"), tool="x.y", entry=ENTRY) == "large"


def test_template_size() -> None:
    assert size(request(), tool="suite.assess_package", template=ASSESS_PACKAGE) == "large"


def test_tool_default() -> None:
    assert size(request(), tool="x.y", entry=ENTRY) == "medium"


@pytest.mark.parametrize(
    ("n", "expected"), [(1, "small"), (3, "small"), (4, "medium"), (10, "medium"), (11, "large")]
)
def test_reviewer_review_findings_rule(n: int, expected: TaskSize) -> None:
    req = request(task={"target_finding_ids": [f"F-{i}" for i in range(n)]})
    assert size(req, tool="reviewer.review_findings", entry=ENTRY) == expected


@pytest.mark.parametrize("tool", ["reviewer.check_consistency", "reviewer.challenge_pairwise"])
def test_reviewer_small_tools(tool: str) -> None:
    assert size(request(), tool=tool, entry=ENTRY) == "small"
