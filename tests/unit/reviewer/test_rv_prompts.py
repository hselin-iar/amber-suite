"""Reviewer prompt files (DOC3-RC §P.4, §P.11 `test_prompts.py`): one shared forbidden-list block
(snapshot), no number and no rubric statement text inside a prompt file (statements and every
number are injected at run time), a `{statements}` slot in every template, and no approval word
outside the forbidden list."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from amber.specialists.reviewer import prompts
from amber.specialists.reviewer.config import ReviewerConfig
from tests.contract.test_vocabulary import forbidden_in

FILES = ["rv_consistency", "rv_core", "rv_core_local", "rv_format", "rv_memo", "rv_pairwise"]

SNAPSHOT = Path(__file__).resolve().parents[3] / "fixtures" / "reviewer" / "forbidden_block.txt"
FORBIDDEN_BLOCK = SNAPSHOT.read_text(encoding="utf-8").rstrip("\n")

_BLOCK = re.compile(r"FORBIDDEN \(always\):.*?END FORBIDDEN", re.DOTALL)


def _text(prompt_id: str) -> str:
    return prompts.PROMPTS.get(prompt_id).text


def test_the_six_prompt_files_are_registered() -> None:
    assert prompts.PROMPTS.ids() == FILES
    assert prompts.SYSTEM_PROMPTS.ids() == FILES


@pytest.mark.parametrize("prompt_id", FILES)
def test_forbidden_list_snapshot(prompt_id: str) -> None:
    blocks = _BLOCK.findall(_text(prompt_id))
    assert blocks
    assert all(b == FORBIDDEN_BLOCK for b in blocks)
    assert FORBIDDEN_BLOCK in prompts.section(prompts.PROMPTS.get(prompt_id), "SYSTEM")


@pytest.mark.parametrize("prompt_id", FILES)
def test_no_threshold_number_in_a_prompt_file(prompt_id: str) -> None:
    assert not re.search(r"\d", _text(prompt_id)), "numbers are injected at run time"


@pytest.mark.parametrize("prompt_id", FILES)
def test_no_rubric_statement_text_in_a_prompt_file(prompt_id: str) -> None:
    rubric = ReviewerConfig.load().rubric
    text = _text(prompt_id)
    for item_id, item in rubric.items.items():
        assert item.statement not in text, item_id
        assert item_id not in text, item_id


@pytest.mark.parametrize("prompt_id", FILES)
def test_statements_slot_present_and_every_slot_known(prompt_id: str) -> None:
    prompt = prompts.PROMPTS.get(prompt_id)
    user = prompts.section(prompt, "USER")
    assert "{statements}" in user
    known = {
        "item",
        "check_kind",
        "rubric_version",
        "statements",
        "tools",
        "rationale_words",
        "question",
        "compared",
        "answer_text",
    }
    assert prompts.slots(prompt.text) <= known


@pytest.mark.parametrize("prompt_id", FILES)
def test_no_approval_word_outside_the_forbidden_list(prompt_id: str) -> None:
    outside = _BLOCK.sub("", _text(prompt_id))
    assert forbidden_in(outside) == set()


def test_second_trial_section_has_no_tools() -> None:
    text = prompts.section(prompts.PROMPTS.get(prompts.CORE), "STATEMENTS_ONLY")
    assert "no tools" in text
    assert FORBIDDEN_BLOCK in text


def test_fill_refuses_an_unfilled_slot_and_leaves_span_braces_alone() -> None:
    with pytest.raises(KeyError):
        prompts.fill("{statements} {item}", {"statements": "x"})
    assert prompts.fill("{item}", {"item": "a {not_a_slot} b"}) == "a {not_a_slot} b"
