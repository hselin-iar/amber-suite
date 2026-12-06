"""Verify vendor_discovery local-safe flat schemas and flat private tool shapes (DOC3 §P.3.8)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from amber.core.contract import Evidence
from amber.core.tools import evidence_ledger
from amber.specialists.vendor_discovery.tools import (
    build_toolset,
    flat_schemas,
    write_local_schemas,
)
from tests.integration.toy.toy import DOC_A, SCOPE_A, make_context


def test_vendor_discovery_local_safe_schemas_are_up_to_date() -> None:
    schemas = flat_schemas()
    assert len(schemas) == 6
    fetch_props = set(schemas["vendor_discovery_fetch_page"]["properties"])
    assert fetch_props == {"snapshot_page_id"}
    propose_props = set(schemas["vendor_discovery_propose_candidate"]["properties"])
    assert propose_props == {
        "surface_name",
        "evidence_candidate_id",
        "quote_start",
        "quote_end",
        "claimed_role",
        "address_text",
        "identifier_scheme",
        "identifier_jurisdiction",
        "identifier_value",
        "candidate_id",
    }
    assert write_local_schemas(check=True) == []


@pytest.mark.asyncio
async def test_vendor_discovery_flat_tools_roundtrip_with_evidence_candidate_id() -> None:
    text = "Dealer Name\nSynthetic Supply"
    task = {
        "need": {
            "kind": "PRODUCT_CLASS",
            "equipment_class": "ats",
            "scope_summary": "Transfer switches",
        },
        "region": {"anchor": {"country": "US", "iso_3166_2": "US-VA"}},
        "roles": ["STOCKING_DISTRIBUTOR"],
        "source_classes": ["PROJECT_LIST"],
    }
    harness = make_context(task, mode="agentic", texts={DOC_A: (SCOPE_A, text)})
    priv_profile = harness.ctx.profile.model_copy(
        update={"kind": "private", "location_policy": "LOCAL_ONLY"}
    )
    ctx = replace(
        harness.ctx,
        specialist_id="vendor_discovery",
        tool="vendor_discovery.find_vendors",
        profile=priv_profile,
        scope_ids=frozenset({SCOPE_A}),
        request=harness.ctx.request.model_copy(
            update={"snapshot_id": "SYN-SNAPSHOT", "document_ids": [DOC_A]}
        ),
    )
    toolset = build_toolset(ctx)
    assert "search_web" not in toolset
    assert "registry_lookup" not in toolset

    fetched = await toolset.call("fetch_page", {"snapshot_page_id": f"{DOC_A}#1"}, ctx)
    dumped_fetch = fetched.model_dump()
    assert dumped_fetch["status"] == "ok"
    ec_id = dumped_fetch["records"][0]["evidence_candidate_id"]
    assert ec_id.startswith("EC-")

    collected: dict[str, Evidence] = {}
    evidence_ledger(collected)
    start = text.index("Synthetic Supply")
    end = start + len("Synthetic Supply")
    proposed = await toolset.call(
        "propose_candidate",
        {
            "surface_name": "Synthetic Supply",
            "evidence_candidate_id": ec_id,
            "quote_start": start,
            "quote_end": end,
            "claimed_role": "STOCKING_DISTRIBUTOR",
            "identifier_scheme": "UEI",
            "identifier_value": "SYN123456789",
        },
        ctx,
    )
    dumped_prop = proposed.model_dump()
    assert dumped_prop["status"] == "ok"
    assert len(dumped_prop["evidence_ids"]) == 1
    assert dumped_prop["records"][0]["candidate_id"].startswith("CAND-")
    assert len(collected) == 1

    bad = await toolset.call(
        "propose_candidate",
        {
            "surface_name": "Synthetic Supply",
            "evidence_candidate_id": ec_id,
            "quote_start": start,
            "quote_end": end,
            "identifier_scheme": "NOT_A_SCHEME",
            "identifier_value": "BAD",
        },
        ctx,
    )
    assert bad.model_dump()["status"] == "rejected"
