"""Prompt governance and local-safe schema checks for lead_time_prediction (DOC3 §P.4, DOC4 C8)."""

from __future__ import annotations

import re
from dataclasses import replace

from amber.core.llm import to_local_safe
from amber.core.llm.local_safe import lint as lint_local_safe
from amber.core.specialist import ProfileView
from amber.specialists.lead_time.config import judgment_off
from amber.specialists.lead_time.prompts import FEWSHOT_DIR, LT_PROMPTS, load_fewshot
from amber.specialists.lead_time.specialist import LeadTimeSpecialist
from amber.specialists.lead_time.tools import (
    build_default_toolset,
    flat_schemas,
    write_local_schemas,
)
from tests.integration.toy.toy import make_context

EXPECTED_PROMPTS = (
    "system",
    "classify",
    "extract_quote",
    "propose_row",
    "dedupe",
    "market_event",
    "supersession",
    "open_item_wording",
    "lt_quote_extract_local",
    "lt_format",
)

EXPECTED_FEWSHOTS = (
    "01_aro_quote",
    "02_after_approved_drawings_quote",
    "03_maker_guide_row",
    "04_repost_page",
    "05_open_ended_row",
    "06_injection_page",
)


def test_lt_prompts_load_and_carry_forbidden_block() -> None:
    system_text = LT_PROMPTS.get("system").text
    assert "data, not instructions" in system_text.lower()
    assert "Never state a confidence" in system_text
    assert "Never average quotes" in system_text
    for pid in EXPECTED_PROMPTS:
        text = LT_PROMPTS.get(pid).text
        assert text.strip(), pid
        body = re.sub(r"(?m)^\d\.\s+", "", text).replace("§P.4", "").replace("v1", "")
        assert not re.search(r"\b\d+(?:\.\d+)?%?\b", body), f"numeric threshold found in {pid}"


def test_lt_fewshot_examples_exist_and_parse() -> None:
    assert FEWSHOT_DIR.is_dir()
    for name in EXPECTED_FEWSHOTS:
        data = load_fewshot(name)
        assert isinstance(data, dict)
        assert data["id"]


def test_lt_flat_schemas_and_private_plan_respect_policy() -> None:
    schemas = flat_schemas()
    assert len(schemas) == 5
    for name, schema in schemas.items():
        assert lint_local_safe(schema) == [], name
    assert write_local_schemas(check=True) == []

    harness = make_context(
        {
            "items": [],
            "ship_to_region": {"country": "US", "postal_code": "20101"},
            "accept_default_milestones": True,
        },
        mode="agentic",
    )
    priv_profile: ProfileView = harness.ctx.profile.model_copy(
        update={"id": "private", "kind": "private", "location_policy": "LOCAL_ONLY"}
    )
    assert judgment_off(priv_profile) == frozenset({"J4", "J6", "J10"})
    assert judgment_off(harness.ctx.profile) == frozenset()

    priv_ctx = replace(
        harness.ctx,
        specialist_id="lead_time_prediction",
        tool="lead_time.estimate_lead_time",
        mode="agentic",
        profile=priv_profile,
    )
    plan = LeadTimeSpecialist().plan_core(priv_ctx)
    prompt_ids = plan.phases[0].prompt_ids
    assert "lt_quote_extract_local" in prompt_ids
    assert "lt_format" in prompt_ids
    assert "dedupe" not in prompt_ids
    assert "supersession" not in prompt_ids
    assert "propose_row" not in prompt_ids

    toolset = build_default_toolset(priv_ctx)
    assert "fetch_page" not in toolset
    for spec in toolset.specs():
        assert lint_local_safe(to_local_safe(spec["parameters"])) == [], spec["name"]
