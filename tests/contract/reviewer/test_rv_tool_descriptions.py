"""Agent-visible descriptions (DOC3-RC §P.4, C17): the three MCP tool descriptions restate DOC2
§S.2 "when to use / when not" and end "Flags only. Never decides, rewrites or approves."; the six
item tools' descriptions are snapshot-tested and carry no approval word."""

from __future__ import annotations

import json
from pathlib import Path

from amber.specialists.reviewer import ReviewerSpecialist, ids
from amber.specialists.reviewer.config import ReviewerConfig
from amber.specialists.reviewer.models import ItemSession, ReviewItem
from amber.specialists.reviewer.tools import build_toolset
from tests.contract.test_vocabulary import forbidden_in
from tests.unit.reviewer.rv_helpers import view

SNAPSHOT = Path(__file__).resolve().parents[3] / "fixtures" / "reviewer" / "tool_descriptions.json"


def _descriptions() -> dict[str, str]:
    item = ReviewItem(
        item_id="I", check_kind="source_support", targets=[view("F-1", "lead_time_prediction", "t")]
    )
    tools = build_toolset(ItemSession(item=item), ReviewerConfig.load().rubric)
    out = {name: entry.description for name, entry in ReviewerSpecialist.tools.items()}
    out |= {f"item.{name}": tools[name].description for name in sorted(tools)}
    return out


def test_tool_descriptions_snapshot() -> None:
    assert _descriptions() == json.loads(SNAPSHOT.read_text(encoding="utf-8"))


def test_mcp_tools_flag_only() -> None:
    assert set(ReviewerSpecialist.tools) == {
        ids.REVIEW_FINDINGS,
        ids.CHECK_CONSISTENCY,
        ids.CHALLENGE_PAIRWISE,
    }
    for entry in ReviewerSpecialist.tools.values():
        assert entry.description.endswith("Flags only. Never decides, rewrites or approves.")
        assert "Not " in entry.description  # the "when not" half


def test_no_approval_word_in_any_description() -> None:
    for name, text in _descriptions().items():
        # "approves" is the negated duty statement C17 requires ("Never ... approves")
        assert forbidden_in(text.replace("Never decides, rewrites or approves.", "")) == set(), name
