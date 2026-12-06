"""Prompt governance and local-safe schema checks for prequal (DOC3 §P.4, DOC4 C8)."""

from __future__ import annotations

import re
from dataclasses import replace

from amber.core.llm import to_local_safe
from amber.core.llm.local_safe import lint as lint_local_safe
from amber.specialists.prequal.prompts import PQ_PROMPTS
from amber.specialists.prequal.tools import build_toolset, flat_schemas, write_local_schemas
from tests.integration.toy.toy import make_context

EXPECTED_PROMPTS = (
    "pq_core",
    "pq_core_local",
    "pq_criteria",
    "pq_criteria_local",
    "pq_classify",
    "pq_coverage",
    "pq_coverage_local",
    "pq_judgment",
    "pq_format",
    "pq_format_coi_liability_cert",
    "pq_format_osha_300a",
    "pq_format_emr_worksheet",
    "pq_format_emr_letter",
    "pq_format_surety_letter",
    "pq_format_licence_record",
    "pq_format_questionnaire",
    "pq_format_financial",
)


def test_pq_prompts_load_and_hold_no_thresholds() -> None:
    for pid in EXPECTED_PROMPTS:
        text = PQ_PROMPTS.get(pid).text
        assert text.strip(), pid
        body = (
            re.sub(r"(?m)^\d\.\s+", "", text)
            .replace("§P.4", "")
            .replace("v1", "")
            .replace("osha_300a", "")
        )
        assert not re.search(r"\b\d+(?:\.\d+)?%?\b", body), f"numeric threshold found in {pid}"
    core_text = PQ_PROMPTS.get("pq_core").text
    assert "Never use approval words:" in core_text
    assert "Never state a number that a tool did not return" in core_text


def test_pq_flat_schemas_and_private_toolset_are_local_safe() -> None:
    schemas = flat_schemas()
    assert len(schemas) == 9
    for name, schema in schemas.items():
        assert lint_local_safe(schema) == [], name
    assert write_local_schemas(check=True) == []

    harness = make_context({})
    priv_profile = harness.ctx.profile.model_copy(
        update={"id": "private", "kind": "private", "location_policy": "LOCAL_ONLY"}
    )
    priv_ctx = replace(
        harness.ctx,
        specialist_id="vendor_prequalification",
        tool="prequal.assess_vendors",
        profile=priv_profile,
    )
    toolset = build_toolset(priv_ctx)
    assert "record_claim" not in toolset
    assert "record_coverage_term" in toolset
    assert "record_field_value" in toolset
    for spec in toolset.specs():
        assert lint_local_safe(to_local_safe(spec["parameters"])) == [], spec["name"]
