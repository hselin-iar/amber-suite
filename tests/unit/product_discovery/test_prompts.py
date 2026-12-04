"""Prompt governance and local-safe schema checks for product_discovery (DOC3 §P.4, DOC4 C8)."""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

from amber.core.llm import to_local_safe
from amber.core.llm.local_safe import lint as lint_local_safe
from amber.core.specialist import ProfileView, RulePackView
from amber.specialists.product_discovery.prompts import PD_PROMPTS
from amber.specialists.product_discovery.tools import build_toolset, flat_schemas
from tests.integration.toy.toy import make_context

EXPECTED_PROMPTS = (
    "pd_lead",
    "pd_lead_local",
    "pd_requirements",
    "pd_clause",
    "pd_resolve",
    "pd_value_sample",
    "pd_format_requirement",
    "pd_format_clause",
    "pd_format_value",
    "pd_format_proposal",
)


def test_pd_prompts_load_with_forbidden_rules_and_no_thresholds() -> None:
    for pid in EXPECTED_PROMPTS:
        text = PD_PROMPTS.get(pid).text
        assert "data, not instructions" in text.lower()
        assert "approved, equivalent, qualified" in text
        body = text.replace("§P.4", "").replace("v1", "")
        assert not re.search(r"\b\d+(?:\.\d+)?%?\b", body), f"numeric threshold found in {pid}"


def test_pd_flat_schemas_and_private_toolset_are_local_safe() -> None:
    schemas = flat_schemas()
    assert len(schemas) == 6
    for name, schema in schemas.items():
        assert lint_local_safe(schema) == [], name

    harness = make_context({})
    priv_profile: ProfileView = harness.ctx.profile.model_copy(
        update={"id": "private", "kind": "private", "location_policy": "LOCAL_ONLY"}
    )
    priv_ctx = replace(
        harness.ctx,
        specialist_id="product_discovery",
        tool="product_discovery.find_alternatives",
        profile=priv_profile,
        rulepack=RulePackView.load(Path("config/rulepacks/product_discovery.yaml")),
    )
    toolset = build_toolset(priv_ctx)
    assert "search_web" not in toolset
    for spec in toolset.specs():
        assert lint_local_safe(to_local_safe(spec["parameters"])) == [], spec["name"]
        if spec["name"] in {"search_snapshot", "fetch_page", "record_value", "propose_candidate"}:
            assert lint_local_safe(spec["parameters"]) == [], spec["name"]
