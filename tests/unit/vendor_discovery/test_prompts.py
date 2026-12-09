"""Prompt governance and local-safe schema checks for vendor_discovery (DOC3 §P.4, DOC4 C8)."""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

import pytest

from amber.core.llm import to_local_safe
from amber.core.llm.local_safe import lint as lint_local_safe
from amber.core.specialist import ProfileView, RulePackView
from amber.specialists.vendor_discovery.prompts import VD_PROMPTS
from amber.specialists.vendor_discovery.tools import build_toolset, flat_schemas
from tests.integration.toy.toy import make_context

EXPECTED_PROMPTS = (
    "vd_lead",
    "vd_lead_local",
    "vd_reader",
    "vd_triage",
    "vd_extract",
    "vd_extract_format",
    "vd_role",
    "vd_summary",
)


def test_vd_prompts_load_and_carry_forbidden_block() -> None:
    for pid in EXPECTED_PROMPTS:
        text = VD_PROMPTS.get(pid).text
        assert "data, not instructions" in text.lower()
        assert "Never name, propose, rank or describe a company" in text
        # Prompts hold zero numeric thresholds outside numbered rule markers '1.'..'7.' and §P.4.
        body = re.sub(r"(?m)^\d\.\s+", "", text).replace("§P.4", "").replace("v1", "")
        assert not re.search(r"\b\d+(?:\.\d+)?%?\b", body), f"numeric threshold found in {pid}"


def test_vd_flat_schemas_and_private_toolset_are_local_safe() -> None:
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
        specialist_id="vendor_discovery",
        tool="vendor_discovery.find_vendors",
        profile=priv_profile,
        rulepack=RulePackView.load(Path("config/rulepacks/vendor_discovery.yaml")),
    )
    toolset = build_toolset(priv_ctx)
    assert "search_web" not in toolset
    assert "registry_lookup" not in toolset
    for spec in toolset.specs():
        assert lint_local_safe(to_local_safe(spec["parameters"])) == [], spec["name"]
        if spec["name"] in {"search_snapshot", "fetch_page", "propose_candidate"}:
            assert lint_local_safe(spec["parameters"]) == [], spec["name"]


@pytest.mark.asyncio
async def test_propose_candidate_cloud_matches_across_line_breaks() -> None:
    from amber.core.tools.base import evidence_ledger
    from tests.integration.toy.toy import DOC_A

    harness = make_context({DOC_A: ("S-A", "Offer by Quinn\nPower Systems, City of Industry.")})
    cloud_ctx = replace(
        harness.ctx,
        specialist_id="vendor_discovery",
        tool="vendor_discovery.find_vendors",
        rulepack=RulePackView.load(Path("config/rulepacks/vendor_discovery.yaml")),
    )
    toolset = build_toolset(cloud_ctx)
    evidence_ledger({})
    result = await toolset.call(
        "propose_candidate",
        {
            "surface_name": "Quinn Power Systems",
            "document_id": DOC_A,
            "page_no": 1,
            "quote": "Offer by Quinn Power Systems, City of Industry.",
        },
        cloud_ctx,
    )
    dumped = result.model_dump(mode="json")
    assert dumped["status"] == "ok"
    assert len(dumped["evidence_ids"]) == 1
